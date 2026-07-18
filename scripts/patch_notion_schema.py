#!/usr/bin/env python3
"""Add missing properties to existing Notion DBs (idempotent)."""

import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
NOTION_API = "https://api.notion.com/v1"
VERSION = "2022-06-28"


def load_dotenv():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())


def h():
    return {
        "Authorization": f"Bearer {os.environ['NOTION_TOKEN']}",
        "Notion-Version": VERSION,
        "Content-Type": "application/json",
    }


def select_opts(pairs):
    return {"select": {"options": [{"name": n, "color": c} for n, c in pairs]}}


TRIAGE_PROPS = {
    "Project": select_opts([
        ("AcmeOps", "blue"),
        ("Northwind Broadcast", "brown"),
        ("Contoso HR", "green"),
        ("Northwind Retail", "orange"),
        ("Contoso Med", "pink"),
        ("Fabrikam IoT", "purple"),
        ("Fabrikam Meter", "yellow"),
        ("Adventure Works POS", "red"),
        ("Other", "gray"),
    ]),
    "Priority": select_opts([("High", "red"), ("Medium", "yellow"), ("Low", "gray")]),
    "Status": {
        "status": {
            "options": [
                {"name": "Not Started", "color": "default"},
                {"name": "Working", "color": "blue"},
                {"name": "Done", "color": "green"},
            ]
        }
    },
    "Type": select_opts([
        ("Bug", "red"), ("Feature", "blue"), ("Question", "yellow"), ("Other", "gray"),
    ]),
    "Summary": {"rich_text": {}},
    "ThreadId": {"rich_text": {}},
    "LastMessageId": {"rich_text": {}},
    "Email": {"url": {}},
    "Last email datetime": {"date": {}},
}

LOG_PROPS = {
    "Action": select_opts([
        ("create", "green"), ("update", "blue"), ("regenerate", "purple"), ("failed", "red"),
    ]),
    "MessageId": {"rich_text": {}},
    "When": {"rich_text": {}},
    "Card": {"url": {}},
}

# Empty skill pages only — full content: skill/gemini-context.md via sync_notion_skill.py
SKILL_LINES = [
    "Projects: AcmeOps, Northwind Broadcast, Contoso HR, Northwind Retail, Contoso Med, Fabrikam IoT, Fabrikam Meter, Adventure Works POS, Other",
    "",
    "Edit skill/gemini-context.md and run: python scripts/sync_notion_skill.py",
]


def patch_db(db_id: str, props: dict, label: str):
    r = requests.patch(f"{NOTION_API}/databases/{db_id}", headers=h(), json={"properties": props}, timeout=60)
    if not r.ok:
        sys.exit(f"{label} patch failed ({r.status_code}): {r.text}")
    names = sorted(r.json().get("properties", {}).keys())
    print(f"{label}: OK — properties now: {', '.join(names)}")


def seed_skill(page_id: str):
    r = requests.get(f"{NOTION_API}/blocks/{page_id}/children", headers=h(), timeout=30)
    r.raise_for_status()
    if r.json().get("results"):
        print("Skill page: already has content, skipping seed")
        return
    children = [
        {"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": line[:2000]}}]}}
        for line in SKILL_LINES if line or True
    ]
    # keep empty lines as spacer paragraphs with zero-width space
    children = []
    for line in SKILL_LINES:
        text = line if line else " "
        children.append({
            "object": "block", "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": text}}]},
        })
    r = requests.patch(f"{NOTION_API}/blocks/{page_id}/children", headers=h(),
                       json={"children": children}, timeout=60)
    if not r.ok:
        sys.exit(f"Skill seed failed ({r.status_code}): {r.text}")
    print("Skill page: seeded starter content")


def main():
    load_dotenv()
    triage = os.environ.get("NOTION_DB_ID")
    log = os.environ.get("LOG_DB_ID")
    skill = os.environ.get("SKILL_PAGE_ID")
    if not all([os.environ.get("NOTION_TOKEN"), triage]):
        sys.exit("Need NOTION_TOKEN and NOTION_DB_ID in .env")

    patch_db(triage, TRIAGE_PROPS, "Triage DB")
    if log:
        patch_db(log, LOG_PROPS, "Log DB")
    if skill:
        seed_skill(skill)
    print("\nDone. Open the triage DB in Notion and add a Board view grouped by Status.")


if __name__ == "__main__":
    main()
