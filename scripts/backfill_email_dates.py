#!/usr/bin/env python3
"""
Backfill Notion triage DB "Last email datetime" from Gmail only (no Gemini).

Loads all triage cards, fetches Gmail metadata only for each card's LastMessageId
(fallback: latest message in ThreadId), then patches the date property.
"""

from __future__ import annotations

import argparse
import datetime
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from email_to_notion import (  # noqa: E402
    NOTION_API,
    NOTION_DB_ID,
    NOTION_HEADERS,
    NOTION_PAUSE_SEC,
    GMAIL_PAUSE_SEC,
    TITLE_PROP,
    _notion_date_prop,
    bootstrap_secret_files,
    gmail_service,
    message_received_at,
    notion_request,
)

BATCH_SIZE = 10
DATE_PROP = "Last email datetime"


def _rich_text(props: dict, name: str) -> str:
    try:
        return props[name]["rich_text"][0]["plain_text"].strip()
    except (KeyError, IndexError, TypeError):
        return ""


def _title(props: dict) -> str:
    try:
        t = props[TITLE_PROP]["title"]
        return t[0]["plain_text"].strip() if t else ""
    except (KeyError, IndexError, TypeError):
        return ""


def _has_date(props: dict) -> bool:
    d = props.get(DATE_PROP, {}).get("date") or {}
    return bool(d.get("start"))


def query_all_triage_pages() -> list[dict]:
    pages, cursor = [], None
    while True:
        body: dict = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        r = notion_request(
            "POST",
            f"{NOTION_API}/databases/{NOTION_DB_ID}/query",
            headers=NOTION_HEADERS,
            json=body,
            timeout=60,
        )
        r.raise_for_status()
        data = r.json()
        pages.extend(data.get("results", []))
        if not data.get("has_more"):
            break
        cursor = data["next_cursor"]
    return pages


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _gmail_get_metadata(svc, msg_id: str) -> datetime.datetime | None:
    try:
        msg = svc.users().messages().get(
            userId="me", id=msg_id, format="metadata"
        ).execute()
    except Exception as e:
        print(f"[gmail] {msg_id}: {e}")
        return None
    headers = {
        h["name"].lower(): h["value"]
        for h in msg.get("payload", {}).get("headers", [])
    }
    return message_received_at(msg, headers)


def gmail_fetch_dates(svc, msg_ids: list[str]) -> dict[str, datetime.datetime | None]:
    """Fetch internalDate via metadata GET (batched, with retry for rate limits)."""
    dates: dict[str, datetime.datetime | None] = {}
    ids = list(dict.fromkeys(mid for mid in msg_ids if mid))
    if not ids:
        return dates

    pending = list(ids)

    def make_cb(batch_results: dict, failed: list):
        def cb(request_id, response, exception):
            if exception:
                failed.append(request_id)
                batch_results[request_id] = None
                return
            headers = {
                h["name"].lower(): h["value"]
                for h in response.get("payload", {}).get("headers", [])
            }
            batch_results[request_id] = message_received_at(response, headers)

        return cb

    while pending:
        failed: list[str] = []
        for chunk in _chunks(pending, BATCH_SIZE):
            batch_results: dict[str, datetime.datetime | None] = {}
            batch = svc.new_batch_http_request(callback=make_cb(batch_results, failed))
            for mid in chunk:
                batch.add(
                    svc.users().messages().get(userId="me", id=mid, format="metadata"),
                    request_id=mid,
                )
            batch.execute()
            dates.update(batch_results)
            if GMAIL_PAUSE_SEC > 0:
                time.sleep(GMAIL_PAUSE_SEC)
        if not failed:
            break
        print(f"[gmail] retrying {len(failed)} ids sequentially…")
        pending = []
        for mid in failed:
            if GMAIL_PAUSE_SEC > 0:
                time.sleep(GMAIL_PAUSE_SEC)
            dt = _gmail_get_metadata(svc, mid)
            dates[mid] = dt
            if dt is None:
                pending.append(mid)
        if pending == failed:
            break
        pending = [m for m in failed if dates.get(m) is None]

    return dates


def gmail_latest_in_thread(svc, thread_id: str) -> datetime.datetime | None:
    try:
        t = svc.users().threads().get(
            userId="me", id=thread_id, format="metadata"
        ).execute()
    except Exception as e:
        print(f"[gmail] thread {thread_id}: {e}")
        return None
    best: datetime.datetime | None = None
    for m in t.get("messages", []):
        headers = {
            h["name"].lower(): h["value"]
            for h in m.get("payload", {}).get("headers", [])
        }
        dt = message_received_at(m, headers)
        if dt and (best is None or dt > best):
            best = dt
    return best


def patch_page_date(page_id: str, dt: datetime.datetime) -> bool:
    r = notion_request(
        "PATCH",
        f"{NOTION_API}/pages/{page_id}",
        headers=NOTION_HEADERS,
        json={"properties": _notion_date_prop(dt)},
        timeout=30,
    )
    if not r.ok:
        print(f"[notion] patch {page_id} failed ({r.status_code}): {r.text[:200]}")
        return False
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Backfill Last email datetime on triage cards (Gmail only, no Gemini)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Update cards that already have Last email datetime",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print actions without patching Notion",
    )
    args = parser.parse_args()

    bootstrap_secret_files()
    svc = gmail_service()

    print("Querying Notion triage database…")
    pages = query_all_triage_pages()
    print(f"  {len(pages)} cards")

    to_update: list[tuple[dict, str, str]] = []  # page, msg_id, thread_id
    skipped = 0
    for page in pages:
        props = page.get("properties", {})
        if _has_date(props) and not args.force:
            skipped += 1
            continue
        to_update.append((
            page,
            _rich_text(props, "LastMessageId"),
            _rich_text(props, "ThreadId"),
        ))

    msg_ids = [mid for _, mid, _ in to_update if mid]
    print(f"  {len(to_update)} need dates ({skipped} already set)")
    print(f"Fetching Gmail metadata for {len(set(msg_ids))} message ids…")
    gmail_dates = gmail_fetch_dates(svc, msg_ids)
    ok_gmail = sum(1 for v in gmail_dates.values() if v)
    print(f"  {ok_gmail} timestamps resolved")

    thread_cache: dict[str, datetime.datetime | None] = {}
    updated = missing = failed = 0

    for page, msg_id, thread_id in to_update:
        page_id = page["id"]
        title = _title(page.get("properties", {})) or page_id[:8]

        dt = gmail_dates.get(msg_id) if msg_id else None
        if dt is None and thread_id:
            if thread_id not in thread_cache:
                if GMAIL_PAUSE_SEC > 0:
                    time.sleep(GMAIL_PAUSE_SEC)
                thread_cache[thread_id] = gmail_latest_in_thread(svc, thread_id)
            dt = thread_cache[thread_id]

        if dt is None:
            print(f"[skip] no date  {title!r}  msg={msg_id or '?'} thread={thread_id or '?'}")
            missing += 1
            continue

        label = dt.strftime("%Y-%m-%d %H:%M UTC")
        if args.dry_run:
            print(f"[dry-run] {title!r} -> {label}")
            updated += 1
            continue

        if patch_page_date(page_id, dt):
            print(f"[ok] {title!r} -> {label}")
            updated += 1
        else:
            failed += 1

    print(
        f"\nDone: {updated} updated, {skipped} skipped (already set), "
        f"{missing} no Gmail date, {failed} failed"
    )
    if args.dry_run:
        print("(dry-run — no Notion changes written)")


if __name__ == "__main__":
    main()
