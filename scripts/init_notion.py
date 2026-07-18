#!/usr/bin/env python3
"""
Create Notion resources for the email triage agent.

Prerequisite (one-time, in the Notion UI):
  1. Create any page (e.g. "Email Automation").
  2. Open it -> ... menu -> Connections -> add your integration
     ("email-notion-automation" or whatever you named it).
  3. Copy the page id from the URL:
       https://www.notion.so/Your-Page-Title-abc123def456...
       The id is the 32-char hex at the end (with or without dashes).

Usage:
  export NOTION_TOKEN=secret_...
  python scripts/init_notion.py --parent YOUR_PAGE_ID

  # Or put NOTION_PARENT_PAGE_ID in .env and run:
  python scripts/init_notion.py

  # Check integration access without creating anything:
  python scripts/init_notion.py --check
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

PROJECT_OPTIONS = [
    ("AcmeOps", "blue"),
    ("Northwind Broadcast", "brown"),
    ("Contoso HR", "green"),
    ("Northwind Retail", "orange"),
    ("Contoso Med", "pink"),
    ("Fabrikam IoT", "purple"),
    ("Fabrikam Meter", "yellow"),
    ("Adventure Works POS", "red"),
    ("Other", "gray"),
]

SKILL_MD = ROOT / "skill" / "gemini-context.md"


def skill_template() -> str:
    if SKILL_MD.exists():
        return SKILL_MD.read_text()
    names = ", ".join(n for n, _ in PROJECT_OPTIONS if n != "Other")
    return f"""Projects: {names}, Other

## Triage rules

