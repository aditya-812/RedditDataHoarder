# Reddit Data Hoarder

Archive **saved posts**, **upvoted posts**, and **saved comments** from your [Reddit data export](https://www.reddit.com/settings/data-request) into a clear folder layout on disk. Fetches live metadata and media via Reddit’s public JSON API and common download tools (`yt-dlp`, `gallery-dl`).

## Features

- **Inputs**: `saved_posts.csv`, `post_votes.csv` (upvotes only), `saved_comments.csv` from the official GDPR-style export ZIP (extract the CSVs; the script does not read the ZIP).
- **Organization**: `saved/` and `upvoted/` → per-subreddit folders with **`comments/`**, **`galleries/`**, **`texts/`**, and loose media (images/videos) in the subreddit root.
- **Naming**: Files use `{author} - {title}` (sanitized) where Reddit provides metadata; third-party downloads are renamed to match after `gallery-dl` runs.
- **Comments**: Thread comments saved as Markdown (including nested replies). Optional comments-only save when media is gone.
- **Resume**: Skips existing files; **`status.csv`** tracks per-post outcomes; transient failures (e.g. network) can be retried on the next run.
- **Edge cases**: Banned/private/forbidden/404 subreddits get small stub notes instead of endless retries.

## Requirements

- **Python 3.10+** (3.11+ recommended)
- **FFmpeg** — optional but recommended for Reddit video merges when using `yt-dlp`
- External CLIs installed via pip: **`yt-dlp`**, **`gallery-dl`**

## Installation

```bash
git clone https://github.com/aditya-812/RedditDataHoarder.git
cd RedditDataHoarder
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

SSH clone: `git clone git@github.com:aditya-812/RedditDataHoarder.git`

Place your three CSV files in the project directory (same folder as `main.py`), or pass custom paths (see below).

## Usage

```bash
# Everything: saved posts, upvoted posts, saved comments → ./downloads
python main.py

# Custom output directory
python main.py --output D:\Archive\Reddit

# Only one category
python main.py --source saved
python main.py --source upvoted
python main.py --source comments

# Slower Reddit requests if you see HTTP 429
python main.py --delay 1.5

# Custom CSV locations
python main.py --saved-csv path/to/saved_posts.csv --votes-csv path/to/post_votes.csv --comments-csv path/to/saved_comments.csv
```

### Makefile (optional)

If you have `make` (e.g. Git for Windows, WSL, macOS, Linux):

```bash
make install
make run
make saved
make upvoted
make comments
```

## Output layout

```
downloads/
  status.csv              # Per-post status for resume & auditing
  failed_posts.log        # Warnings (plain text)
  saved/
    <subreddit>/
      <author> - <title>.jpg    # single image / video at subreddit root
      comments/
        <author> - <title>_comments.md
      galleries/
        <author> - <title>/
          001.jpg …
      texts/
        <author> - <title>.md
      banned/ private/ forbidden/ not_found/   # stubs when Reddit blocks or removes content
  upvoted/
    <subreddit>/
      … (same idea)
```

Saved comments from `saved_comments.csv` are written under `saved/<subreddit>/comments/`.

## How it works

1. Reads rows from your CSVs and parses subreddit from each `permalink`.
2. For each item, requests `{permalink}.json` (no Reddit OAuth required; use a sensible delay to avoid rate limits).
3. Routes by post type: Reddit image/video/gallery, self-text, or external URL (`yt-dlp` / `gallery-dl` / direct HTTP).

## Status codes (`status.csv`)

Examples: `success`, `already_downloaded`, `reddit_network_or_rate_limit`, `external_failed`, `no_url`, `banned_subreddit`, `subreddit_private`, `reddit_forbidden`, `reddit_404`. Permanent failures are skipped on later runs; network-style statuses are retried.

## Limitations

- Reddit may return **403/404** for quarantined, private, or removed content; some **Imgur/Redgifs** links die with **404/410** over time.
- Public JSON returns a **limited comment depth**; very deep threads may be truncated.
- Respect **[Reddit’s Terms](https://www.reddit.com/policies/user-agreement)** and **[API / scraping etiquette](https://github.com/reddit-archive/reddit/wiki/API)**. This tool is for **personal archives** of **your own** export data.

## Project layout

| File | Role |
|------|------|
| `main.py` | CLI, batches, progress, `status.csv`, summary |
| `csv_parser.py` | Load & filter CSV rows |
| `downloader.py` | Reddit API, media routing, comments Markdown |
| `utils.py` | Safe filenames, paths, skip-if-exists |
| `requirements.txt` | Python dependencies |

## Contributing & examples

- [CONTRIBUTING.md](CONTRIBUTING.md) — how to open PRs and what not to commit.
- [examples/README.md](examples/README.md) — minimal CSV column examples (no real data).

## License

MIT — see [LICENSE](LICENSE).

## Disclaimer

This software is provided **as is**, for lawful personal use. You are responsible for complying with Reddit’s terms, site rules, and applicable law. The authors are not affiliated with Reddit Inc.
