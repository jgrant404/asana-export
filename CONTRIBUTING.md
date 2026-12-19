# Contributing

Bug reports and pull requests are welcome.

## Reporting a bug

Open an issue with:

- What you ran and what you expected
- The terminal output, with the account name, email, workspace names, and folder path
  at the top removed
- Which Asana plan you're on (Personal, Starter, Advanced, Enterprise), since some endpoints vary by plan

Never paste your token or anything from the export folder.

## Pull requests

- Keep it to one file and one dependency unless there's a strong reason not to.
- Plain functions, no classes beyond what's already there.
- Never print task names, descriptions, comments, or file names. Progress output stays
  limited to IDs and counts.
- Run `ruff check .` before opening the PR. CI runs the same check.
