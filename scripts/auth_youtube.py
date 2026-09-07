"""Connect a YouTube channel for the Automation Studio (one-time setup).

Runs Google's installed-app OAuth flow in your browser, then caches the
resulting token at config/token.json (auto-refreshed thereafter). Re-run this
any time you want to switch channels or re-grant scopes.

Usage (from the project ROOT):

    python scripts/auth_youtube.py

Prerequisites:
  1. Create a project at https://console.cloud.google.com/
  2. Enable BOTH "YouTube Data API v3" and "YouTube Analytics API".
  3. Configure the OAuth consent screen (External is fine for personal use;
     add your Google account as a Test User).
  4. Create an OAuth client ID of type "Desktop app" and DOWNLOAD it.
  5. Save that file as:  config/client_secret.json
"""
from __future__ import annotations

import sys
from pathlib import Path

# ── path bootstrap so "from app..." works when run as a script ─────────────
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.services import youtube  # imported after sys.path bootstrap

    if not youtube.CLIENT_SECRET_FILE.exists():
        print("=" * 70)
        print("  Missing OAuth client secret.")
        print("=" * 70)
        print(f"\nExpected file:\n    {youtube.CLIENT_SECRET_FILE}\n")
        print("How to create it:")
        print("  1. Go to https://console.cloud.google.com/ and create/select a project.")
        print("  2. APIs & Services > Library: enable")
        print("       - YouTube Data API v3")
        print("       - YouTube Analytics API")
        print("  3. APIs & Services > OAuth consent screen: configure it")
        print("     (External; add your Google account under 'Test users').")
        print("  4. APIs & Services > Credentials > Create Credentials >")
        print("     OAuth client ID > Application type: 'Desktop app'.")
        print("  5. Download the JSON and save it as:")
        print(f"       {youtube.CLIENT_SECRET_FILE}")
        print("\nThen re-run:  python scripts/auth_youtube.py")
        return 1

    print("Opening your browser to authorise YouTube access…")
    print("(A local callback server will start; approve the requested scopes.)\n")

    try:
        youtube.run_oauth_flow(port=0)
    except Exception as e:  # noqa: BLE001
        print(f"\nAuthorisation failed: {e}")
        print("Tips: ensure the client is a 'Desktop app' type and that both")
        print("YouTube Data API v3 and YouTube Analytics API are enabled.")
        return 1

    # Confirm by reading back the connected channel.
    status = youtube.auth_status()
    if status.get("authorized") and status.get("channel"):
        ch = status["channel"]
        print("\n" + "=" * 70)
        print("  YouTube connected successfully.")
        print("=" * 70)
        print(f"  Channel: {ch.get('title','(unknown)')}")
        print(f"  ID:      {ch.get('id','')}")
        print(f"  Token:   {youtube.TOKEN_FILE}")
        print("\nYou can now upload videos and pull analytics from the app.")
        return 0

    print("\nToken saved, but channel verification did not return a channel.")
    print(f"Reason: {status.get('reason','(none)')}")
    print("If you have no channel on this account, create one at youtube.com first.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
