# Email → Notion Triage Agent

> **Note:** Example Notion project names in this public release are **fictional** placeholders (AcmeOps, Contoso, Fabrikam, …). Do not commit a real employer portfolio list.

## Overview

Push-driven Gmail → Notion Kanban triage: Pub/Sub webhook (FastAPI) classifies each email with Gemini and upserts a card (thread dedup, retries, Telegram run summary). Optional 15-minute poll fallback. Self-hosted on Coolify.

## Links

- **Repo:** https://github.com/MS-Jahan/ai-email-task-automation-public
- **Live demo:** self-hosted only
- **Architecture signal:** Pub/Sub push → FastAPI webhook → Gemini classification → Notion Kanban

## Key Features

- Near-real-time Gmail Pub/Sub ingest (+ optional cron poll)
- Gemini structured classification (project, priority, type, summary)
- Notion Kanban upsert by Gmail `threadId`
- Skill page injection for triage rules / project list
- Telegram run summaries; poison-email isolation

## Tech Stack

**Python** · FastAPI / Uvicorn · Gmail API · Pub/Sub · Notion API · Gemini · Telegram Bot API · Coolify / Docker

## Dependencies

From `requirements.txt`:

- `fastapi`, `uvicorn[standard]`, `google-api-python-client`, `google-auth-oauthlib`
- `google-genai`, `requests`, `python-dotenv`

```bash
pip install -r requirements.txt
```

## How to run locally

Follow **Setup** below: Notion init script, `.env` from `.env.example`, then webhook server + optional poller. See `docs/operations.md`.

---

## What it does each run

1. Lists new Gmail messages, skips ones already handled (dedup on message id).
2. For each new message: looks up a Notion card by Gmail `threadId`.
   - Found -> updates that card (replies in a thread update the existing task).
   - Not found -> creates a new card.
3. Fetches an optional **skill** page from Notion (project names, descriptions,
   triage rules) and injects it into the Gemini prompt.
4. Gemini reads the email + screenshots and returns structured JSON (title, project,
   priority, type, summary). Screenshots and full original text are saved on the card.
5. Optionally appends a row to a Notion **Processing Log** database (browse-only mirror).
6. Sends a Telegram summary of the run.

## Precautions built in

- Email text is treated as untrusted data; the model is told never to follow
  instructions inside it, and its output is validated/coerced before it touches Notion.
- Only image attachments are read. PDFs, docs, sheets and links are ignored, never fetched.
- Images over Notion's 5MB limit are still analyzed by AI but not uploaded (a note is left).
- One bad email can't crash the run. Unprocessable "poison" emails are retried a few
  times, then dropped with a Telegram alert.
- If **all** Gemini keys/models fail after **3 full retry rounds** (30s apart by default),
  the run **stops immediately** — remaining emails in that batch are skipped — and
  Telegram gets a fatal error with traceback. Tune via `GEMINI_ROUND_RETRIES` and
  `GEMINI_ROUND_PAUSE_SEC`. Emails already processed in that run are saved; the
  failed message is **not** marked processed so the next run retries it.
- Gmail scope is read-only. Attachments are held in memory only (no temp files on disk).

---

## Setup

### 1. Notion (automated setup — recommended)

Your integration must be **connected to at least one page** before the API can create anything.

1. In Notion, create a page (e.g. **Email Automation**).
2. Open it → **⋯** (top right) → **Connections** → turn on your integration
   (e.g. `email-notion-automation`).
3. Copy the page id from the browser URL (32-character hex at the end).
4. Run the initializer (creates the Kanban DB, processing log, and skill page):

```bash
pip install requests   # if not already installed
python scripts/init_notion.py --parent YOUR_PAGE_ID --write-env
```

Or put `NOTION_PARENT_PAGE_ID=...` in `.env` and run:

```bash
python scripts/init_notion.py --write-env
```

Check integration access only:

```bash
python scripts/init_notion.py --check
```

Then in Notion: open **Email Triage — Tasks** → **+ New view** → **Board** → group by **Status**.

#### Manual alternative

Create a database (view as Board, grouped by Status) with these properties:

| Property | Type |
|---|---|
| Name | Title |
| Project | Select |
| Priority | Select (High / Medium / Low) |
| Status | Status (Not Started / Working / Done) |
| Type | Select (Bug / Feature / Question / Other) |
| Summary | Text |
| ThreadId | Text  (dedup key; hide from card layout) |
| LastMessageId | Text |
| Last email datetime | Date (Gmail time of last processed message in thread, not cron time) |
| Email | URL |

