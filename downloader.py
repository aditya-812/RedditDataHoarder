"""
Per-entry download logic.  Dispatches to the right handler based on post type
and URL pattern, then saves files into the organised folder tree.
"""

import logging
import os
import re
import shutil
import subprocess
import time
from typing import Dict, Optional, Set, Tuple

import requests

from utils import already_downloaded, get_output_dir, get_subreddit_dir, sanitize_filename

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Reddit API helpers
# ---------------------------------------------------------------------------

_HEADERS = {
    "User-Agent": "RedditDataHoarder/1.0 (personal archiver; contact via Reddit DM)"
}
_SESSION = requests.Session()
_SESSION.headers.update(_HEADERS)

_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'}
_VIDEO_EXTS = {'.mp4', '.webm', '.mov', '.mkv', '.avi'}


def _reddit_get(url: str, retries: int = 3) -> Optional[requests.Response]:
    """GET *url* with automatic retry on 429 / transient errors."""
    for attempt in range(retries):
        try:
            resp = _SESSION.get(url, timeout=20)
            if resp.status_code == 429:
                wait = int(resp.headers.get('Retry-After', 10)) + 2
                logger.debug("Rate-limited; sleeping %ds", wait)
                time.sleep(wait)
                continue
            return resp
        except requests.RequestException as exc:
            if attempt == retries - 1:
                logger.warning("Request failed for %s: %s", url, exc)
                return None
            time.sleep(2 ** attempt)
    return None


def fetch_post_data(permalink: str) -> Optional[dict]:
    """Return the post's data dict from Reddit's public JSON API."""
    url = permalink.rstrip('/') + '.json'
    resp = _reddit_get(url)
    if resp is None or not resp.ok:
        return None
    try:
        return resp.json()[0]['data']['children'][0]['data']
    except (ValueError, KeyError, IndexError) as exc:
        logger.warning("Could not parse post JSON for %s: %s", permalink, exc)
        return None


def fetch_post_and_comments(permalink: str) -> Optional[dict]:
    """Return {'post': ..., 'comments': [...]} from a post permalink.

    comments is a flat list of dicts with:
      - author, body, score
      - depth   (0 = top-level, 1 = reply, 2 = reply to reply, ...)
      - thread  (1-based index of the top-level comment this belongs to)

    Error payloads (HTTP not OK) include:
        {"reason": "banned",  "message": "Not Found",  "error": 404}
        {"reason": "private", "message": "Forbidden", "error": 403}
        {"message": "Forbidden", "error": 403}   # no `reason` (quarantine, etc.)
    We return {"banned": True}, {"private": True}, {"forbidden": True}, or
    {"reddit_404": True} so callers can write stubs and skip media.
    """
    url = permalink.rstrip('/') + '.json'
    resp = _reddit_get(url)
    if resp is None:
        # Network error or rate limit we couldn't recover from
        return None
    try:
        # For banned/private subs Reddit returns a dict payload even though
        # the HTTP status is 403/404.
        if not resp.ok:
            try:
                j = resp.json()
            except ValueError:
                return None
            if isinstance(j, dict) and j.get("reason") == "banned":
                return {"banned": True}
            if isinstance(j, dict) and j.get("reason") == "private":
                return {"private": True}
            if resp.status_code == 404:
                # Post or subreddit no longer available, but not explicitly banned
                return {"reddit_404": True}
            # Generic 403, e.g. {"message": "Forbidden", "error": 403} with no `reason`
            if resp.status_code == 403 and isinstance(j, dict):
                return {"forbidden": True}
            return None

        data = resp.json()
        post = data[0]['data']['children'][0]['data']
        raw_comments = data[1]['data']['children']
        comments: list[dict] = []

        def walk(children: list[dict], depth: int, thread_id: int) -> None:
            for child in children:
                if child.get("kind") != "t1":
                    continue
                cdata = child.get("data") or {}
                comments.append(
                    {
                        "author": cdata.get("author"),
                        "body": cdata.get("body"),
                        "score": cdata.get("score"),
                        "depth": depth,
                        "thread": thread_id,
                    }
                )
                replies = cdata.get("replies")
                if isinstance(replies, dict):
                    walk(replies.get("data", {}).get("children", []) or [], depth + 1, thread_id)

        for idx, child in enumerate(raw_comments, start=1):
            if child.get("kind") != "t1":
                continue
            # walk this top-level comment and its entire subtree
            walk([child], depth=0, thread_id=idx)

        return {"post": post, "comments": comments}
    except (ValueError, KeyError, IndexError) as exc:
        logger.warning(
            "Could not parse post+comments JSON for %s: %s", permalink, exc
        )
        return None