- Production outage or payment failure → Priority: High, Type: Bug
- Vague "please check" → Type: Question, Priority: Medium
- Feature request without deadline → Type: Feature, Priority: Low or Medium
"""


def load_dotenv():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if key and key not in os.environ:
            os.environ[key] = val


def normalize_id(raw: str) -> str:
    """Accept dashed or undashed 32-hex Notion ids."""
    s = raw.strip().replace("-", "")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", s):
        sys.exit(f"Invalid Notion id: {raw!r} (expected 32 hex characters)")
    return f"{s[:8]}-{s[8:12]}-{s[12:16]}-{s[16:20]}-{s[20:]}"


def headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def rt(text: str) -> list:
    return [{"type": "text", "text": {"content": text[:2000]}}]


def select_options(names_colors):
    return {"select": {"options": [{"name": n, "color": c} for n, c in names_colors]}}


def triage_db_schema() -> dict:
    return {
        "Name": {"title": {}},
        "Project": select_options(PROJECT_OPTIONS),
        "Priority": select_options([("High", "red"), ("Medium", "yellow"), ("Low", "gray")]),
        "Status": {
            "status": {
                "options": [
                    {"name": "Not Started", "color": "default"},
                    {"name": "Working", "color": "blue"},
                    {"name": "Done", "color": "green"},
                ]
            }
        },
        "Type": select_options([
            ("Bug", "red"),
            ("Feature", "blue"),
            ("Question", "yellow"),
            ("Other", "gray"),
        ]),
        "Summary": {"rich_text": {}},
        "ThreadId": {"rich_text": {}},
        "LastMessageId": {"rich_text": {}},
        "Email": {"url": {}},
        "Last email datetime": {"date": {}},
    }


def log_db_schema() -> dict:
    return {
        "Name": {"title": {}},
        "Action": select_options([
            ("create", "green"),
            ("update", "blue"),
            ("regenerate", "purple"),
            ("failed", "red"),
        ]),
        "MessageId": {"rich_text": {}},
        "When": {"rich_text": {}},
        "Card": {"url": {}},
    }


def create_database(h: dict, parent_id: str, title: str, properties: dict) -> dict:
    payload = {
        "parent": {"type": "page_id", "page_id": parent_id},
        "title": [{"type": "text", "text": {"content": title}}],
        "properties": properties,
    }
    r = requests.post(f"{NOTION_API}/databases", headers=h, json=payload, timeout=60)
    if not r.ok:
        sys.exit(f"Create database {title!r} failed ({r.status_code}): {r.text}")
    return r.json()


def paragraph_blocks(text: str) -> list:
    blocks = []
    for chunk in text.strip().split("\n\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if chunk.startswith("## "):
            blocks.append({
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": rt(chunk[3:])},
            })
        elif chunk.startswith("**") and "**" in chunk[3:]:
            blocks.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": rt(chunk.replace("**", ""))},
            })
        else:
            for line in chunk.split("\n"):
                line = line.strip()
                if line:
                    blocks.append({
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {"rich_text": rt(line)},
                    })
    return blocks


def create_skill_page(h: dict, parent_id: str) -> dict:
    payload = {
        "parent": {"type": "page_id", "page_id": parent_id},
        "properties": {
            "title": [{"type": "text", "text": {"content": "Email Triage — Skill & Instructions"}}]
        },
        "children": paragraph_blocks(skill_template()),
    }
    r = requests.post(f"{NOTION_API}/pages", headers=h, json=payload, timeout=60)
    if not r.ok:
        sys.exit(f"Create skill page failed ({r.status_code}): {r.text}")
    return r.json()


def id_compact(obj: dict) -> str:
    return obj["id"].replace("-", "")


def check_access(h: dict) -> None:
    r = requests.get(f"{NOTION_API}/users/me", headers=h, timeout=30)
    r.raise_for_status()
    bot = r.json()
    print(f"Integration OK: {bot.get('name')} (workspace: {bot.get('bot', {}).get('workspace_name', '?')})")

    r = requests.post(
        f"{NOTION_API}/search",
        headers=h,
        json={"page_size": 5},
        timeout=30,
    )
    r.raise_for_status()
    results = r.json().get("results", [])
    if not results:
        print(
            "\nNo pages shared with this integration yet.\n"
            "In Notion: create a page -> ... -> Connections -> add your integration,\n"
            "then run this script with --parent <that page id>.\n"
        )
        sys.exit(1)
    print(f"Shared pages/databases visible to integration: {len(results)}")
    for item in results[:5]:
        title = "(untitled)"
        if item.get("object") == "page":
            props = item.get("properties", {})
            t = props.get("title") or props.get("Name")
            if t and t.get("title"):
                title = t["title"][0]["plain_text"]
        elif item.get("object") == "database":
            t = item.get("title", [])
            if t:
                title = t[0]["plain_text"]
        print(f"  - {title}: {item['id']}")


def patch_env(updates: dict) -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        print("\nAdd these to your .env:\n")
        for k, v in updates.items():
            print(f"{k}={v}")
        return
    lines = env_path.read_text().splitlines()
    keys_done = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in updates:
            out.append(f"{key}={updates[key]}")
            keys_done.add(key)
        else:
            out.append(line)
    for key, val in updates.items():
        if key not in keys_done:
            out.append(f"{key}={val}")
    env_path.write_text("\n".join(out) + "\n")
    print(f"\nUpdated {env_path} with new ids.")


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Initialize Notion databases for email triage")
    parser.add_argument("--parent", help="Parent Notion page id (must be shared with integration)")
    parser.add_argument("--check", action="store_true", help="Verify token and shared pages only")
    parser.add_argument("--write-env", action="store_true", help="Write ids into .env")
    args = parser.parse_args()

    token = os.environ.get("NOTION_TOKEN")
    if not token:
        sys.exit("Set NOTION_TOKEN in .env or the environment.")

    h = headers(token)
    if args.check:
        check_access(h)
        return

    parent_raw = args.parent or os.environ.get("NOTION_PARENT_PAGE_ID")
    if not parent_raw:
        sys.exit(
            "Missing parent page id.\n"
            "  1. In Notion, create a page and connect your integration to it.\n"
            "  2. Run: python scripts/init_notion.py --parent <page-id-from-url>\n"
            "     Or set NOTION_PARENT_PAGE_ID in .env\n"
        )

    parent_id = normalize_id(parent_raw)
    print(f"Using parent page: {parent_id}")

    triage = create_database(h, parent_id, "Email Triage — Tasks", triage_db_schema())
    log_db = create_database(h, parent_id, "Email Triage — Processing Log", log_db_schema())
    skill = create_skill_page(h, parent_id)

    updates = {
        "NOTION_DB_ID": id_compact(triage),
        "LOG_DB_ID": id_compact(log_db),
        "SKILL_PAGE_ID": id_compact(skill),
    }

    print("\nCreated successfully:\n")
    print(f"  Kanban database:  {triage.get('url')}")
    print(f"  Processing log:   {log_db.get('url')}")
    print(f"  Skill page:       {skill.get('url')}")
    print("\n.env values:")
    for k, v in updates.items():
        print(f"  {k}={v}")

    print(
        "\nNext steps in Notion (UI):\n"
        "  1. Open 'Email Triage — Tasks' -> add a Board view grouped by Status.\n"
        "  2. Hide ThreadId and LastMessageId from the card layout (optional).\n"
        "  3. Edit the skill page with your real project notes.\n"
    )

    if args.write_env:
        patch_env(updates)


if __name__ == "__main__":
    main()
