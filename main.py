"""
Reddit Data Hoarder
--------------------
Downloads all saved and upvoted Reddit posts from the three exported CSV files
and organises them under downloads/saved|upvoted/<subreddit>/.

Usage
-----
    python main.py                          # process everything → downloads/
    python main.py --output /my/path        # custom output directory
    python main.py --source saved           # only saved posts
    python main.py --source upvoted         # only upvoted posts
    python main.py --source comments        # only saved comments
    python main.py --delay 1.5              # seconds between Reddit API calls
"""

import argparse
import csv
import logging
import os
import sys

from tqdm import tqdm

try:
    from colorama import Fore, Style, init as colorama_init

    colorama_init(autoreset=True)
    _HAS_COLORAMA = True
except Exception:
    Fore = Style = None  # type: ignore
    _HAS_COLORAMA = False

from csv_parser import parse_saved_comments, parse_saved_posts, parse_upvoted_posts
from downloader import download_entry


def _flags_from_details(details: str) -> tuple[bool | None, bool | None]:
    """Parse Media ✅/❌ and Comments ✅/❌ from the first line of *details*."""
    first = (details or "").split("\n", 1)[0]
    m_ok: bool | None = None
    c_ok: bool | None = None
    if "Media ✅" in first:
        m_ok = True
    elif "Media ❌" in first:
        m_ok = False
    if "Comments ✅" in first:
        c_ok = True
    elif "Comments ❌" in first:
        c_ok = False
    return m_ok, c_ok


# ---------------------------------------------------------------------------
# Logging: tqdm-safe console (no broken progress bar) + optional colors
# ---------------------------------------------------------------------------