def fetch_comment_data(permalink: str) -> Optional[dict]:
    """Return {'post': ..., 'comment': ...} from a comment permalink.

    On error responses, may return the same sentinel dicts as fetch_post_and_comments
    ({'banned': True}, {'private': True}, {'forbidden': True}, {'reddit_404': True}).
    """
    url = permalink.rstrip('/') + '.json'
    resp = _reddit_get(url)
    if resp is None:
        return None
    if not resp.ok:
        try:
            j = resp.json()
        except ValueError:
            return None
        if isinstance(j, dict):
            if j.get("reason") == "banned":
                return {"banned": True}
            if j.get("reason") == "private":
                return {"private": True}
            if resp.status_code == 404:
                return {"reddit_404": True}
            if resp.status_code == 403:
                return {"forbidden": True}
        return None
    try:
        data = resp.json()
        post = data[0]['data']['children'][0]['data']
        comment = data[1]['data']['children'][0]['data']
        return {'post': post, 'comment': comment}
    except (ValueError, KeyError, IndexError) as exc:
        logger.warning("Could not parse comment JSON for %s: %s", permalink, exc)
        return None


# ---------------------------------------------------------------------------
# Low-level download helpers
# ---------------------------------------------------------------------------

def _ext_from_url(url: str) -> str:
    """Best-effort file extension from a URL (without the dot)."""
    path = url.split('?')[0]
    ext = os.path.splitext(path)[1].lower().lstrip('.')
    return ext if re.match(r'^[a-zA-Z0-9]{1,5}$', ext) else 'jpg'


def _collect_file_paths(root: str) -> Set[str]:
    """All files under *root* as normpath relpaths (for before/after diff)."""
    out: Set[str] = set()
    if not os.path.isdir(root):
        return out
    for dirpath, _, fnames in os.walk(root):
        for fname in fnames:
            fp = os.path.join(dirpath, fname)
            out.add(os.path.normpath(os.path.relpath(fp, root)))
    return out


def _apply_stem_to_new_files(dest_dir: str, stem: str, before: Set[str]) -> None:
    """
    Rename files gallery-dl (or similar) added under *dest_dir* to *stem* + extension.
    New files = present now but not in *before*. Subfolder outputs are moved up to *dest_dir*.
    """
    if not os.path.isdir(dest_dir):
        return
    after = _collect_file_paths(dest_dir)
    new_rels = sorted(after - before)
    if not new_rels:
        return
    old_paths = [os.path.normpath(os.path.join(dest_dir, r)) for r in new_rels]
    old_paths = [p for p in old_paths if os.path.isfile(p)]
    if not old_paths:
        return
    old_paths.sort()
    total = len(old_paths)

    for i, old_path in enumerate(old_paths, start=1):
        ext = os.path.splitext(old_path)[1]
        if total == 1:
            base = stem
        else:
            base = f"{stem}_{i:03d}"
        new_name = f"{base}{ext}"
        new_path = os.path.join(dest_dir, new_name)
        if os.path.normpath(old_path) == os.path.normpath(new_path):
            continue
        if os.path.exists(new_path):
            n = 1
            while True:
                alt = os.path.join(
                    dest_dir,
                    f"{stem}_{n}{ext}" if total == 1 else f"{stem}_{i:03d}_{n}{ext}",
                )
                if not os.path.exists(alt):
                    new_path = alt
                    break
                n += 1
        try:
            shutil.move(old_path, new_path)
        except OSError as exc:
            logger.warning("Could not rename %s → %s: %s", old_path, new_path, exc)

    # Remove empty directories left under dest_dir (except empty dest_dir itself)
    for dirpath, dirnames, fnames in os.walk(dest_dir, topdown=False):
        if os.path.normpath(dirpath) == os.path.normpath(dest_dir):
            continue
        if not dirnames and not fnames:
            try:
                os.rmdir(dirpath)
            except OSError:
                pass


