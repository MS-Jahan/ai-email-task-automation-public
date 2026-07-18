---
name: Gmail Pub/Sub Push
overview: Add a FastAPI webhook server that receives Gmail push notifications via Cloud Pub/Sub, syncs new messages with `history.list`, and reuses existing triage logic. Keep the 15-minute cron as fallback until push is proven; add daily watch renewal.
todos:
  - id: extend-email-to-notion
    content: Add watch state, history.list sync, cross-process lock, --renew-watch to email_to_notion.py
    status: completed
  - id: webhook-server
    content: Create webhook_server.py (FastAPI, JWT verify, async sync, startup watch, /health)
    status: completed
  - id: docker-deps
    content: Update requirements.txt, Dockerfile CMD, docker-compose port + env vars
    status: completed
  - id: docs-env
    content: Update .env.example, README push setup section, docs/operations.md
    status: completed
  - id: deploy-gcp-coolify
    content: "User: deploy to Coolify, set PUBSUB_PUSH_AUDIENCE, create push subscription, add daily --renew-watch cron"
    status: completed
isProject: false
---

# Gmail Pub/Sub Push (no Apps Script)

## Current state

- [`email_to_notion.py`](email_to_notion.py) is a one-shot script: `fetch_incremental_ids()` polls Gmail, `run_batch()` triages.
- [`Dockerfile`](Dockerfile) runs `sleep infinity`; Coolify cron execs the script every 15 minutes.
- GCP topic **`gmail-email-triage`** in project **`email-task-tracker-automation`** already grants `gmail-api-push@system.gserviceaccount.com` publish rights (done).

## Target architecture

```mermaid
sequenceDiagram
    participant Gmail
    participant PubSub as Cloud_PubSub
    participant Webhook as webhook_server_FastAPI
    participant Triage as email_to_notion
    participant Notion

    Note over Webhook: startup + daily cron
    Webhook->>Gmail: users.watch(topic)
    Gmail-->>Webhook: historyId + expiration

    Gmail->>PubSub: mailbox changed
    PubSub->>Webhook: POST /pubsub/gmail
    Webhook->>Webhook: verify JWT, return 200
    Webhook->>Triage: background: history.list + run_batch
    Triage->>Notion: create/update cards

    Note over Triage: parallel fallback
    CoolifyCron->>Triage: python email_to_notion.py every 15 min
```

Push path is primary (~seconds). Existing cron stays as safety net until you remove it manually. Both paths share dedup via `processed_store.json`.

---

## Code changes

### 1. Extend [`email_to_notion.py`](email_to_notion.py)

**New persistent state** — `DATA_DIR/gmail_watch_state.json`:

```json
{ "historyId": "12345", "expiration": 1717000000000, "topicName": "projects/.../topics/gmail-email-triage" }
```

**New functions** (reuse existing `gmail_service()`, `load_store()`, `run_batch()`):

| Function | Purpose |
|----------|---------|
| `load_watch_state()` / `save_watch_state()` | Read/write watch state |
| `gmail_watch(svc)` | Call `users().watch(userId="me", body={topicName, labelIds, labelFilterBehavior})`; persist `historyId` + `expiration` |
| `fetch_history_ids(svc, start_history_id)` | Paginate `users().history().list(startHistoryId=..., historyTypes=["messageAdded"])`, collect message ids |
| `sync_from_push(svc, store, ctx, new_history_id)` | Lock → `history.list` from stored id → `run_batch` → save new `historyId` |
| `sync_incremental(svc, store, ctx)` | Existing cron path (unchanged query/limit) wrapped for reuse |

**History edge case** — if `history.list` returns **404** (history expired, e.g. watch was down >7 days):

1. Fall back to `fetch_incremental_ids()` (same as cron today).
2. Refresh `historyId` from `users().getProfile(userId="me")["historyId"]`.

**Cross-process lock** — cron (`docker exec`) and webhook run in separate processes. Wrap sync entry points with an exclusive `fcntl.flock` on `DATA_DIR/.sync.lock` so only one run processes at a time. If lock is held, webhook returns 200 anyway (Pub/Sub requirement) and logs skip; cron exits quietly or logs skip.

**New CLI flag**:

```bash
python email_to_notion.py --renew-watch   # call watch(), print expiration, exit 0
```

Keep all existing flags (`--since`, `--retry`, `--forget`, `--list`) unchanged.

**New env vars** (with defaults where sensible):

| Variable | Default | Purpose |
|----------|---------|---------|
| `GMAIL_PUBSUB_TOPIC` | *(required for watch)* | `projects/email-task-tracker-automation/topics/gmail-email-triage` |
| `GMAIL_WATCH_LABEL_IDS` | `INBOX` | Comma-separated label ids for watch filter |
| `GMAIL_WATCH_LABEL_BEHAVIOR` | `INCLUDE` | `INCLUDE` or `EXCLUDE` |

---

### 2. New [`webhook_server.py`](webhook_server.py)

FastAPI app, ~120 lines:

