#!/usr/bin/env python3
"""WPDriven social publisher.

Reads approved posts from queue/*.json, publishes every post whose time has
come to each platform listed in it, and records results in state/published.json
so nothing is ever posted twice.

Tokens come ONLY from environment variables (GitHub Actions secrets). Nothing
secret is ever stored in this repo.

Usage:
  python publisher/publish.py            # publish everything that is due
  python publisher/publish.py --dry-run  # show what would be published
  python publisher/publish.py --check    # validate queue files only
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "queue"
STATE_FILE = ROOT / "state" / "published.json"

GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "v24.0")
FB_GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
THREADS_GRAPH = "https://graph.threads.net/v1.0"
PINTEREST_API = os.environ.get("PINTEREST_API_BASE", "https://api.pinterest.com/v5")
LINKEDIN_API = "https://api.linkedin.com/rest"
LINKEDIN_VERSION = os.environ.get("LINKEDIN_VERSION", "202511")

SUPPORTED = ("facebook", "instagram", "threads", "pinterest", "linkedin")
TIMEOUT = 60


class PublishError(Exception):
    pass


# ---------------------------------------------------------------- helpers

def env(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if not val:
        raise PublishError(f"missing secret {name}")
    return val


def check(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:500]}
    if resp.status_code >= 400 or (isinstance(data, dict) and "error" in data):
        # Never echo tokens: Meta/LinkedIn errors don't include them.
        raise PublishError(f"HTTP {resp.status_code}: {json.dumps(data)[:600]}")
    return data


def image_url(path: str) -> str:
    """Public URL for an image committed to this repo.

    IMAGE_BASE_URL is e.g. https://raw.githubusercontent.com/OWNER/REPO/main
    (repo must be public so Meta/Pinterest can fetch the file).
    """
    if path.startswith("http://") or path.startswith("https://"):
        return path
    base = env("IMAGE_BASE_URL").rstrip("/")
    return f"{base}/{path.lstrip('/')}"


def text_for(post: dict, platform: str) -> str:
    cfg = post["platforms"].get(platform) or {}
    return cfg.get("text") or post.get("text", "")


def images_for(post: dict, platform: str) -> list[str]:
    cfg = post["platforms"].get(platform) or {}
    return cfg.get("images") or post.get("images", [])


# ---------------------------------------------------------------- Facebook

def publish_facebook(post: dict) -> str:
    page_id = env("FB_PAGE_ID")
    token = env("FB_PAGE_TOKEN")
    message = text_for(post, "facebook")
    images = images_for(post, "facebook")
    link = (post["platforms"].get("facebook") or {}).get("link")

    if not images:
        data = {"message": message, "access_token": token}
        if link:
            data["link"] = link
        return check(requests.post(f"{FB_GRAPH}/{page_id}/feed", data=data, timeout=TIMEOUT))["id"]

    if len(images) == 1:
        res = check(requests.post(
            f"{FB_GRAPH}/{page_id}/photos",
            data={"url": image_url(images[0]), "caption": message, "access_token": token},
            timeout=TIMEOUT,
        ))
        return res.get("post_id") or res["id"]

    media_ids = []
    for img in images:
        res = check(requests.post(
            f"{FB_GRAPH}/{page_id}/photos",
            data={"url": image_url(img), "published": "false", "access_token": token},
            timeout=TIMEOUT,
        ))
        media_ids.append({"media_fbid": res["id"]})
    data = {"message": message, "access_token": token}
    for i, m in enumerate(media_ids):
        data[f"attached_media[{i}]"] = json.dumps(m)
    return check(requests.post(f"{FB_GRAPH}/{page_id}/feed", data=data, timeout=TIMEOUT))["id"]


# ---------------------------------------------------------------- Instagram
# Uses the Instagram account linked to the Facebook Page, with the same
# never-expiring Page token. IG must be a Business or Creator account.

def _ig_wait(container_id: str, token: str) -> None:
    for _ in range(30):
        res = check(requests.get(
            f"{FB_GRAPH}/{container_id}",
            params={"fields": "status_code", "access_token": token},
            timeout=TIMEOUT,
        ))
        status = res.get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise PublishError(f"instagram container {container_id} status {status}")
        time.sleep(5)
    raise PublishError(f"instagram container {container_id} not ready in time")


def publish_instagram(post: dict) -> str:
    ig_id = env("IG_USER_ID")
    token = env("FB_PAGE_TOKEN")
    caption = text_for(post, "instagram")
    images = images_for(post, "instagram")
    if not images:
        raise PublishError("instagram needs at least one image")
    for img in images:
        if not img.lower().endswith((".jpg", ".jpeg")):
            raise PublishError(f"instagram only accepts JPEG: {img}")

    if len(images) == 1:
        cid = check(requests.post(
            f"{FB_GRAPH}/{ig_id}/media",
            data={"image_url": image_url(images[0]), "caption": caption, "access_token": token},
            timeout=TIMEOUT,
        ))["id"]
    else:
        children = []
        for img in images[:10]:
            child = check(requests.post(
                f"{FB_GRAPH}/{ig_id}/media",
                data={"image_url": image_url(img), "is_carousel_item": "true", "access_token": token},
                timeout=TIMEOUT,
            ))["id"]
            _ig_wait(child, token)
            children.append(child)
        cid = check(requests.post(
            f"{FB_GRAPH}/{ig_id}/media",
            data={"media_type": "CAROUSEL", "children": ",".join(children),
                  "caption": caption, "access_token": token},
            timeout=TIMEOUT,
        ))["id"]
    _ig_wait(cid, token)
    return check(requests.post(
        f"{FB_GRAPH}/{ig_id}/media_publish",
        data={"creation_id": cid, "access_token": token},
        timeout=TIMEOUT,
    ))["id"]


# ---------------------------------------------------------------- Threads

def _threads_wait(container_id: str, token: str) -> None:
    for _ in range(30):
        res = check(requests.get(
            f"{THREADS_GRAPH}/{container_id}",
            params={"fields": "status,error_message", "access_token": token},
            timeout=TIMEOUT,
        ))
        status = res.get("status")
        if status in ("FINISHED", "PUBLISHED"):
            return
        if status in ("ERROR", "EXPIRED"):
            raise PublishError(f"threads container error: {res.get('error_message')}")
        time.sleep(5)
    raise PublishError("threads container not ready in time")


def publish_threads(post: dict) -> str:
    uid = env("THREADS_USER_ID")
    token = env("THREADS_TOKEN")
    text = text_for(post, "threads")
    if len(text) > 500:
        raise PublishError(f"threads text is {len(text)} chars (max 500)")
    images = images_for(post, "threads")

    if not images:
        cid = check(requests.post(
            f"{THREADS_GRAPH}/{uid}/threads",
            data={"media_type": "TEXT", "text": text, "access_token": token},
            timeout=TIMEOUT,
        ))["id"]
    elif len(images) == 1:
        cid = check(requests.post(
            f"{THREADS_GRAPH}/{uid}/threads",
            data={"media_type": "IMAGE", "image_url": image_url(images[0]),
                  "text": text, "access_token": token},
            timeout=TIMEOUT,
        ))["id"]
    else:
        children = []
        for img in images[:20]:
            children.append(check(requests.post(
                f"{THREADS_GRAPH}/{uid}/threads",
                data={"media_type": "IMAGE", "image_url": image_url(img),
                      "is_carousel_item": "true", "access_token": token},
                timeout=TIMEOUT,
            ))["id"])
        cid = check(requests.post(
            f"{THREADS_GRAPH}/{uid}/threads",
            data={"media_type": "CAROUSEL", "children": ",".join(children),
                  "text": text, "access_token": token},
            timeout=TIMEOUT,
        ))["id"]
    _threads_wait(cid, token)
    return check(requests.post(
        f"{THREADS_GRAPH}/{uid}/threads_publish",
        data={"creation_id": cid, "access_token": token},
        timeout=TIMEOUT,
    ))["id"]


# ---------------------------------------------------------------- Pinterest
# Works once the Pinterest app has Standard access. With Trial access set
# PINTEREST_API_BASE=https://api-sandbox.pinterest.com/v5 (pins are private).

def publish_pinterest(post: dict) -> str:
    token = env("PINTEREST_TOKEN")
    cfg = post["platforms"].get("pinterest") or {}
    board = cfg.get("board_id") or env("PINTEREST_BOARD_ID")
    images = images_for(post, "pinterest")
    if not images:
        raise PublishError("pinterest needs an image")
    body = {
        "board_id": board,
        "title": cfg.get("title", "")[:100],
        "description": text_for(post, "pinterest")[:800],
        "link": cfg.get("link", "https://wpdriven.com/"),
        "media_source": {"source_type": "image_url", "url": image_url(images[0])},
    }
    return check(requests.post(
        f"{PINTEREST_API}/pins", json=body,
        headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT,
    ))["id"]


# ---------------------------------------------------------------- LinkedIn
# Needs LinkedIn Community Management API access (w_organization_social).

def publish_linkedin(post: dict) -> str:
    token = env("LINKEDIN_TOKEN")
    org = env("LINKEDIN_ORG_URN")  # urn:li:organization:123456
    headers = {
        "Authorization": f"Bearer {token}",
        "LinkedIn-Version": LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }
    body = {
        "author": org,
        "commentary": text_for(post, "linkedin"),
        "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                         "thirdPartyDistributionChannels": []},
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    images = images_for(post, "linkedin")
    if images:
        init = check(requests.post(
            f"{LINKEDIN_API}/images?action=initializeUpload",
            json={"initializeUploadRequest": {"owner": org}},
            headers=headers, timeout=TIMEOUT,
        ))["value"]
        img_bytes = requests.get(image_url(images[0]), timeout=TIMEOUT).content
        up = requests.put(init["uploadUrl"], data=img_bytes,
                          headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        if up.status_code >= 400:
            raise PublishError(f"linkedin image upload HTTP {up.status_code}")
        body["content"] = {"media": {"id": init["image"]}}
    resp = requests.post(f"{LINKEDIN_API}/posts", json=body, headers=headers, timeout=TIMEOUT)
    if resp.status_code >= 400:
        check(resp)
    return resp.headers.get("x-restli-id", "ok")


PUBLISHERS = {
    "facebook": publish_facebook,
    "instagram": publish_instagram,
    "threads": publish_threads,
    "pinterest": publish_pinterest,
    "linkedin": publish_linkedin,
}


# ---------------------------------------------------------------- queue

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def load_queue() -> list[tuple[Path, dict]]:
    posts = []
    for f in sorted(QUEUE.glob("*.json")):
        posts.append((f, json.loads(f.read_text())))
    return posts


def validate(path: Path, post: dict) -> list[str]:
    errs = []
    for key in ("id", "publish_at", "platforms"):
        if key not in post:
            errs.append(f"{path.name}: missing '{key}'")
    if errs:
        return errs
    try:
        when = dt.datetime.fromisoformat(post["publish_at"])
        if when.tzinfo is None:
            errs.append(f"{path.name}: publish_at needs a timezone offset, e.g. -08:00")
    except ValueError:
        errs.append(f"{path.name}: bad publish_at {post['publish_at']!r}")
    for p in post["platforms"]:
        if p not in SUPPORTED:
            errs.append(f"{path.name}: unknown platform {p!r} (supported: {', '.join(SUPPORTED)})")
            continue
        if not text_for(post, p):
            errs.append(f"{path.name}: no text for {p}")
        for img in images_for(post, p):
            if not img.startswith("http") and not (ROOT / img).exists():
                errs.append(f"{path.name}: image not found {img}")
        if p == "instagram":
            if not images_for(post, p):
                errs.append(f"{path.name}: instagram needs an image")
            for img in images_for(post, p):
                if not img.lower().endswith((".jpg", ".jpeg")):
                    errs.append(f"{path.name}: instagram image must be JPEG: {img}")
            if len(images_for(post, p)) > 10:
                errs.append(f"{path.name}: instagram carousel max 10 images")
        if p == "threads" and len(text_for(post, p)) > 500:
            errs.append(f"{path.name}: threads text over 500 chars")
        if p == "pinterest" and not images_for(post, p):
            errs.append(f"{path.name}: pinterest needs an image")
    return errs


def enabled_platforms() -> set[str]:
    raw = os.environ.get("ENABLED_PLATFORMS", "facebook,instagram,threads")
    return {p.strip() for p in raw.split(",") if p.strip()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--now", help="override current time (ISO), for testing")
    args = ap.parse_args()

    queue = load_queue()
    errors = [e for path, post in queue for e in validate(path, post)]
    if errors:
        print("Queue problems:\n  " + "\n  ".join(errors))
        return 1
    if args.check:
        print(f"Queue OK: {len(queue)} post(s).")
        return 0

    now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    state = load_state()
    enabled = enabled_platforms()
    failures = 0

    for path, post in queue:
        when = dt.datetime.fromisoformat(post["publish_at"])
        if when > now:
            continue
        if now - when > dt.timedelta(days=3):
            # Don't blast out stale posts if the workflow was off for a while.
            continue
        done = state.setdefault(post["id"], {})
        for platform in post["platforms"]:
            if platform in done and done[platform].get("status") == "ok":
                continue
            if platform not in enabled:
                continue
            attempts = done.get(platform, {}).get("attempts", 0)
            if attempts >= 3:
                continue
            if args.dry_run:
                print(f"[dry-run] {post['id']} -> {platform}: {text_for(post, platform)[:60]!r}")
                continue
            try:
                result_id = PUBLISHERS[platform](post)
                done[platform] = {"status": "ok", "id": result_id,
                                  "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                print(f"OK   {post['id']} -> {platform} ({result_id})")
            except (PublishError, requests.RequestException) as exc:
                failures += 1
                done[platform] = {"status": "error", "error": str(exc)[:600],
                                  "attempts": attempts + 1,
                                  "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                print(f"FAIL {post['id']} -> {platform}: {exc}")
        if not done:
            state.pop(post["id"], None)

    if not args.dry_run:
        save_state(state)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