class TqdmLoggingHandler(logging.Handler):
    """Emit log records via tqdm.write so the progress bar is not corrupted."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            tqdm.write(msg, file=sys.stderr, end="\n")
        except Exception:
            self.handleError(record)


class ColorFormatter(logging.Formatter):
    """Color level names for console (file handler uses plain Formatter)."""

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if not _HAS_COLORAMA:
            return text
        if record.levelno >= logging.ERROR:
            return f"{Fore.RED}{text}{Style.RESET_ALL}"
        if record.levelno >= logging.WARNING:
            return f"{Fore.YELLOW}{text}{Style.RESET_ALL}"
        return f"{Fore.CYAN}{text}{Style.RESET_ALL}"


def _setup_logging(output_dir: str) -> None:
    log_path = os.path.join(output_dir, "failed_posts.log")
    fmt_plain = "%(asctime)s  %(levelname)-8s  %(message)s"
    datefmt = "%Y-%m-%d %H:%M:%S"

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.WARNING)
    file_handler.setFormatter(logging.Formatter(fmt_plain, datefmt))

    console_handler = TqdmLoggingHandler(logging.INFO)
    console_handler.setFormatter(ColorFormatter("%(levelname)-8s  %(message)s"))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(console_handler)


def _print_banner(title: str, subtitle: str = "") -> None:
    """Large section header (no tqdm — print before starting a batch bar)."""
    line = "=" * 72
    if _HAS_COLORAMA:
        print(f"\n{Fore.GREEN}{Style.BRIGHT}{line}")
        print(f"  {title}")
        if subtitle:
            print(f"  {subtitle}")
        print(f"{line}{Style.RESET_ALL}\n", flush=True)
    else:
        print(f"\n{line}\n  {title}")
        if subtitle:
            print(f"  {subtitle}")
        print(f"{line}\n", flush=True)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download saved & upvoted Reddit posts from exported CSV files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--output",
        default="downloads",
        help="Root output directory (default: downloads/)",
    )
    parser.add_argument(
        "--source",
        choices=["saved", "upvoted", "comments", "all"],
        default="all",
        help="Which collection to process (default: all)",
    )
    parser.add_argument(
        "--saved-csv",
        default="saved_posts.csv",
        metavar="FILE",
        help="Path to saved_posts.csv",
    )
    parser.add_argument(
        "--votes-csv",
        default="post_votes.csv",
        metavar="FILE",
        help="Path to post_votes.csv",
    )
    parser.add_argument(
        "--comments-csv",
        default="saved_comments.csv",
        metavar="FILE",
        help="Path to saved_comments.csv",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        metavar="SECONDS",
        help="Delay between Reddit API calls in seconds (default: 1.0)",
    )
    args = parser.parse_args()

    os.makedirs(args.output, exist_ok=True)
    _setup_logging(args.output)
    logger = logging.getLogger(__name__)

    status_path = os.path.join(args.output, "status.csv")
    existing_status: dict[str, dict] = {}
    if os.path.isfile(status_path):
        with open(status_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                key = f"{row.get('category', '')}:{row.get('id', '')}"
                existing_status[key] = row

    def is_permanent(status: str) -> bool:
        return status in {
            "success",
            "already_downloaded",
            "banned_subreddit",
            "subreddit_private",
            "reddit_forbidden",
            "reddit_404",
            "no_url",
            "external_failed",
        }

    # Batches: (banner_title, subtitle, entries)
    batches: list[tuple[str, str, list]] = []

    if args.source in ("saved", "all"):
        if not os.path.isfile(args.saved_csv):
            logger.error("saved_posts.csv not found at '%s'", args.saved_csv)
            sys.exit(1)
        saved = parse_saved_posts(args.saved_csv)
        filtered: list = []
        for e in saved:
            key = f"{e['category']}:{e['id']}"
            prev = existing_status.get(key)
            if prev and is_permanent(prev.get("status", "")):
                continue
            filtered.append(e)
        skipped = len(saved) - len(filtered)
        batches.append(
            (
                "DOWNLOADING SAVED POSTS",
                f"{len(filtered)} to process · {skipped} skipped (already handled)",
                filtered,
            )
        )

    if args.source in ("upvoted", "all"):
        if not os.path.isfile(args.votes_csv):
            logger.error("post_votes.csv not found at '%s'", args.votes_csv)
            sys.exit(1)
        upvoted = parse_upvoted_posts(args.votes_csv)
        filtered = []
        for e in upvoted:
            key = f"{e['category']}:{e['id']}"
            prev = existing_status.get(key)
            if prev and is_permanent(prev.get("status", "")):
                continue
            filtered.append(e)
        skipped = len(upvoted) - len(filtered)
        batches.append(
            (
                "DOWNLOADING UPVOTED POSTS",
                f"{len(filtered)} to process · {skipped} skipped (already handled)",
                filtered,
            )
        )

    if args.source in ("comments", "all"):
        if not os.path.isfile(args.comments_csv):
            logger.error("saved_comments.csv not found at '%s'", args.comments_csv)
            sys.exit(1)
        comments = parse_saved_comments(args.comments_csv)
        filtered = []
        for e in comments:
            key = f"{e['category']}:{e['id']}"
            prev = existing_status.get(key)
            if prev and is_permanent(prev.get("status", "")):
                continue
            filtered.append(e)
        skipped = len(comments) - len(filtered)
        batches.append(
            (
                "DOWNLOADING SAVED COMMENTS",
                f"{len(filtered)} to process · {skipped} skipped (already handled)",
                filtered,
            )
        )

    total_all = sum(len(b[2]) for b in batches)
    if total_all == 0:
        logger.info("Nothing to download.")
        return

    failed_urls: list[str] = []
    interrupted = False
    stats_attempted = 0
    stats_ok = 0
    stats_media_yes = 0
    stats_comments_yes = 0
    bar_fmt = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}]"

    try:
        for banner_title, subtitle, entries in batches:
            if not entries:
                continue
            _print_banner(banner_title, subtitle)
            with tqdm(
                total=len(entries),
                unit="post",
                bar_format=bar_fmt,
                dynamic_ncols=True,
                colour="green",
            ) as pbar:
                for entry in entries:
                    # Progress line: subreddit only (no "saved" / "upvoted" prefix)
                    pbar.set_description_str(f"r/{entry['subreddit']}", refresh=False)
                    try:
                        ok, status, details, media_note = download_entry(
                            entry, args.output, api_delay=args.delay
                        )
                    except Exception as exc:
                        logger.exception(
                            "Unexpected error for %s: %s", entry["permalink"], exc
                        )
                        ok, status, details, media_note = (
                            False,
                            "unknown_error",
                            str(exc),
                            None,
                        )

                    stats_attempted += 1
                    m_flag, c_flag = _flags_from_details(details)
                    if m_flag is True:
                        stats_media_yes += 1
                    if c_flag is True:
                        stats_comments_yes += 1
                    if ok:
                        stats_ok += 1

                    row_details = details
                    if media_note:
                        row_details = f"{details}\nMedia: {media_note}"

                    key = f"{entry['category']}:{entry['id']}"
                    existing_status[key] = {
                        "id": entry["id"],
                        "permalink": entry["permalink"],
                        "category": entry["category"],
                        "subreddit": entry["subreddit"],
                        "status": status,
                        "details": row_details,
                    }

                    if not ok:
                        failed_urls.append(entry["permalink"])
                        logger.warning(
                            "FAILED  %s (%s) — %s",
                            entry["permalink"],
                            status,
                            details,
                        )
                        if media_note:
                            logger.warning("        ↳ %s", media_note)
                    else:
                        logger.info("OK      %s — %s", entry["permalink"], details)
                        if media_note:
                            logger.info("        ↳ %s", media_note)

                    pbar.update(1)
    except KeyboardInterrupt:
        interrupted = True
        tqdm.write(
            "\nInterrupted (Ctrl+C); writing partial status.csv…",
            file=sys.stderr,
        )
        logger.warning(
            "Interrupted by user (Ctrl+C); writing partial status.csv and exiting."
        )

    if existing_status:
        fieldnames = [
            "id",
            "permalink",
            "category",
            "subreddit",
            "status",
            "details",
        ]
        with open(status_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in sorted(
                existing_status.values(),
                key=lambda r: (r.get("category", ""), r.get("id", "")),
            ):
                writer.writerow(row)

    sep = "─" * 60
    fail_n = len(failed_urls)
    print(f"\n{sep}")
    print("  RUN SUMMARY")
    print(f"  Posts attempted (this run):  {stats_attempted}")
    print(f"  Succeeded (overall):         {stats_ok}")
    print(f"  Failed:                      {fail_n}")
    print(f"  With media (✅):             {stats_media_yes}")
    print(f"  With comments (✅):          {stats_comments_yes}")
    print(
        "    (Media/Comments ✅ include new downloads and items already on disk from resume.)"
    )
    if interrupted:
        print(
            f"  Stopped early (Ctrl+C). Queue had up to {total_all} entries this session."
        )
    print(f"{sep}")
    if failed_urls:
        log_path = os.path.join(args.output, "failed_posts.log")
        print(f"  Failed URLs logged to: {log_path}")
    print(f"  Status CSV:            {status_path}")
    print(f"  Output directory:      {os.path.abspath(args.output)}")
    print(f"{sep}\n")


if __name__ == "__main__":
    main()
