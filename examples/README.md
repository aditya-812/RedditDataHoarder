# Example: CSV shape from Reddit’s data export

After you request your data from Reddit and receive the ZIP, extract these files next to `main.py` (or pass `--saved-csv` / `--votes-csv` / `--comments-csv`).

## `saved_posts.csv`

```csv
id,permalink
abc123,https://www.reddit.com/r/example/comments/abc123/title_here/
```

## `post_votes.csv`

Must include a `direction` column; only rows with `up` are used.

```csv
id,permalink,direction
xyz789,https://www.reddit.com/r/example/comments/xyz789/another/,up
```

## `saved_comments.csv`

```csv
id,permalink
def456,https://www.reddit.com/r/example/comments/abc123/title/def456/
```

Column names must match exactly (as produced by Reddit’s export). Do not commit real export files to git; they are listed in `.gitignore`.
