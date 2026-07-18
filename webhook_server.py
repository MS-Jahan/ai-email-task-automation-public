"""
webhook_server.py
-----------------
FastAPI server for Gmail push notifications via Cloud Pub/Sub.

Endpoints:
  GET  /health           - health check
  POST /pubsub/gmail     - Pub/Sub push (verify JWT or ?token=, sync in background)
  POST /telegram/webhook - Telegram bot updates (only TELEGRAM_CHAT_ID is honored)
  POST /auth/login       - start a Gmail re-auth flow (same as Telegram /login)
  GET  /auth/callback    - OAuth redirect target when OAUTH_REDIRECT_URI is a web URL

On startup: renew Gmail watch if missing or expiring within 24h.

Gmail re-auth ("/login" from Telegram): generates a consent URL via
InstalledAppFlow.authorization_url() (no run_local_server, since this runs headless).
If OAUTH_REDIRECT_URI is unset, falls back to the OOB flow -- the user pastes the code
Google shows back into the chat. If OAUTH_REDIRECT_URI is set to this server's own
HTTPS URL (.../auth/callback), Google redirects here directly with the code.
"""

import os
import json
import base64
import logging
import traceback
import threading

from fastapi import FastAPI, Request, HTTPException
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from google_auth_oauthlib.flow import InstalledAppFlow

import email_to_notion as triage

if os.path.exists(".env"):
    import dotenv
    dotenv.load_dotenv()

log = logging.getLogger("webhook")
logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Email Triage Webhook")


