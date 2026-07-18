# Email triage — operations & developer guide

This is for humans maintaining the automation. **Do not put this content on the Notion skill page** — that page is fetched every run and sent to Gemini; keep it limited to project context and triage rules only (see `skill/gemini-context.md`).

## Notion skill page

| Item | Detail |
|------|--------|
| Purpose | Trusted context for Gemini: `Projects:` line, triage rules, project descriptions |
| Env var | `SKILL_PAGE_ID` |
| Edit in | Notion UI (preferred) or edit `skill/gemini-context.md` and sync |
| Sync to Notion | `python scripts/sync_notion_skill.py` |

### `Projects:` line

The script parses a line like:

```text
Projects: AcmeOps, Northwind Retail, Contoso HR, Contoso Med, Fabrikam IoT, Fabrikam Meter, Adventure Works POS, Other
```

Names must match the **Project** select options on the triage database. Unknown values from the model are coerced to `Other`.

### What not to put on the skill page

- CLI commands, cron, Pub/Sub, Coolify, Docker
- Dedup, ThreadId, Gmail API, or store file paths
- How the script works internally
- GitHub integration plans, confidentiality disclaimers for operators

Those belong here or in [README.md](../README.md).

## Architecture (short)

1. **Push (primary):** Gmail `users.watch` → Cloud Pub/Sub → `webhook_server.py` POST
   `/pubsub/gmail` → `history.list` → `run_batch` in `email_to_notion.py`.
2. **Cron fallback (optional):** Coolify scheduled task runs `email_to_notion.py` (incremental
   Gmail search). Uses the same dedup store; `.sync.lock` prevents overlapping runs.
3. Dedup by message id in `processed_store.json` on `DATA_DIR`. Watch cursor in
   `gmail_watch_state.json`.
4. Create vs update is **not** decided by Gemini — Notion is queried by Gmail `threadId`.
5. One Gemini call per email (create: title, project, priority, type, summary; update: priority + summary).
6. Optional Telegram run summary; optional append-only row in `LOG_DB_ID` database.

Renew watch daily: `python email_to_notion.py --renew-watch` (Gmail watch expires ~7 days).

## CLI

```bash
python email_to_notion.py                    # incremental (cron fallback)
python email_to_notion.py --renew-watch      # renew Gmail Pub/Sub watch
python email_to_notion.py --since 2026-05-01 # backfill
python email_to_notion.py --list 20        # inspect local store
python email_to_notion.py --forget MSG_ID    # drop id for reprocessing
python email_to_notion.py --retry MSG_ID     # regenerate one card
```

In Docker: `docker exec -it <container> python /app/email_to_notion.py --list`

## Notion resources

| Resource | Env | Role |
|----------|-----|------|
| Triage Kanban DB | `NOTION_DB_ID` | Task cards |
| Skill page | `SKILL_PAGE_ID` | Gemini context only |
| Processing log | `LOG_DB_ID` | Optional human-readable mirror (never used for dedup) |

Initialize or patch schema:

```bash
python scripts/init_notion.py --parent PAGE_ID --write-env
python scripts/patch_notion_schema.py
```

## Environment

See [README.md](../README.md#environment-variables) for all variables. Model ids: `GEMINI_PRIMARY_MODEL`, `GEMINI_FALLBACK_MODEL`, or `GEMINI_MODELS`.

## Fixing bad cards

1. Tune triage rules or project notes on the skill page (or sync from `skill/gemini-context.md`).
2. `python email_to_notion.py --retry <gmail_message_id>` to regenerate one card.
3. `python email_to_notion.py --forget <id>` then re-run if you need a full re-ingest.

## Planned (not built)

- GitHub code-fix stage (separate from email triage; would append suggestions to cards only).

## History

Design discussion: [2026-06-01-chat-transcript.md](2026-06-01-chat-transcript.md)
