#!/usr/bin/env python3
"""Rewrite Email URL on all triage cards to authuser=mailbox#all/threadId format."""

import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
if (ROOT / ".env").exists():
    import dotenv
    dotenv.load_dotenv()

from email_to_notion import (  # noqa: E402
    NOTION_API,
    NOTION_DB_ID,
    NOTION_HEADERS,
    bootstrap_secret_files,
    gmail_account_email,
    gmail_service,
    gmail_thread_url,
)


def _rich_text(prop: dict) -> str:
    items = prop.get("rich_text") or []
    return items[0].get("plain_text", "") if items else ""


def _title(prop: dict) -> str:
    items = prop.get("title") or []
    return items[0].get("plain_text", "") if items else ""


def query_all_pages():
    pages, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        r = requests.post(
            f"{NOTION_API}/databases/{NOTION_DB_ID}/query",
            headers=NOTION_HEADERS,
            json=body,
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        pages.extend(data["results"])
        if not data.get("has_more"):
            break
        cursor = data["next_cursor"]
        time.sleep(0.35)
    return pages


def main():
    bootstrap_secret_files()
    svc = gmail_service()
    mailbox = gmail_account_email(svc)
    print(f"Using mailbox: {mailbox}")

    patched = skipped = no_thread = 0
    for page in query_all_pages():
        props = page.get("properties", {})
        thread = _rich_text(props.get("ThreadId", {}))
        if not thread:
            no_thread += 1
            continue

        new_url = gmail_thread_url(mailbox, thread)
        old_url = (props.get("Email") or {}).get("url") or ""
        if old_url == new_url:
            skipped += 1
            continue

        r = requests.patch(
            f"{NOTION_API}/pages/{page['id']}",
            headers=NOTION_HEADERS,
            json={"properties": {"Email": {"url": new_url}}},
            timeout=30,
        )
        if r.ok:
            patched += 1
            name = _title(props.get("Name", {})) or page["id"]
            print(f"  {name[:70]}")
        else:
            print(f"  FAIL {page['id']}: {r.status_code} {r.text[:200]}")
        time.sleep(0.35)

    print(f"\nDone: {patched} updated, {skipped} already correct, {no_thread} missing ThreadId")


if __name__ == "__main__":
    main()