def _first_stderr_line(stderr: Optional[str]) -> str:
    if not stderr or not stderr.strip():
        return ""
    return stderr.strip().splitlines()[0].strip()


def _download_direct(url: str, dest_dir: str, stem: str) -> Tuple[bool, str]:
    """Stream a direct file URL to disk. Returns (ok, reason_if_failed)."""
    try:
        resp = _SESSION.get(url, timeout=60, stream=True)
        resp.raise_for_status()
        ext = _ext_from_url(url)
        filepath = os.path.join(dest_dir, f"{stem}.{ext}")
        with open(filepath, 'wb') as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                fh.write(chunk)
        return True, ""
    except Exception as exc:
        msg = str(exc).strip()[:300] or "direct download failed"
        logger.warning("Direct download failed (%s): %s", url, exc)
        return False, f"direct: {msg}"


def _download_video_ytdlp(url: str, dest_dir: str, stem: str) -> Tuple[bool, str]:
    """Download a video URL with yt-dlp."""
    output_template = os.path.join(dest_dir, f"{stem}.%(ext)s")
    try:
        result = subprocess.run(
            ['yt-dlp', '--no-playlist', '--quiet', '-o', output_template, url],
            capture_output=True, text=True, timeout=300,
        )
        if result.returncode != 0:
            first_line = _first_stderr_line(result.stderr) or "non-zero exit"
            logger.warning("yt-dlp error for %s: %s", url, first_line)
            return False, f"yt-dlp: {first_line[:400]}"
        return True, ""
    except FileNotFoundError:
        logger.error("yt-dlp not found. Install it with: pip install yt-dlp")
        return False, "yt-dlp: command not found"
    except Exception as exc:
        msg = str(exc).strip()[:300]
        logger.warning("yt-dlp failed for %s: %s", url, exc)
        return False, f"yt-dlp: {msg}"


def _download_gallery_dl(
    url: str, dest_dir: str, stem: Optional[str] = None
) -> Tuple[bool, str]:
    """Download an external URL with gallery-dl into *dest_dir*.

    If *stem* is set, new files are renamed to ``{stem}.ext`` (or ``{stem}_001``…).
    """
    before = _collect_file_paths(dest_dir)
    try:
        result = subprocess.run(
            ['gallery-dl', '--quiet', '-D', dest_dir, url],
            capture_output=True, text=True, timeout=300,
        )
        # Consider it a success if files appeared, even on non-zero exit
        has_files = bool(os.listdir(dest_dir))
        if result.returncode != 0 and not has_files:
            first_line = _first_stderr_line(result.stderr) or "non-zero exit"
            logger.warning("gallery-dl error for %s: %s", url, first_line)
            return False, f"gallery-dl: {first_line[:400]}"
        if stem and has_files:
            _apply_stem_to_new_files(dest_dir, stem, before)
        return True, ""
    except FileNotFoundError:
        logger.error("gallery-dl not found. Install it with: pip install gallery-dl")
        return False, "gallery-dl: command not found"
    except Exception as exc:
        msg = str(exc).strip()[:300]
        logger.warning("gallery-dl failed for %s: %s", url, exc)
        return False, f"gallery-dl: {msg}"


