#!/usr/bin/env python3
"""One-time helper: turns short-lived Meta tokens into the long-lived values
the publisher needs. Run it on YOUR computer; it prints values for you to paste
into GitHub > Settings > Secrets and variables > Actions. It saves nothing.

  pip install requests
  python tools/meta_setup.py facebook   # Facebook Page + Instagram
  python tools/meta_setup.py threads    # Threads

You will be asked for your app's ID and secret and a short-lived token
(see SETUP.md for where to get each). Input is hidden as you type.
"""
import getpass
import sys

import requests

V = "v24.0"


def facebook():
    app_id = input("Meta App ID: ").strip()
    secret = getpass.getpass("Meta App Secret (hidden): ").strip()
    short = getpass.getpass("Short-lived User token from Graph API Explorer (hidden): ").strip()

    r = requests.get(f"https://graph.facebook.com/{V}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": app_id,
        "client_secret": secret, "fb_exchange_token": short}, timeout=30).json()
    if "access_token" not in r:
        sys.exit(f"Token exchange failed: {r}")
    long_user = r["access_token"]

    pages = requests.get(f"https://graph.facebook.com/{V}/me/accounts", params={
        "fields": "id,name,access_token,instagram_business_account{id,username}",
        "access_token": long_user}, timeout=30).json()
    if "data" not in pages:
        sys.exit(f"Could not list Pages: {pages}")
    for p in pages["data"]:
        print("\n" + "=" * 60)
        print(f"Page: {p['name']}")
        print(f"  FB_PAGE_ID    = {p['id']}")
        print(f"  FB_PAGE_TOKEN = {p['access_token']}")
        ig = p.get("instagram_business_account")
        if ig:
            print(f"  IG_USER_ID    = {ig['id']}   (@{ig.get('username')})")
        else:
            print("  No Instagram Business/Creator account linked to this Page.")
    print("\nThe Page token above does not expire. Paste each value into a GitHub secret of the same name.")


def threads():
    app_id = input("Threads App ID (from the Threads use case settings): ").strip()
    secret = getpass.getpass("Threads App Secret (hidden): ").strip()
    short = getpass.getpass("Short-lived Threads token (hidden): ").strip()
    r = requests.get("https://graph.threads.net/access_token", params={
        "grant_type": "th_exchange_token", "client_secret": secret,
        "access_token": short}, timeout=30).json()
    if "access_token" not in r:
        sys.exit(f"Token exchange failed: {r}")
    me = requests.get("https://graph.threads.net/v1.0/me", params={
        "fields": "id,username", "access_token": r["access_token"]}, timeout=30).json()
    print("\n" + "=" * 60)
    print(f"Threads user: @{me.get('username')}")
    print(f"  THREADS_USER_ID = {me.get('id')}")
    print(f"  THREADS_TOKEN   = {r['access_token']}")
    print(f"(lasts ~{int(r.get('expires_in', 0)) // 86400} days; the monthly workflow renews it)")
    _ = app_id


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else ""
    if which == "facebook":
        facebook()
    elif which == "threads":
        threads()
    else:
        sys.exit(__doc__)
