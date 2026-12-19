# asana-export

Export the tasks, subtasks, comments, project descriptions, status updates, and attached
files your Asana token can see, straight to plain files on your own disk.

If your plan includes Asana's full organization export, use that. Otherwise Asana's
built-in export does one project at a time, as CSV or JSON. It leaves out comments and
attachments, and it never includes tasks that aren't in a project. This script talks to
the Asana API with a Personal Access Token instead, so those come along too.

It's one Python file with a single dependency (`requests`).

## What you get

```
asana-export/
  text/tasks/<gid>.txt          one file per task: status, assignee, dates, projects,
                                sections, tags, description, custom fields, every
                                comment and activity entry, attachment list
  json/tasks/<gid>.json         the same task as raw API data, for scripts and imports
  text/projects/<gid>.txt       project description, project brief, status updates
  text/workspaces/<gid>.txt     team descriptions and goals
  attachments/<parent>/<file>   files uploaded to Asana, downloaded as-is
  index.jsonl                   one line per exported item, mapping the local file to its Asana URL
  users.json                    names and emails of workspace members
  errors.jsonl                  anything that failed, with the reason
```

Plain text means you can `grep` it, feed it to a search tool, run a secret scanner over
it, or just read it. The JSON files hold the same data the way the Asana API returns it,
if you'd rather load it into something else.

A task file looks like this:

```
SOURCE: task
GID: 1200000000000001
URL: https://app.asana.com/0/0/1200000000000001
NAME: Update onboarding checklist
TYPE: default_task
STATUS: completed 2024-03-02T09:00:00.000Z
ASSIGNEE: Sam Sample
CREATED: 2024-02-27T18:30:00.000Z
MODIFIED: 2024-03-02T09:00:00.000Z
START:
DUE: 2024-03-01
PARENT:
PROJECTS: Office Ops / In progress; New Hires
TAGS: onboarding
--- DESCRIPTION ---
Add the new laptop setup steps.
--- CUSTOM FIELDS ---
Priority: High
--- STORIES (comments and activity) ---
[2024-03-01T15:04:05.000Z] Alex Example: Draft is in the shared folder
[2024-03-02T09:00:00.000Z] Sam Sample: completed this task
--- ATTACHMENTS ---
checklist.pdf (host: asana)
```

## Requirements

- Python 3.9 or newer
- An Asana Personal Access Token

## Setup

```bash
git clone https://github.com/jgrant404/asana-export.git
cd asana-export
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Get a token

1. In Asana, open your profile picture, then **Settings**, then **Apps**, then
   **Developer apps** (or go straight to https://app.asana.com/0/my-apps).
2. Click **Create new token**, give it a name, and copy it.
3. Treat it like a password. It can see everything you can.

## Run

```bash
read -rs ASANA_TOKEN && export ASANA_TOKEN   # paste the token, press Enter; nothing is shown
.venv/bin/python asana_dump.py
```

`read -rs` keeps the token off the screen and out of your shell history. Typing
`export ASANA_TOKEN='...'` directly would save the token in your history.

You can also pass the token as an argument (`.venv/bin/python asana_dump.py <token>`),
but then it lands in your shell history.

The first line tells you which account the token belongs to, so you can make sure
you're pointed at the right one before a long run:

```
Account: Alex Example <alex@example.com>
Writing to /home/alex/asana-export/asana-export
Workspace: Example Co (1200000000000000)
  42 projects visible
  project 1200000000000123
  50 tasks processed, 12 queued, 50 total seen
  ...
```

To write somewhere else, set `ASANA_EXPORT_DIR`:

```bash
ASANA_EXPORT_DIR=/mnt/backup/asana .venv/bin/python asana_dump.py
```

## Re-running and resuming

It's safe to run again. Anything already on disk gets skipped, so if a run dies halfway
through (Ctrl-C, network drop, laptop going to sleep), start it again and it picks up
where it left off.

If a task changed since last time and you want the new version, delete its file in
`text/tasks/` and run again. That rewrites both the text and JSON files.

## Getting a whole team's Asana

A token sees what its owner sees. Tasks in shared projects are visible to everyone in
the project, but private tasks and private projects only show up for the people who have
access to them.

On a plan without service accounts, the way to get what the whole team can see is to have
each person make a token and run the script once, all into the same folder:

```bash
read -rs ASANA_TOKEN && export ASANA_TOKEN   # first person's token
.venv/bin/python asana_dump.py
read -rs ASANA_TOKEN && export ASANA_TOKEN   # second person's token
.venv/bin/python asana_dump.py
```

Anything an earlier run already exported gets skipped, so each run after the first only
fetches what's missing. Have everyone revoke their tokens when you're done.

## How long it takes

Asana rate-limits API calls, and the script backs off and retries when it hits the limit.
Each task costs a few calls: the task itself, its comments, its attachments, its
subtasks. A real export of 23,000 tasks across 250 projects took about 75 minutes. How
long yours takes depends on how many tasks and attachments you have. Attachments,
especially videos, usually account for most of the disk space.

## What it covers

| Included | Not included |
|---|---|
| Tasks and subtasks at any depth | Followers, likes, dependencies |
| Status, assignee, start and due dates, projects, sections, tags, parent task | Rich text formatting (descriptions are saved as plain text) |
| Descriptions and custom field values | |
| All comments and activity history | Files linked from Google Drive, Dropbox, Box, etc. (recorded in `index.jsonl` with their link, not downloaded) |
| Files uploaded to Asana (up to 500 MB each) | Portfolios, forms, rules |
| Tasks in My Tasks that are in no project | Messages and conversations |
| Project descriptions, briefs, status updates | Goals on plans that don't include them (logged in `errors.jsonl`, not fatal) |
| Team descriptions and goals | |

## Privacy

Everything stays on your machine. The script only talks to `app.asana.com` and to the
storage links Asana returns for attachment downloads.

Progress output never shows task names or content. The first lines do show the account's
name and email, the workspace names, and the output folder path. Remove those before
pasting the log anywhere.

The export contains whatever's in your Asana, including anything sensitive people have
pasted into tasks. Store it somewhere safe, and delete it when you're done.

## Troubleshooting

**`Token rejected: HTTP 401`**: the token is wrong, expired, or revoked. Make a new one.

**`HTTP 402` on goals**: your plan doesn't include goals. Everything else still exports.

**`HTTP 403` on some projects or tasks**: the token's owner can see that the item exists
but isn't allowed to read it. Run again with a token from someone who has access.

**It seems stuck**: it's probably waiting out a rate limit. Look for `rate limited,
sleeping` in the output.

## License

MIT. See [LICENSE](LICENSE).