def _jwt_payload_unverified(token: str) -> dict:
    """Decode JWT payload for debug logging only (no signature check)."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return {}
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


def _audience_candidates(request: Request) -> list[str]:
    configured = os.environ.get("PUBSUB_PUSH_AUDIENCE", "").strip()
    candidates = []
    if configured:
        candidates.append(configured)
        candidates.append(configured.rstrip("/"))
    proto = request.headers.get("x-forwarded-proto", "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host")
            or request.headers.get("host") or "").split(",")[0].strip()
    if host:
        path = request.url.path
        url = f"{proto}://{host}{path}"
        candidates.extend([url, url.rstrip("/")])
    return list(dict.fromkeys(c for c in candidates if c))


def _verify_pubsub_jwt(authorization: str | None, request: Request) -> None:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    expected_email = os.environ.get("PUBSUB_PUSH_SERVICE_ACCOUNT", "").strip()
    last_err = None
    for audience in _audience_candidates(request):
        try:
            claim = id_token.verify_oauth2_token(
                token, google_requests.Request(), audience=audience)
            if expected_email and claim.get("email") != expected_email:
                raise ValueError(
                    f"email claim {claim.get('email')!r} != expected {expected_email!r}")
            log.info("[pubsub] JWT ok aud=%s email=%s", audience, claim.get("email"))
            return
        except Exception as e:
            last_err = e
    payload = _jwt_payload_unverified(token)
    log.warning(
        "[pubsub] JWT rejected: %s | token aud=%r email=%r | tried audiences: %s",
        last_err, payload.get("aud"), payload.get("email"), _audience_candidates(request),
    )
    raise HTTPException(
        status_code=401,
        detail=f"invalid token (check PUBSUB_PUSH_AUDIENCE matches subscription): {last_err}",
    ) from last_err


def _verify_query_token(request: Request) -> bool:
    secret = os.environ.get("PUBSUB_WEBHOOK_SECRET", "").strip()
    if not secret:
        return False
    token = request.query_params.get("token", "")
    return bool(token) and token == secret


def _has_bearer_token(request: Request) -> bool:
    auth = request.headers.get("Authorization") or request.headers.get("authorization")
    if not auth or not auth.lower().startswith("bearer "):
        return False
    return bool(auth.split(" ", 1)[1].strip())


def _authorize_pubsub(request: Request) -> None:
    """Query ?token= (Option A) or Bearer JWT (Option B). Token is checked first."""
    if _verify_query_token(request):
        log.info("[pubsub] accepted via query token")
        return

    secret_configured = bool(os.environ.get("PUBSUB_WEBHOOK_SECRET", "").strip())
    query_token = request.query_params.get("token", "")

    if _has_bearer_token(request):
        if not os.environ.get("PUBSUB_PUSH_AUDIENCE", "").strip():
            raise HTTPException(
                status_code=503,
                detail="PUBSUB_PUSH_AUDIENCE required when Authorization Bearer is present",
            )
        _verify_pubsub_jwt(
            request.headers.get("Authorization") or request.headers.get("authorization"),
            request,
        )
        return

    if query_token and secret_configured:
        log.warning("[pubsub] query token present but does not match PUBSUB_WEBHOOK_SECRET")
        raise HTTPException(status_code=401, detail="invalid ?token= (does not match env secret)")
    if query_token and not secret_configured:
        log.warning("[pubsub] ?token= in URL but PUBSUB_WEBHOOK_SECRET is not set in Coolify")
        raise HTTPException(
            status_code=401,
            detail="PUBSUB_WEBHOOK_SECRET not set in environment (set it to match subscription URL)",
        )
    raise HTTPException(
        status_code=401,
        detail=(
            "unauthorized: set PUBSUB_WEBHOOK_SECRET in Coolify to match ?token= in push-endpoint, "
            "or configure JWT push auth + PUBSUB_PUSH_AUDIENCE"
        ),
    )


def _decode_pubsub_data(data_b64: str) -> dict:
    raw = base64.urlsafe_b64decode(data_b64 + "=" * (-len(data_b64) % 4))
    return json.loads(raw.decode("utf-8"))


def _run_push_sync(new_history_id: str) -> None:
    try:
        svc, store, ctx = triage.bootstrap_and_context()
        triage.sync_from_push(svc, store, ctx, new_history_id)
    except triage.GeminiUnavailableError as e:
        traceback.print_exc()
        triage.telegram_error(
            "push sync stopped: Gemini unavailable (free + paid exhausted)", e)
    except Exception as e:
        traceback.print_exc()
        triage.telegram_error("push sync failed", e)


# ----------------------------- GMAIL RE-AUTH ("/login") -----------------------------
_login_lock = threading.Lock()
_pending_login_flow = {"flow": None}


def _oauth_redirect_uri() -> str:
    return os.environ.get("OAUTH_REDIRECT_URI", "").strip() or "urn:ietf:wg:oauth:2.0:oob"


def _start_login_flow() -> None:
    triage.bootstrap_secret_files()
    redirect_uri = _oauth_redirect_uri()
    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(triage.GMAIL_CREDS), triage.GMAIL_SCOPES, redirect_uri=redirect_uri)
        auth_url, _ = flow.authorization_url(
            access_type="offline", prompt="consent", include_granted_scopes="true")
    except Exception as e:
        traceback.print_exc()
        triage.telegram_send(f"❌ Could not start Gmail re-auth: {e}")
        return
    with _login_lock:
        _pending_login_flow["flow"] = flow
    if redirect_uri == "urn:ietf:wg:oauth:2.0:oob":
        triage.telegram_send(
            "Click to re-authenticate Gmail, then send the code Google shows you "
            f"back here:\n{auth_url}")
    else:
        triage.telegram_send(f"Click to re-authenticate Gmail:\n{auth_url}")


def _finish_login_flow(code: str) -> None:
    with _login_lock:
        flow = _pending_login_flow.get("flow")
    if not flow:
        triage.telegram_send("No Gmail re-auth in progress. Send /login to start.")
        return
    try:
        flow.fetch_token(code=code.strip())
        triage.GMAIL_TOKEN.write_text(flow.credentials.to_json())
    except Exception as e:
        traceback.print_exc()
        triage.telegram_send(f"❌ Gmail re-authentication failed: {e}")
        return
    with _login_lock:
        _pending_login_flow["flow"] = None
    triage.telegram_send("✅ Gmail re-authenticated successfully")


@app.on_event("startup")
def on_startup():
    if os.environ.get("PUBSUB_WEBHOOK_SECRET", "").strip():
        print("[webhook] PUBSUB_WEBHOOK_SECRET is set (query-token auth enabled)")
    else:
        print("[webhook] PUBSUB_WEBHOOK_SECRET is NOT set — add it in Coolify if using ?token= push URL")
    if os.environ.get("PUBSUB_PUSH_AUDIENCE", "").strip():
        print(f"[webhook] PUBSUB_PUSH_AUDIENCE={os.environ.get('PUBSUB_PUSH_AUDIENCE', '').strip()}")
    if not os.environ.get("GMAIL_PUBSUB_TOPIC", "").strip():
        print("[webhook] GMAIL_PUBSUB_TOPIC unset; watch renewal skipped on startup")
        return
    try:
        triage.bootstrap_secret_files()
        svc = triage.gmail_service()
        state = triage.load_watch_state()
        if triage.watch_needs_renewal(state):
            state = triage.gmail_watch(svc)
            print(f"[webhook] watch registered historyId={state['historyId']}")
        else:
            print(f"[webhook] watch ok until {state.get('expiration')}")
    except Exception:
        traceback.print_exc()
        print("[webhook] startup watch renewal failed")


@app.get("/")
def root():
    return {"ok": True, "service": "email-triage-webhook", "health": "/health"}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/pubsub/gmail")
async def pubsub_gmail(request: Request):
    _authorize_pubsub(request)
    body = await request.json()
    message = body.get("message") or {}
    data_b64 = message.get("data")
    if not data_b64:
        raise HTTPException(status_code=400, detail="missing message.data")
    payload = _decode_pubsub_data(data_b64)
    history_id = payload.get("historyId")
    if not history_id:
        raise HTTPException(status_code=400, detail="missing historyId in payload")
    threading.Thread(
        target=_run_push_sync, args=(str(history_id),), daemon=True,
    ).start()
    return {"status": "accepted"}


@app.post("/auth/login")
def auth_login():
    """Same effect as sending /login to the Telegram bot."""
    threading.Thread(target=_start_login_flow, daemon=True).start()
    return {"status": "started"}


@app.get("/auth/callback")
def auth_callback(code: str | None = None, error: str | None = None):
    """OAuth redirect target when OAUTH_REDIRECT_URI points at this server."""
    if error:
        triage.telegram_send(f"❌ Gmail re-authentication failed: {error}")
        raise HTTPException(status_code=400, detail=error)
    if not code:
        raise HTTPException(status_code=400, detail="missing code")
    threading.Thread(target=_finish_login_flow, args=(code,), daemon=True).start()
    return {"status": "processing", "detail": "check Telegram for confirmation"}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    """Telegram bot updates. Only TELEGRAM_CHAT_ID is honored; everything else is ignored."""
    update = await request.json()
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()
    expected_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not text or not expected_chat or chat_id != expected_chat:
        return {"ok": True}

    if text.startswith("/login"):
        threading.Thread(target=_start_login_flow, daemon=True).start()
    elif _pending_login_flow.get("flow") is not None:
        threading.Thread(target=_finish_login_flow, args=(text,), daemon=True).start()
    return {"ok": True}