def _download_reddit_gallery(post: dict, dest_dir: str, stem: str) -> Tuple[bool, str]:
    """Download all images from a Reddit native gallery post."""
    last_err = ""
    try:
        gallery_dir = os.path.join(dest_dir, stem)
        os.makedirs(gallery_dir, exist_ok=True)

        items = post.get('gallery_data', {}).get('items', [])
        metadata = post.get('media_metadata', {}) or {}

        if not items:
            logger.warning("Gallery post has no items: %s", post.get('permalink'))
            return False, "reddit gallery: no items in JSON"

        for idx, item in enumerate(items, start=1):
            mid = item.get('media_id')
            if not mid or mid not in metadata:
                continue
            meta = metadata[mid]
            s = meta.get('s', {})
            img_url = (s.get('u') or s.get('gif', '')).replace('&amp;', '&')
            if not img_url:
                continue
            ext = _ext_from_url(img_url)
            fname = os.path.join(gallery_dir, f"{idx:03d}.{ext}")
            try:
                resp = _SESSION.get(img_url, timeout=60, stream=True)
                resp.raise_for_status()
                with open(fname, 'wb') as fh:
                    for chunk in resp.iter_content(65536):
                        fh.write(chunk)
            except Exception as exc:
                last_err = str(exc).strip()[:300]
                logger.warning("Gallery image %d failed (%s): %s", idx, img_url, exc)

        if not any(os.path.isfile(os.path.join(gallery_dir, f)) for f in os.listdir(gallery_dir)):
            return False, last_err or "reddit gallery: no files saved"
        return True, ""
    except Exception as exc:
        msg = str(exc).strip()[:300]
        logger.warning("Reddit gallery download failed: %s", exc)
        return False, f"reddit gallery: {msg}"


def _save_text_post(post: dict, dest_dir: str, stem: str) -> bool:
    """Write a self-text post as a Markdown file."""
    try:
        filepath = os.path.join(dest_dir, f"{stem}.md")
        lines = [
            f"# {post.get('title', 'Untitled')}",
            "",
            f"**Posted by:** u/{post.get('author', '[deleted]')}  ",
            f"**Subreddit:** r/{post.get('subreddit', '')}  ",
            f"**URL:** https://reddit.com{post.get('permalink', '')}  ",
            "",
            "---",
            "",
            post.get('selftext') or '',
        ]
        with open(filepath, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(lines))
        return True
    except Exception as exc:
        logger.warning("Text post save failed: %s", exc)
        return False


def _save_post_comments(
    post: dict, comments: list[dict], dest_dir: str, stem: str
) -> bool:
    """Write a Markdown file with the post's comments as a threaded tree."""
    if not comments:
        return True  # nothing to save, but not an error
    try:
        filepath = os.path.join(dest_dir, f"{stem}_comments.md")
        header = [
            f"# Comments for: {post.get('title', 'Untitled')}",
            "",
            f"**Subreddit:** r/{post.get('subreddit', '')}  ",
            f"**URL:** https://reddit.com{post.get('permalink', '')}  ",
            "",
            "---",
            "",
        ]

        blocks: list[str] = []

        # Group by thread (top-level comment index)
        threads: dict[int, list[dict]] = {}
        for c in comments:
            thread_id = int(c.get("thread", 0) or 0)
            if thread_id <= 0:
                thread_id = 1
            threads.setdefault(thread_id, []).append(c)

        for thread_id in sorted(threads.keys()):
            thread_comments = threads[thread_id]
            if not thread_comments:
                continue

            # First element should be the top-level comment (depth == 0)
            top = thread_comments[0]
            author = top.get("author") or "[deleted]"
            score = top.get("score")
            body = top.get("body") or ""

            blocks.extend(
                [
                    f"## Comment {thread_id} by u/{author} (score: {score})",
                    "",
                    body,
                    "",
                ]
            )

            # Render replies as an indented tree using > nesting
            for c in thread_comments[1:]:
                depth = int(c.get("depth", 0) or 0)
                indent = ">" * max(depth, 1)
                rauthor = c.get("author") or "[deleted]"
                rscore = c.get("score")
                rbody = c.get("body") or ""
                blocks.extend(
                    [
                        f"{indent} Reply by u/{rauthor} (score: {rscore})",
                        "",
                        *(f"{indent} {line}" for line in rbody.splitlines() or [""]),
                        "",
                    ]
                )

            blocks.extend(["---", ""])

        with open(filepath, "w", encoding="utf-8") as fh:
            fh.write("\n".join(header + blocks))
        return True
    except Exception as exc:
        logger.warning("Post comments save failed: %s", exc)
        return False


