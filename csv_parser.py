import csv
import re
from typing import List, Dict

_SUBREDDIT_RE = re.compile(r'/r/([^/]+)/')


def _subreddit(permalink: str) -> str:
    m = _SUBREDDIT_RE.search(permalink)
    return m.group(1) if m else 'unknown'


def _read(filepath: str) -> List[Dict]:
    with open(filepath, newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def parse_saved_posts(filepath: str) -> List[Dict]:
    """Return one entry per row in saved_posts.csv."""
    entries = []
    for row in _read(filepath):
        pid = row.get('id', '').strip()
        permalink = row.get('permalink', '').strip()
        if not pid or not permalink:
            continue
        entries.append({
            'id': pid,
            'permalink': permalink,
            'subreddit': _subreddit(permalink),
            'category': 'saved',
            'type': 'post',
        })
    return entries


def parse_upvoted_posts(filepath: str) -> List[Dict]:
    """Return entries from post_votes.csv where direction == 'up'."""
    entries = []
    for row in _read(filepath):
        if row.get('direction', '').strip().lower() != 'up':
            continue
        pid = row.get('id', '').strip()
        permalink = row.get('permalink', '').strip()
        if not pid or not permalink:
            continue
        entries.append({
            'id': pid,
            'permalink': permalink,
            'subreddit': _subreddit(permalink),
            'category': 'upvoted',
            'type': 'post',
        })
    return entries


def parse_saved_comments(filepath: str) -> List[Dict]:
    """Return entries from saved_comments.csv."""
    entries = []
    for row in _read(filepath):
        cid = row.get('id', '').strip()
        permalink = row.get('permalink', '').strip()
        if not cid or not permalink:
            continue
        entries.append({
            'id': cid,
            'permalink': permalink,
            'subreddit': _subreddit(permalink),
            'category': 'saved',
            'type': 'comment',
        })
    return entries