Existing cards get **Last email datetime** on the next email processed for that thread, or via `--retry <messageId>`.

Create an internal integration at [notion.so/my-integrations](https://www.notion.so/my-integrations),
copy its token, then connect the integration to this database (••• menu -> Connections).
Copy the database id from its URL.

### 2. Skill page (optional, recommended)

The Notion page at `SKILL_PAGE_ID` is **only** Gemini context: the `Projects:` line,
triage rules, and project descriptions. It is sent to the model every run — do not put
CLI, deployment, or architecture notes there. See [docs/operations.md](docs/operations.md).

Edit in Notion, or edit `skill/gemini-context.md` in the repo and sync:

```bash
python scripts/sync_notion_skill.py
```

Set `SKILL_PAGE_ID` to the page id from its URL. If unset, built-in defaults are used.

### 3. Processing log database (optional)

For a browsable history in Notion (without using Notion as the dedup store), create a
second database with:

| Property | Type |
|---|---|
| Name | Title |
| Action | Select |
| MessageId | Text |
| When | Text |
| Card | URL |

Share it with your integration and set `LOG_DB_ID`. Rows are append-only and never
read back by the script. Dedup stays in `processed_store.json` on the persistent volume.

### 4. Gmail OAuth (done once, locally)

1. In Google Cloud Console: enable the Gmail API, create an OAuth client of type
   **Desktop app**, download it as `credentials.json`.
2. On your laptop, put `credentials.json` next to the script and run once:
   `python email_to_notion.py`
   A browser opens for consent; afterwards `token.json` is written. That file holds the
   refresh token the server uses headlessly.

### 5. Telegram (optional)

Message @BotFather -> `/newbot` -> copy the token. Message your new bot once, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` and copy your numeric chat id.

### 6. Gmail Pub/Sub push (recommended)

Requires a GCP project with the Gmail API and Pub/Sub enabled.

1. Create topic `gmail-email-triage` (or your name) and grant publish to Gmail:

```bash
gcloud pubsub topics add-iam-policy-binding gmail-email-triage \
  --project=YOUR_PROJECT \
  --member="serviceAccount:gmail-api-push@system.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

2. Deploy to Coolify (step 7), assign an **HTTPS domain**, and set `GMAIL_PUBSUB_TOPIC`.

3. Create a **push subscription** with **one** of these auth methods (401 usually means
   neither is configured):

**Option A — query token (simplest):** set `PUBSUB_WEBHOOK_SECRET` in Coolify to a long
random string. Put the same value in the subscription URL:

```bash
gcloud pubsub subscriptions create gmail-email-triage-push \
  --project=YOUR_PROJECT \
  --topic=gmail-email-triage \
  --push-endpoint='https://your-domain.example/pubsub/gmail?token=YOUR_LONG_SECRET' \
  --ack-deadline=30
```

**Option B — JWT (authenticated push):** create a service account, grant Pub/Sub agent
token creator, set `PUBSUB_PUSH_AUDIENCE` to the push URL (no query string):

```bash
# PROJECT_NUMBER from: gcloud projects describe YOUR_PROJECT --format='value(projectNumber)'
export PROJECT_NUMBER=123456789
export PUSH_SA=pubsub-push@YOUR_PROJECT.iam.gserviceaccount.com

gcloud iam service-accounts create pubsub-push --project=YOUR_PROJECT  # once

gcloud projects add-iam-policy-binding YOUR_PROJECT \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role="roles/iam.serviceAccountTokenCreator"

gcloud pubsub subscriptions create gmail-email-triage-push \
  --project=YOUR_PROJECT \
  --topic=gmail-email-triage \
  --push-endpoint=https://your-domain.example/pubsub/gmail \
  --push-auth-service-account="${PUSH_SA}" \
  --push-auth-token-audience=https://your-domain.example/pubsub/gmail \
  --ack-deadline=30
```

Set `PUBSUB_PUSH_AUDIENCE` and optionally `PUBSUB_PUSH_SERVICE_ACCOUNT=${PUSH_SA}` to match.

4. On container startup the app registers `users.watch()` automatically if the watch is
   missing or expiring within 24 hours. You can also run manually:

```bash
docker exec -it <container> python /app/email_to_notion.py --renew-watch
```

5. Add a **daily** Coolify scheduled task: `python /app/email_to_notion.py --renew-watch`
   (Gmail watch expires after ~7 days).

### 7. Deploy on Coolify

1. New Resource -> Docker Compose (point it at this repo).
2. **Environment variables**: set everything from `.env.example` in the Environment tab.
   For `GMAIL_CREDENTIALS_JSON` and `GMAIL_TOKEN_JSON`, paste the full contents of the
   two files from step 4 (each as a single line). These seed the volume on first run.
   Set `GMAIL_PUBSUB_TOPIC` and `PUBSUB_PUSH_AUDIENCE` for push (step 6).
3. **Persistent storage**: the compose file declares the `triage-data` volume at
   `/app/data`. This keeps `token.json`, `processed_store.json`, watch state, and retry
   state across restarts. Confirm it under the resource's Storage tab.
4. In Coolify, set the application **port to 8080** (container internal port; do not map
   host ports in compose — Coolify's proxy routes HTTPS to the container).
5. Assign a domain with HTTPS (required for Pub/Sub push) and deploy. The container runs
   `uvicorn` (`webhook_server.py`) on `0.0.0.0:8080`.
6. **Scheduled tasks** (in container `email-triage`):
   - **Fallback poll** (optional during transition): `*/15 * * * *` →
     `python /app/email_to_notion.py`
   - **Watch renewal** (required): daily → `python /app/email_to_notion.py --renew-watch`
7. Complete Pub/Sub push subscription setup (step 6.3).

### 8. First-run check

Send a test email. Within a few seconds you should see `[create]` in container logs and a
Notion card. `GET https://your-domain.example/health` should return `{"ok": true}`.
Trigger the fallback cron once if you keep it, to confirm `docker exec` still works.

---

## CLI (local or `docker exec`)

Run inside the container (or locally with the same env and `DATA_DIR`):

```bash
# Normal incremental run (cron fallback poll)
python email_to_notion.py

# Renew Gmail Pub/Sub watch (run daily on Coolify)
python email_to_notion.py --renew-watch

# Backfill: process all mail from a date through now (skips ids already in store)
python email_to_notion.py --since 2026-05-01
python email_to_notion.py --since "2026-05-01 09:00"

# Inspect the local store (message id, subject, snippet, card link)
python email_to_notion.py --list
python email_to_notion.py --list 50

# Remove one id so the next run reprocesses it
python email_to_notion.py --forget 18abc123def456

# Re-fetch one message and regenerate its Notion card (bad AI output)
python email_to_notion.py --retry 18abc123def456

# Backfill "Last email datetime" on existing cards (Gmail only, no Gemini)
python scripts/backfill_email_dates.py
python scripts/backfill_email_dates.py --dry-run   # preview
python scripts/backfill_email_dates.py --force    # overwrite existing dates
```

On Coolify:

```bash
docker exec -it <container> python /app/email_to_notion.py --list
```

The store file is `processed_store.json` under `DATA_DIR` (default `/app/data` in Docker).

---

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `GEMINI_FREE_KEY` | yes | Comma-separated free API keys (tried first) |
| `GEMINI_PAID_KEY` | no | Comma-separated paid keys (after all free keys fail) |
| `GEMINI_PRIMARY_MODEL` | no | First model to try (default `gemini-3-flash`) |
| `GEMINI_FALLBACK_MODEL` | no | Second model per key (default `gemini-3.1-flash-lite`) |
| `GEMINI_MODELS` | no | Comma-separated list; overrides PRIMARY+FALLBACK |
| `GEMINI_TEMPERATURE` | no | Model temperature (default `0.2`) |
| `GEMINI_ROUND_RETRIES` | no | Full passes (all free → paid) before fatal stop (default `3`) |
| `GEMINI_ROUND_PAUSE_SEC` | no | Seconds between passes (default `30`) |
| `GEMINI_KEY_PAUSE_SEC` | no | Seconds before next key / before paid tier (default `2`) |
| `GEMINI_ATTEMPT_PAUSE_SEC` | no | Seconds between models on the same key (default `1`) |
| `NOTION_TOKEN` | yes | Internal integration token |
| `NOTION_DB_ID` | yes | Triage Kanban database id |
| `NOTION_API_VERSION` | no | Notion API version header (default `2022-06-28`) |
| `NOTION_TITLE_PROP` | no | Title property name on triage DB (default `Name`) |
| `SKILL_PAGE_ID` | no | Notion page for projects + instructions |
| `LOG_DB_ID` | no | Processing log database id |
| `TELEGRAM_BOT_TOKEN` | no | Run summary notifications |
| `TELEGRAM_CHAT_ID` | no | Your chat id |
| `TELEGRAM_PAUSE_SEC` | no | Min gap between Telegram sends (default `0.5`) |
| `NOTION_API_PAUSE_SEC` | no | Min gap between Notion API calls (default `0.35`) |
| `GMAIL_API_PAUSE_SEC` | no | Optional Gmail spacing (default `0` = off) |
| `GMAIL_CREDENTIALS_JSON` | yes* | OAuth client JSON (one line) |
| `GMAIL_TOKEN_JSON` | yes* | OAuth token JSON (one line) |
| `GMAIL_USER` | no | Force `authuser=` in Gmail thread links |
| `GMAIL_INCREMENTAL_QUERY` | no | Gmail search for cron fallback runs (default `newer_than:1d -in:chats`) |
| `GMAIL_INCREMENTAL_LIMIT` | no | Max messages per incremental run (default `25`) |
| `GMAIL_PUBSUB_TOPIC` | yes* | Full topic name for `users.watch` (e.g. `projects/.../topics/gmail-email-triage`) |
| `GMAIL_WATCH_LABEL_IDS` | no | Comma-separated label ids to watch (default `INBOX`) |
| `GMAIL_WATCH_LABEL_BEHAVIOR` | no | `INCLUDE` or `EXCLUDE` (default `INCLUDE`) |
| `GMAIL_WATCH_RENEW_WITHIN_MS` | no | Renew watch if expiring within this many ms (default `86400000` = 24h) |
| `PUBSUB_PUSH_AUDIENCE` | opt* | Push URL for JWT verify (Option B); must match `--push-auth-token-audience` |
| `PUBSUB_PUSH_SERVICE_ACCOUNT` | no | Expected JWT `email` claim (Option B) |
| `PUBSUB_WEBHOOK_SECRET` | opt* | Shared secret for `?token=` on push URL (Option A) |
| `DATA_DIR` | no | Persistent state path (default `/app/data` in compose) |
| `MAX_TRACKED_IDS` | no | Rolling store size (default `3000`) |
| `MAX_EMAIL_RETRIES` | no | Retries before giving up on one message (default `3`) |
| `BODY_MODEL_LIMIT` | no | Max email chars sent to Gemini (default `6000`) |
| `BODY_STORE_LIMIT` | no | Max chars stored on Notion card (default `20000`) |
| `STORE_SNIPPET_LEN` | no | Snippet length in local store (default `90`) |
| `NOTION_UPLOAD_MAX_BYTES` | no | Max image upload to Notion (default 5MB) |
| `AI_IMAGE_MAX_BYTES` | no | Max image size sent to Gemini (default 18MB) |

\*After first run on the volume, the files on disk are authoritative; env vars only seed them.

\*Push mode needs `GMAIL_PUBSUB_TOPIC` plus **either** `PUBSUB_WEBHOOK_SECRET` (Option A) **or**
`PUBSUB_PUSH_AUDIENCE` with authenticated push (Option B). Cron fallback only needs Gmail OAuth.

---

## Notes / tuning

- Set `GEMINI_PRIMARY_MODEL` / `GEMINI_FALLBACK_MODEL` (or `GEMINI_MODELS`) from AI Studio.
- `CREATE_PROMPT` / `UPDATE_PROMPT` in the script are where most quality tuning happens.
- If the title property isn't `Name`, set `NOTION_TITLE_PROP`. If Status is a Select, not a
  Status property, adjust the block in `create_card`.
- **Client confidentiality**: email text and screenshots are sent to Google's Gemini API.
  Decide if that's acceptable for your projects before enabling on real client mail.

## Storage design

| What | Where | Why |
|---|---|---|
| Dedup / retry state | `processed_store.json` on volume | Fast, no API calls, survives restarts |
| Gmail watch / history | `gmail_watch_state.json` on volume | Push sync cursor + watch expiration |
| Skill / instructions | Notion page (`SKILL_PAGE_ID`) | Easy to edit, no redeploy |
| Human-readable history | Optional Notion log (`LOG_DB_ID`) | Browse in Notion; not used for logic |

Notion's API has no monthly quota for personal use; rate limit is ~3 req/sec. Google Sheets
would work for a log mirror too, but Notion is already integrated here.