def _save_banned_stub(permalink: str, dest_dir: str, stem: str) -> bool:
    """Write a tiny marker file for posts in banned/private/404 subreddits."""
    try:
        filepath = os.path.join(dest_dir, f"{stem}_banned.md")
        lines = [
            "# Post unavailable (banned subreddit)",
            "",
            f"**URL:** {permalink}",
            "",
            "Reddit reports this subreddit as **banned**, so the post, media and",
            "comments are no longer accessible via the public API.",
        ]
        with open(filepath, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        return True
    except Exception as exc:
        logger.warning("Banned stub save failed: %s", exc)
        return False


def _save_forbidden_stub(permalink: str, dest_dir: str, stem: str) -> bool:
    """Stub when Reddit returns HTTP 403 without a `reason` field (generic Forbidden)."""
    try:
        filepath = os.path.join(dest_dir, f"{stem}_forbidden.md")
        lines = [
            "# Post unavailable (403 Forbidden)",
            "",
            f"**URL:** {permalink}",
            "",
            "Reddit returned **HTTP 403 Forbidden** with no `reason` in the JSON "
            "(often quarantined subs, age-gated content, or blocks on unauthenticated API access). "
            "Media and comments could not be fetched.",
        ]
        with open(filepath, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        return True
    except Exception as exc:
        logger.warning("Forbidden stub save failed: %s", exc)
        return False


def _save_comment(data: dict, dest_dir: str, stem: str) -> bool:
    """Write a saved comment as a Markdown file."""
    try:
        post = data['post']
        comment = data['comment']
        filepath = os.path.join(dest_dir, f"{stem}.md")
        lines = [
            f"# Comment on: {post.get('title', 'Untitled')}",
            "",
            f"**Comment by:** u/{comment.get('author', '[deleted]')}  ",
            f"**Post by:** u/{post.get('author', '[deleted]')}  ",
            f"**Subreddit:** r/{post.get('subreddit', '')}  ",
            f"**Link:** https://reddit.com{comment.get('permalink', '')}  ",
            "",
            "---",
            "",
            comment.get('body') or '',
        ]
        with open(filepath, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(lines))
        return True
    except Exception as exc:
        logger.warning("Comment save failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Routing logic
# ---------------------------------------------------------------------------

def _mc_line(media: bool, comments: bool) -> str:
    """Console-friendly one-liner: Media ✅/❌ · Comments ✅/❌"""
    ok_emoji, bad_emoji = "✅", "❌"
    return f"Media {ok_emoji if media else bad_emoji} · Comments {ok_emoji if comments else bad_emoji}"


def _media_fail_note(media_saved: bool, reason: str) -> Optional[str]:
    """Extra log line when media was not saved (e.g. gallery-dl / yt-dlp stderr)."""
    if media_saved:
        return None
    r = (reason or "").strip()
    return r if r else "Media: could not be saved (no error details)"


def _comments_file_saved(comments_dir: str, stem: str) -> bool:
    path = os.path.join(comments_dir, f"{stem}_comments.md")
    return os.path.isfile(path) and os.path.getsize(path) > 0


def _classify_url(url: str) -> Tuple[str, str]:
    """
    Return (media_type, strategy) where:
      media_type  — 'images' | 'videos' | 'galleries' | 'text'
      strategy    — 'direct' | 'ytdlp' | 'gallery_dl'
    """
    lower = url.lower().split('?')[0]
    ext = os.path.splitext(lower)[1]

    if ext in _IMAGE_EXTS:
        return 'images', 'direct'
    if ext in _VIDEO_EXTS:
        return 'videos', 'ytdlp'

    # Known video platforms — yt-dlp handles these well (incl. Redgifs / GIF hosts)
    if re.search(
        r'(youtube\.com|youtu\.be|twitch\.tv|streamable\.com|'
        r'dailymotion\.com|vimeo\.com|'
        r'redgifs\.com|v3\.redgifs\.com|gfycat\.com)',
        lower,
    ):
        return 'videos', 'ytdlp'

    # Imgur single .gifv pages behave like video; yt-dlp handles them
    if 'imgur.com' in lower and lower.rstrip('/').endswith('.gifv'):
        return 'videos', 'ytdlp'

    # Everything else (imgur albums, multi-image pages, …)
    return 'galleries', 'gallery_dl'


def download_entry(
    entry: Dict, output_base: str, api_delay: float = 1.0
) -> Tuple[bool, str, str, Optional[str]]:
    """
    Fetch metadata for *entry* and download its content.

    Returns (ok, status, details, media_fail_note) where:
      - media_fail_note : optional second line for logs when media was not saved
                          (e.g. gallery-dl / yt-dlp message); None if not applicable
    """
    time.sleep(api_delay)

    # ------------------------------------------------------------------ comment
    if entry['type'] == 'comment':
        data = fetch_comment_data(entry['permalink'])
        if not data:
            return False, "reddit_network_or_rate_limit", _mc_line(False, False) + " · no JSON", None
        stem_id = sanitize_filename(entry["id"])
        if data.get("banned"):
            banned_dir = get_output_dir(
                output_base, entry["category"], entry["subreddit"], "banned"
            )
            _save_banned_stub(entry["permalink"], banned_dir, stem_id)
            return True, "banned_subreddit", _mc_line(False, False) + " · stub (banned)", None
        if data.get("private"):
            priv_dir = get_output_dir(
                output_base, entry["category"], entry["subreddit"], "private"
            )
            _save_banned_stub(entry["permalink"], priv_dir, stem_id)
            return True, "subreddit_private", _mc_line(False, False) + " · stub (private)", None
        if data.get("forbidden"):
            forb_dir = get_output_dir(
                output_base, entry["category"], entry["subreddit"], "forbidden"
            )
            _save_forbidden_stub(entry["permalink"], forb_dir, stem_id)
            return True, "reddit_forbidden", _mc_line(False, False) + " · stub (403)", None
        if data.get("reddit_404"):
            gone_dir = get_output_dir(
                output_base, entry["category"], entry["subreddit"], "not_found"
            )
            _save_banned_stub(entry["permalink"], gone_dir, stem_id)
            return True, "reddit_404", _mc_line(False, False) + " · stub (404)", None
        post = data['post']
        comment = data['comment']
        author = sanitize_filename(comment.get('author') or 'unknown')
        title = sanitize_filename(post.get('title') or entry['id'])
        stem = sanitize_filename(f"{author} - {title}")
        dest_dir = get_output_dir(output_base, entry['category'], entry['subreddit'], 'comments')
        if already_downloaded(dest_dir, stem):
            return True, "already_downloaded", _mc_line(False, True) + " · saved comment (exists)", None
        ok = _save_comment(data, dest_dir, stem)
        if ok:
            return True, "success", _mc_line(False, True), None
        return False, "external_failed", _mc_line(False, False) + " · save failed", "comment: could not save .md"

    # -------------------------------------------------------------------- post
    data = fetch_post_and_comments(entry['permalink'])
    if not data:
        return False, "reddit_network_or_rate_limit", _mc_line(False, False) + " · no JSON", None

    # If the subreddit is banned/private, write a small marker file and move on.
    if data.get("banned"):
        banned_dir = get_output_dir(
            output_base, entry['category'], entry['subreddit'], 'banned'
        )
        stem = sanitize_filename(entry['id'])
        _save_banned_stub(entry['permalink'], banned_dir, stem)
        return True, "banned_subreddit", _mc_line(False, False) + " · stub (banned)", None

    if data.get("private"):
        priv_dir = get_output_dir(
            output_base, entry['category'], entry['subreddit'], 'private'
        )
        stem = sanitize_filename(entry['id'])
        _save_banned_stub(entry['permalink'], priv_dir, stem)
        return True, "subreddit_private", _mc_line(False, False) + " · stub (private)", None

    if data.get("reddit_404"):
        # Post or subreddit is gone; nothing more we can fetch
        gone_dir = get_output_dir(
            output_base, entry['category'], entry['subreddit'], 'not_found'
        )
        stem = sanitize_filename(entry['id'])
        _save_banned_stub(entry['permalink'], gone_dir, stem)
        return True, "reddit_404", _mc_line(False, False) + " · stub (404)", None

    if data.get("forbidden"):
        forb_dir = get_output_dir(
            output_base, entry["category"], entry["subreddit"], "forbidden"
        )
        stem = sanitize_filename(entry["id"])
        _save_forbidden_stub(entry["permalink"], forb_dir, stem)
        return True, "reddit_forbidden", _mc_line(False, False) + " · stub (403 forbidden)", None

    post = data['post']
    comments = data.get('comments') or []

    title = sanitize_filename(post.get('title') or entry['id'])
    author = sanitize_filename(post.get('author') or 'unknown')
    stem = sanitize_filename(f"{author} - {title}")
    url = (post.get('url') or '').strip()

    comments_dir = get_output_dir(
        output_base, entry['category'], entry['subreddit'], 'comments'
    )

    # ---- text / self post ----
    if post.get('is_self'):
        text_dir = get_output_dir(
            output_base, entry['category'], entry['subreddit'], 'texts'
        )
        if already_downloaded(text_dir, stem):
            m = True
            c = _comments_file_saved(comments_dir, stem) if comments else False
            return True, "already_downloaded", _mc_line(m, c) + " · exists", None
        ok_post = _save_text_post(post, text_dir, stem)
        ok_comments = _save_post_comments(post, comments, comments_dir, stem)
        # Even if the post body couldn't be saved, keep comments if we have them
        if ok_post or ok_comments:
            c_ok = bool(comments) and ok_comments
            note = _media_fail_note(ok_post, "text post: could not save .md")
            return True, "success", _mc_line(ok_post, c_ok), note
        return False, "external_failed", _mc_line(False, False), "text post: could not save .md"

    # ---- Reddit native gallery ----
    if post.get('is_gallery'):
        galleries_root = get_output_dir(
            output_base, entry['category'], entry['subreddit'], 'galleries'
        )
        if already_downloaded(galleries_root, stem, is_gallery=True):
            m = True
            c = _comments_file_saved(comments_dir, stem) if comments else False
            return True, "already_downloaded", _mc_line(m, c) + " · exists", None
        ok_media, err_m = _download_reddit_gallery(post, galleries_root, stem)
        ok_comments = _save_post_comments(post, comments, comments_dir, stem)
        if ok_media or ok_comments:
            c_ok = bool(comments) and ok_comments
            return True, "success", _mc_line(ok_media, c_ok), _media_fail_note(ok_media, err_m)
        return False, "external_failed", _mc_line(False, False), err_m or "reddit gallery failed"

    # ---- Reddit-hosted image ----
    if url.startswith('https://i.redd.it/'):
        media_dir = get_subreddit_dir(
            output_base, entry['category'], entry['subreddit']
        )
        if already_downloaded(media_dir, stem):
            m = True
            c = _comments_file_saved(comments_dir, stem) if comments else False
            return True, "already_downloaded", _mc_line(m, c) + " · exists", None
        ok_media, err_m = _download_direct(url, media_dir, stem)
        ok_comments = _save_post_comments(post, comments, comments_dir, stem)
        if ok_media or ok_comments:
            c_ok = bool(comments) and ok_comments
            return True, "success", _mc_line(ok_media, c_ok), _media_fail_note(ok_media, err_m)
        return False, "external_failed", _mc_line(False, False), err_m or "direct download failed"

    # ---- Reddit-hosted video ----
    if url.startswith('https://v.redd.it/') or post.get('is_video'):
        media_dir = get_subreddit_dir(
            output_base, entry['category'], entry['subreddit']
        )
        if already_downloaded(media_dir, stem):
            m = True
            c = _comments_file_saved(comments_dir, stem) if comments else False
            return True, "already_downloaded", _mc_line(m, c) + " · exists", None
        # Pass the full Reddit permalink so yt-dlp merges audio + video
        ok_media, err_m = _download_video_ytdlp(
            'https://www.reddit.com' + post['permalink'].rstrip('/'),
            media_dir, stem
        )
        ok_comments = _save_post_comments(post, comments, comments_dir, stem)
        if ok_media or ok_comments:
            c_ok = bool(comments) and ok_comments
            return True, "success", _mc_line(ok_media, c_ok), _media_fail_note(ok_media, err_m)
        return False, "external_failed", _mc_line(False, False), err_m or "yt-dlp failed"

    # ---- External URL ----
    if url:
        media_type, strategy = _classify_url(url)
        # Base dir for media (images/videos together)
        media_base = get_subreddit_dir(
            output_base, entry['category'], entry['subreddit']
        )

        if media_type == 'galleries':
            # Use a per-post sub-folder for galleries
            galleries_root = get_output_dir(
                output_base, entry['category'], entry['subreddit'], 'galleries'
            )
            gallery_dir = os.path.join(galleries_root, stem)
            if already_downloaded(galleries_root, stem, is_gallery=True):
                m = True
                c = _comments_file_saved(comments_dir, stem) if comments else False
                return True, "already_downloaded", _mc_line(m, c) + " · exists", None
            os.makedirs(gallery_dir, exist_ok=True)
            ok_media, err_g = _download_gallery_dl(url, gallery_dir, stem)
            err_m = err_g
            if not ok_media:
                ok_media, err_y = _download_video_ytdlp(url, media_base, stem)
                if ok_media:
                    err_m = ""
                else:
                    err_m = err_g or err_y
                    if err_g and err_y and err_g != err_y:
                        err_m = f"{err_g}; then {err_y}"
            ok_comments = _save_post_comments(post, comments, comments_dir, stem)
            if ok_media or ok_comments:
                c_ok = bool(comments) and ok_comments
                return True, "success", _mc_line(ok_media, c_ok), _media_fail_note(ok_media, err_m)
            return False, "external_failed", _mc_line(False, False), err_m or "external gallery failed"
        else:
            if already_downloaded(media_base, stem):
                m = True
                c = _comments_file_saved(comments_dir, stem) if comments else False
                return True, "already_downloaded", _mc_line(m, c) + " · exists", None
            err_m = ""
            if strategy == 'direct':
                ok_media, err_m = _download_direct(url, media_base, stem)
            else:
                ok_media, err_m = _download_video_ytdlp(url, media_base, stem)
            if not ok_media:
                ok2, err2 = _download_gallery_dl(url, media_base, stem)
                if ok2:
                    ok_media, err_m = True, ""
                else:
                    if err_m and err2:
                        err_m = f"{err_m}; then {err2}"
                    else:
                        err_m = err_m or err2
            ok_comments = _save_post_comments(post, comments, comments_dir, stem)
            if ok_media or ok_comments:
                c_ok = bool(comments) and ok_comments
                return True, "success", _mc_line(ok_media, c_ok), _media_fail_note(ok_media, err_m)
            return False, "external_failed", _mc_line(False, False), err_m or "external media failed"

    # ---- No media URL, but we might still have comments ----
    if comments:
        ok_comments = _save_post_comments(post, comments, comments_dir, stem)
        if ok_comments:
            logger.warning(
                "No media URL for post %s, saved comments only", entry['permalink']
            )
            return True, "success", _mc_line(False, bool(comments) and ok_comments), (
                "No media URL in Reddit JSON (comments archived only)"
            )

    logger.warning("No URL found for post %s", entry['permalink'])
    return False, "no_url", _mc_line(False, False) + " · no thread", "No media URL and comments not saved"
