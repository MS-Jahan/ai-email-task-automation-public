#!/usr/bin/env python3
"""
One-time Gmail OAuth: opens a browser and writes token.json.

Requires credentials.json in the project folder (or DATA_DIR).

  python scripts/auth_gmail.py

After success, copy token.json to your server or paste into GMAIL_TOKEN_JSON in .env.
"""

import os
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT))
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDS_FILE = DATA_DIR / "credentials.json"
TOKEN_FILE = DATA_DIR / "token.json"


def main():
    if len(sys.argv) > 1:
        sys.exit(
            "This script only creates token.json (no --list or other flags).\n"
            "  Gmail auth:  python scripts/auth_gmail.py\n"
            "  List store:  python email_to_notion.py --list 10"
        )

    if not CREDS_FILE.exists():
        sys.exit(
            f"Missing {CREDS_FILE}\n"
            "Download OAuth Desktop credentials from Google Cloud Console "
            "and save as credentials.json in the project root."
        )

    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            print("Refreshing expired token...")
            creds.refresh(Request())
        else:
            print("Opening browser for Gmail sign-in...")
            print(f"  credentials: {CREDS_FILE}")
            print(f"  will save:   {TOKEN_FILE}\n")
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)

    TOKEN_FILE.write_text(creds.to_json())
    svc = build("gmail", "v1", credentials=creds)
    email = svc.users().getProfile(userId="me").execute()["emailAddress"]
    print(f"Success. token.json written for: {email}")
    print(f"  {TOKEN_FILE}")


if __name__ == "__main__":
    main()
