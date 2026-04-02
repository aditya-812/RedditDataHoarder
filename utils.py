import os
import re

# Characters illegal in Windows filenames; covers all major OSes
_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# Collapse runs of whitespace/underscores left by sanitization
_WHITESPACE = re.compile(r'[\s_]+')


def sanitize_filename(text: str, max_len: int = 80) -> str:
    """Return a filesystem-safe version of *text*, trimmed to *max_len* chars."""
    text = _ILLEGAL.sub('_', text)
    text = _WHITESPACE.sub(' ', text).strip('. ')
    return text[:max_len].strip('. ') or 'untitled'


def get_output_dir(base: str, category: str, subreddit: str, media_type: str) -> str:
    """Build and create the path  base/category/subreddit/media_type/."""
    path = os.path.join(base, category, subreddit, media_type)
    os.makedirs(path, exist_ok=True)
    return path


def get_subreddit_dir(base: str, category: str, subreddit: str) -> str:
    """Build and create the path base/category/subreddit/."""
    path = os.path.join(base, category, subreddit)
    os.makedirs(path, exist_ok=True)
    return path


def already_downloaded(directory: str, stem: str, is_gallery: bool = False) -> bool:
    """
    Return True if *stem* appears to have been downloaded already.

    For galleries the check looks for a non-empty sub-directory named *stem*.
    For everything else it looks for any file whose name (minus extension) matches
    *stem* exactly — this handles yt-dlp adding its own extension.
    """
    if is_gallery:
        gallery_path = os.path.join(directory, stem)
        return os.path.isdir(gallery_path) and bool(os.listdir(gallery_path))

    if not os.path.isdir(directory):
        return False

    for fname in os.listdir(directory):
        if os.path.splitext(fname)[0] == stem:
            return True
    return False
