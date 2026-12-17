# WPDriven social publisher

Free, self-hosted auto-posting for WPDriven. No paid tools.

**How it works**
1. Every Friday, Claude writes next week's posts (from the content calendar) and opens a pull request here: one JSON file per post in `queue/`, images in `images/`.
2. Sarah reviews the pull request. Edit anything, then **Merge** = approved. Close = rejected.
3. GitHub Actions checks the queue every hour and publishes each post when its `publish_at` time arrives. Results are logged in `state/published.json`.

Tokens live only in **GitHub > Settings > Secrets and variables > Actions**. Never commit a token.

This repo must be **public** so Instagram, Threads and Pinterest can fetch the images (they only accept a public image URL). Nothing secret is in the files, only posts that are about to go public anyway.

## Platforms

| Platform | Status | Turn on |
|---|---|---|
| Facebook Page | ready | secrets `FB_PAGE_ID`, `FB_PAGE_TOKEN` |
| Instagram | ready | secret `IG_USER_ID` (uses the Page token) |
| Threads | ready | secrets `THREADS_USER_ID`, `THREADS_TOKEN`, `GH_PAT` |
| Pinterest | after Pinterest approves Standard access | `PINTEREST_TOKEN`, `PINTEREST_BOARD_ID` |
| LinkedIn page | after LinkedIn approves Community Management API | `LINKEDIN_TOKEN`, `LINKEDIN_ORG_URN` |

Which platforms actually post is set by the repo variable `ENABLED_PLATFORMS` (default `facebook,instagram,threads`). Add `pinterest` or `linkedin` once approved.

## Post format (`queue/*.json`)

```json
{
  "id": "2026-12-22-website-mistakes",
  "publish_at": "2026-12-22T07:45:00-08:00",
  "images": ["images/2026-12-22-website-mistakes/1.jpg"],
  "text": "Default caption for every platform",
  "platforms": {
    "facebook": {},
    "instagram": {"text": "IG caption with hashtags"},
    "threads": {"text": "Max 500 characters"},
    "pinterest": {"title": "Pin title", "link": "https://wpdriven.com/..."},
    "linkedin": {"text": "LinkedIn version"}
  }
}
```

Rules: time must include the Pacific offset (`-08:00` in winter, `-07:00` in summer). Instagram images must be JPEG (max 10 per carousel). Threads text max 500 characters. Posts more than 3 days overdue are skipped instead of posted late. A failed platform is retried on the next two hourly runs, then left for a human.

See `examples/` for a full sample post (it is not in `queue/`, so it never publishes).

## Commands

```
python publisher/publish.py --check     # validate the queue
python publisher/publish.py --dry-run   # show what is due
```
