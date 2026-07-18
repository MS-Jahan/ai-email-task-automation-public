#!/usr/bin/env python3
"""Push skill/gemini-context.md to the Notion skill page (SKILL_PAGE_ID)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
SKILL_MD = ROOT / "skill" / "gemini-context.md"
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"


def load_dotenv():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())


def headers():
    return {
        "Authorization": f"Bearer {os.environ['NOTION_TOKEN']}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def rt(text: str) -> list:
    return [{"type": "text", "text": {"content": text[:2000]}}]


def markdown_to_blocks(text: str) -> list:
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
            continue
        if chunk.startswith("### "):
            blocks.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": rt(chunk[4:])},
            })
            continue
        for line in chunk.split("\n"):
            line = line.strip()
            if not line:
                continue
            if line.startswith("- "):
                blocks.append({
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {"rich_text": rt(line[2:])},
                })
            else:
                blocks.append({
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {"rich_text": rt(line)},
                })
    return blocks


def list_child_ids(page_id: str) -> list[str]:
    ids = []
    url = f"{NOTION_API}/blocks/{page_id}/children?page_size=100"
    while url:
        r = requests.get(url, headers=headers(), timeout=60)
        r.raise_for_status()
        data = r.json()
        for b in data.get("results", []):
            ids.append(b["id"])
        if not data.get("has_more"):
            break
        url = f"{NOTION_API}/blocks/{page_id}/children?page_size=100&start_cursor={data['next_cursor']}"
    return ids


def main():
    load_dotenv()
    if not SKILL_MD.exists():
        sys.exit(f"Missing {SKILL_MD}")

    page_id = os.environ.get("SKILL_PAGE_ID", "").replace("-", "")
    if not page_id or not os.environ.get("NOTION_TOKEN"):
        sys.exit("Set NOTION_TOKEN and SKILL_PAGE_ID in .env")

    body = SKILL_MD.read_text()
    dashed = f"{page_id[:8]}-{page_id[8:12]}-{page_id[12:16]}-{page_id[16:20]}-{page_id[20:]}"
    child_ids = list_child_ids(dashed)
    for bid in child_ids:
        r = requests.delete(f"{NOTION_API}/blocks/{bid}", headers=headers(), timeout=30)
        if not r.ok:
            sys.exit(f"Delete block {bid} failed: {r.text}")

    new_blocks = markdown_to_blocks(body)
    for i in range(0, len(new_blocks), 100):
        batch = new_blocks[i : i + 100]
        r = requests.patch(
            f"{NOTION_API}/blocks/{dashed}/children",
            headers=headers(),
            json={"children": batch},
            timeout=120,
        )
        if not r.ok:
            sys.exit(f"Append blocks failed ({r.status_code}): {r.text}")

    print(f"Synced {SKILL_MD.name} -> {dashed} ({len(new_blocks)} blocks)")


if __name__ == "__main__":
    main()
