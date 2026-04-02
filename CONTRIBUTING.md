# Contributing

Thanks for helping improve Reddit Data Hoarder.

## Pull requests

1. Fork the repository and create a branch for your change.
2. Keep changes focused on a single concern (bugfix, feature, or docs).
3. Do not commit personal Reddit export files (`saved_posts.csv`, `post_votes.csv`, `saved_comments.csv`) or download directories.
4. Match existing code style (formatting, naming, minimal comments).

## Checks

```bash
python -m py_compile main.py downloader.py csv_parser.py utils.py
python main.py --help
```

## Issues

When reporting bugs, include OS, Python version, and a **redacted** example (subreddit/post type only if needed)—avoid sharing private or sensitive URLs in public issues.