- **`GET /health`** — Coolify health check (returns `{"ok": true}`).
- **`POST /pubsub/gmail`** — Pub/Sub push handler:
  1. Verify `Authorization: Bearer` JWT via `google.oauth2.id_token.verify_oauth2_token` (audience = full push URL, e.g. `https://your-domain/pubsub/gmail`).
  2. Decode `message.data` (base64url JSON → `{emailAddress, historyId}`).
  3. Spawn **daemon thread** calling `sync_from_push(...)`.
  4. Return **200 immediately** (Gemini can take 30s+; Pub/Sub ack deadline defaults to 10s).
- **`startup` hook** — `bootstrap_secret_files()`, `gmail_service()`, call `gmail_watch()` if no state or expiration within 24h.

Env vars:

| Variable | Default | Purpose |
|----------|---------|---------|
| `WEBHOOK_HOST` | `0.0.0.0` | Bind address |
| `WEBHOOK_PORT` | `8080` | Port |
| `PUBSUB_PUSH_AUDIENCE` | *(required)* | Exact HTTPS URL of push endpoint (JWT audience) |

---

### 3. Dependencies — [`requirements.txt`](requirements.txt)

Add:

```
fastapi
uvicorn[standard]
```

(`google-auth` already present transitively for JWT verification.)

---

### 4. Container — [`Dockerfile`](Dockerfile) + [`docker-compose.yml`](docker-compose.yml)

**Dockerfile** — copy `webhook_server.py`; replace CMD:

```dockerfile
CMD ["uvicorn", "webhook_server:app", "--host", "0.0.0.0", "--port", "8080"]
```

**docker-compose.yml**:

- Expose `8080:8080`.
- Pass new env vars: `GMAIL_PUBSUB_TOPIC`, `PUBSUB_PUSH_AUDIENCE`, `GMAIL_WATCH_LABEL_IDS`, etc.

Cron still works via `docker exec ... python email_to_notion.py` — no change to exec path.

---

### 5. Docs — [`README.md`](README.md), [`.env.example`](.env.example), [`docs/operations.md`](docs/operations.md)

Add a **Gmail Push Setup** section covering GCP + Coolify steps below. Update architecture blurb from “cron-driven” to “push-driven with optional cron fallback”. Document new env vars and `--renew-watch`.

---

## GCP steps (you run after deploy)

Assuming push URL will be `https://<your-coolify-domain>/pubsub/gmail`:

```bash
# 1. Create push subscription (one-time)
gcloud pubsub subscriptions create gmail-email-triage-push \
  --project=email-task-tracker-automation \
  --topic=gmail-email-triage \
  --push-endpoint=https://<your-coolify-domain>/pubsub/gmail \
  --ack-deadline=30

# 2. Initial watch (automatic on container startup, or manual):
docker exec -it <container> python /app/email_to_notion.py --renew-watch
```

No Apps Script, no Cloud Run proxy — Pub/Sub pushes directly to Coolify.

---

## Coolify steps (you run after code deploy)

1. **Redeploy** with updated compose (port 8080 exposed).
2. **Assign domain** with HTTPS (e.g. `email-triage.yourdomain.com`).
3. Set env vars:
   - `GMAIL_PUBSUB_TOPIC=projects/email-task-tracker-automation/topics/gmail-email-triage`
   - `PUBSUB_PUSH_AUDIENCE=https://email-triage.yourdomain.com/pubsub/gmail` (must match subscription push endpoint exactly).
4. **Keep** existing scheduled task: `python /app/email_to_notion.py` every 15 min (fallback during transition).
5. **Add** daily scheduled task: `python /app/email_to_notion.py --renew-watch` (watch expires after ~7 days; Google recommends daily renewal).
6. Create Pub/Sub push subscription (GCP command above) pointing at your live URL.
7. Send a test email → check container logs for `[create]` / `[update]` within seconds.
8. When confident, remove the 15-min cron yourself.

---

## Testing plan (before/after deploy)

| Check | How |
|-------|-----|
| Watch registers | Logs show `historyId` + expiration on startup |
| Push delivery | Send email → webhook log within ~5s → Notion card |
| Dedup | Same email not reprocessed (store + run_batch skip) |
| Thread reply | Reply in thread updates existing card (not duplicate) |
| Lock | Trigger cron + push simultaneously → one run wins, no duplicate cards |
| Watch renewal | `--renew-watch` extends expiration |
| History 404 fallback | Simulate stale historyId → falls back to incremental query |
| Cron fallback | Stop webhook temporarily → 15-min cron still processes mail |

---

## File summary

| File | Action |
|------|--------|
| [`email_to_notion.py`](email_to_notion.py) | Add watch/history/sync/lock + `--renew-watch` |
| [`webhook_server.py`](webhook_server.py) | **New** — FastAPI Pub/Sub receiver |
| [`requirements.txt`](requirements.txt) | Add fastapi, uvicorn |
| [`Dockerfile`](Dockerfile) | New CMD, copy webhook |
| [`docker-compose.yml`](docker-compose.yml) | Port 8080 + env vars |
| [`.env.example`](.env.example) | Document new vars |
| [`README.md`](README.md) | Push setup + ops |
| [`docs/operations.md`](docs/operations.md) | Update architecture section |

No changes to Notion schema, Gemini prompts, or Telegram logic.
