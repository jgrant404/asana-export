"""Export the tasks, comments, projects, and files one Asana Personal Access Token can see.

Usage:
  ASANA_TOKEN=<token> python asana_dump.py
  python asana_dump.py <token>

The first line printed is the account the token belongs to.
Set ASANA_EXPORT_DIR to change the output folder (default: ./asana-export).

Output layout:
  text/tasks/<gid>.txt          one file per task: status, assignee, dates, projects, tags,
                                description, custom fields, all stories
  json/tasks/<gid>.json         the same task as raw API data: task, stories, attachments
  text/projects/<gid>.txt       project description, brief, status updates
  text/workspaces/<gid>.txt     team descriptions and goals
  attachments/<parent>/<file>   raw files hosted by Asana
  index.jsonl                   maps every local file back to its Asana URL
  users.json                    workspace user names and emails
  errors.jsonl                  anything that failed, so nothing fails silently

Progress output never shows task names or content. The first lines show the account
name, email, workspace names, and output path: remove those before sharing the log.

Safe to re-run: tasks and attachments already on disk are skipped.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

API_BASE = "https://app.asana.com/api/1.0"
DUMP_DIR = Path(os.environ.get("ASANA_EXPORT_DIR", "asana-export")).resolve()
USAGE = "Usage: ASANA_TOKEN=<token> python asana_dump.py   (or: python asana_dump.py <token>)"
PAGE_LIMIT = 100
MAX_PAGES = 5000
MAX_RETRIES = 6
REQUEST_TIMEOUT_SECONDS = 60
MAX_ATTACHMENT_BYTES = 500 * 1024 * 1024

TASK_FIELDS = (
    "name,notes,permalink_url,num_subtasks,resource_subtype,"
    "completed,completed_at,created_at,modified_at,"
    "start_on,start_at,due_on,due_at,"
    "assignee.name,parent.name,tags.name,"
    "memberships.project.name,memberships.section.name,"
    "custom_fields.name,custom_fields.display_value"
)
STORY_FIELDS = "created_at,created_by.name,resource_subtype,text"
ATTACHMENT_FIELDS = "name,host,download_url,view_url,permanent_url,size"
PROJECT_FIELDS = "name,notes,permalink_url,archived,project_brief"


class AsanaError(Exception):
    """An Asana API call failed."""

    def __init__(self, status, path, message):
        super().__init__(f"HTTP {status} on {path}: {message}")


# Command line


def log(message):
    print(message, file=sys.stderr, flush=True)


def read_token():
    """Token from the command line, or from the ASANA_TOKEN environment variable."""
    if len(sys.argv) > 2:
        sys.exit(USAGE)
    if len(sys.argv) == 2:
        token = sys.argv[1].strip()
    else:
        token = os.environ.get("ASANA_TOKEN", "").strip()
    if not token:
        sys.exit(USAGE)
    return token


# HTTP helpers


def make_session(token):
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {token}"
    session.headers["Accept"] = "application/json"
    return session


def api_get(session, path, params=None):
    """GET one page. Retries on rate limits and server errors; raises AsanaError otherwise."""
    url = API_BASE + path
    for attempt in range(MAX_RETRIES):
        try:
            response = session.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as error:
            wait_seconds = 2 ** attempt
            log(f"  network error on {path} ({type(error).__name__}), retry in {wait_seconds}s")
            time.sleep(wait_seconds)
            continue

        if response.status_code == 200:
            return response.json()

        if response.status_code == 429:
            wait_seconds = int(response.headers.get("Retry-After", "30"))
            log(f"  rate limited, sleeping {wait_seconds}s")
            time.sleep(wait_seconds)
            continue

        if response.status_code >= 500:
            wait_seconds = 2 ** attempt
            log(f"  HTTP {response.status_code} on {path}, retry in {wait_seconds}s")
            time.sleep(wait_seconds)
            continue

        raise AsanaError(response.status_code, path, response.text[:300])

    raise AsanaError(0, path, f"gave up after {MAX_RETRIES} attempts")


def api_get_all(session, path, params=None):
    """GET every page of a list endpoint and return all items."""
    page_params = dict(params or {})
    page_params["limit"] = PAGE_LIMIT
    items = []
    for _ in range(MAX_PAGES):
        body = api_get(session, path, page_params)
        items.extend(body.get("data", []))
        next_page = body.get("next_page")
        if not next_page:
            return items
        page_params["offset"] = next_page["offset"]
    raise AsanaError(0, path, f"more than {MAX_PAGES} pages, stopping")


# File helpers


def safe_filename(name):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name or "unnamed")
    return cleaned[:120]


def append_jsonl(path, record):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def record_index(kind, file_path, gid, url, extra=None):
    record = {
        "kind": kind,
        "file": str(file_path.relative_to(DUMP_DIR)),
        "gid": gid,
        "url": url,
    }
    if extra:
        record.update(extra)
    append_jsonl(DUMP_DIR / "index.jsonl", record)


def record_error(what, gid, error):
    log(f"  ERROR {what} {gid}: {error}")
    append_jsonl(DUMP_DIR / "errors.jsonl", {"what": what, "gid": gid, "error": str(error)})


def write_text(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# Attachments


def download_file(download_url, destination):
    """Download a presigned URL. No Asana auth header: the URL is pre-signed for storage."""
    with requests.get(download_url, stream=True, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        response.raise_for_status()
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(destination.suffix + ".part")
        written = 0
        with open(partial, "wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                written += len(chunk)
                if written > MAX_ATTACHMENT_BYTES:
                    raise ValueError(f"larger than {MAX_ATTACHMENT_BYTES} bytes")
                handle.write(chunk)
        partial.rename(destination)


def describe_download_error(error):
    """Short reason for a failed download.

    Never uses str(error) for requests errors: those messages include the presigned
    download URL, which grants access to the file to anyone who has it.
    """
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}"
    if isinstance(error, requests.RequestException):
        return type(error).__name__
    if isinstance(error, OSError):
        return f"{type(error).__name__} (errno {error.errno})"
    # Remaining case is our own size-limit ValueError, whose message holds no URL.
    return str(error)


def public_attachment_fields(attachment):
    """Attachment metadata safe to save: drops the presigned links for Asana-hosted files."""
    fields = {
        "gid": attachment["gid"],
        "name": attachment.get("name"),
        "host": attachment.get("host"),
        "size": attachment.get("size"),
        "permanent_url": attachment.get("permanent_url"),
    }
    if attachment.get("host") != "asana":
        fields["view_url"] = attachment.get("view_url")
    return fields


def attachment_summary_lines(attachments):
    lines = []
    for attachment in attachments:
        name = attachment.get("name") or "unnamed"
        host = attachment.get("host") or "unknown"
        lines.append(f"{name} (host: {host})")
    return lines


def dump_attachments(session, parent_gid, parent_url):
    """Download Asana-hosted attachments; record external links in the index.

    Returns the attachments' metadata, without presigned links.
    """
    attachments = api_get_all(
        session, "/attachments", {"parent": parent_gid, "opt_fields": ATTACHMENT_FIELDS}
    )
    for attachment in attachments:
        gid = attachment["gid"]
        name = attachment.get("name") or "unnamed"
        host = attachment.get("host") or "unknown"

        if host != "asana" or not attachment.get("download_url"):
            record_index(
                "external_attachment",
                DUMP_DIR / "attachments" / parent_gid,
                gid,
                parent_url,
                {"host": host, "name": name, "link": attachment.get("view_url")},
            )
            continue

        destination = DUMP_DIR / "attachments" / parent_gid / f"{gid}_{safe_filename(name)}"
        if destination.exists():
            continue
        try:
            download_file(attachment["download_url"], destination)
        except (requests.RequestException, ValueError, OSError) as error:
            record_error("attachment_download", gid, describe_download_error(error))
            continue
        record_index("attachment", destination, gid, parent_url, {"name": name})
    return [public_attachment_fields(attachment) for attachment in attachments]


# Tasks


def name_of(value):
    """Name of a nested Asana object such as assignee or parent, or '' when unset."""
    return (value or {}).get("name") or ""


def format_memberships(task):
    """'Project / Section' for each project the task is in, joined with '; '."""
    parts = []
    for membership in task.get("memberships") or []:
        project_name = name_of(membership.get("project"))
        section_name = name_of(membership.get("section"))
        if section_name:
            parts.append(f"{project_name} / {section_name}")
        else:
            parts.append(project_name)
    return "; ".join(parts)


def format_task_fields(task):
    """Header lines with status, people, dates, and where the task lives."""
    if task.get("completed"):
        status = f"completed {task.get('completed_at') or ''}".strip()
    else:
        status = "open"
    parent = task.get("parent")
    parent_line = f"{name_of(parent)} ({parent['gid']})" if parent else ""
    tag_names = [name_of(tag) for tag in task.get("tags") or []]
    return [
        f"TYPE: {task.get('resource_subtype') or ''}",
        f"STATUS: {status}",
        f"ASSIGNEE: {name_of(task.get('assignee'))}",
        f"CREATED: {task.get('created_at') or ''}",
        f"MODIFIED: {task.get('modified_at') or ''}",
        f"START: {task.get('start_at') or task.get('start_on') or ''}",
        f"DUE: {task.get('due_at') or task.get('due_on') or ''}",
        f"PARENT: {parent_line}",
        f"PROJECTS: {format_memberships(task)}",
        f"TAGS: {', '.join(tag_names)}",
    ]


def format_task(task, stories, attachments):
    lines = [
        "SOURCE: task",
        f"GID: {task['gid']}",
        f"URL: {task.get('permalink_url', '')}",
        f"NAME: {task.get('name', '')}",
    ]
    lines.extend(format_task_fields(task))
    lines.extend([
        "--- DESCRIPTION ---",
        task.get("notes") or "",
        "--- CUSTOM FIELDS ---",
    ])
    for field in task.get("custom_fields") or []:
        value = field.get("display_value")
        if value:
            lines.append(f"{field.get('name', '')}: {value}")
    lines.append("--- STORIES (comments and activity) ---")
    for story in stories:
        author = (story.get("created_by") or {}).get("name", "system")
        lines.append(f"[{story.get('created_at', '')}] {author}: {story.get('text', '')}")
    lines.append("--- ATTACHMENTS ---")
    lines.extend(attachment_summary_lines(attachments))
    return lines


def dump_one_task(session, task):
    gid = task["gid"]
    task_file = DUMP_DIR / "text" / "tasks" / f"{gid}.txt"
    if task_file.exists():
        return
    url = task.get("permalink_url", "")
    stories = api_get_all(session, f"/tasks/{gid}/stories", {"opt_fields": STORY_FIELDS})
    attachments = dump_attachments(session, gid, url)
    json_file = DUMP_DIR / "json" / "tasks" / f"{gid}.json"
    write_json(json_file, {"task": task, "stories": stories, "attachments": attachments})
    # The text file is written last and marks the task done, so a crash mid-task
    # means the task is retried on the next run.
    write_text(task_file, format_task(task, stories, attachments))
    record_index("task", task_file, gid, url, {"json": str(json_file.relative_to(DUMP_DIR))})


def dump_task_queue(session, initial_tasks, seen_gids):
    """Dump tasks and all their subtasks, breadth-first with an explicit queue."""
    queue = list(initial_tasks)
    processed = 0
    while queue:
        task = queue.pop(0)
        gid = task["gid"]
        if gid in seen_gids:
            continue
        seen_gids.add(gid)

        try:
            dump_one_task(session, task)
            if task.get("num_subtasks"):
                subtasks = api_get_all(
                    session, f"/tasks/{gid}/subtasks", {"opt_fields": TASK_FIELDS}
                )
                queue.extend(subtasks)
        except AsanaError as error:
            record_error("task", gid, error)

        processed += 1
        if processed % 50 == 0:
            log(f"  {processed} tasks processed, {len(queue)} queued, {len(seen_gids)} total seen")


# Projects


def dump_project_details(session, project):
    gid = project["gid"]
    url = project.get("permalink_url", "")
    lines = [
        "SOURCE: project",
        f"GID: {gid}",
        f"URL: {url}",
        f"NAME: {project.get('name', '')}",
        f"ARCHIVED: {project.get('archived')}",
        "--- DESCRIPTION ---",
        project.get("notes") or "",
    ]

    brief = project.get("project_brief")
    if brief:
        lines.append("--- PROJECT BRIEF ---")
        try:
            brief_body = api_get(
                session, f"/project_briefs/{brief['gid']}", {"opt_fields": "title,text"}
            )
            lines.append(brief_body["data"].get("title") or "")
            lines.append(brief_body["data"].get("text") or "")
            brief_attachments = dump_attachments(session, brief["gid"], url)
            lines.extend(attachment_summary_lines(brief_attachments))
        except AsanaError as error:
            record_error("project_brief", brief["gid"], error)

    lines.append("--- STATUS UPDATES ---")
    try:
        updates = api_get_all(
            session,
            "/status_updates",
            {"parent": gid, "opt_fields": "title,text,created_at,author.name"},
        )
        for update in updates:
            author = (update.get("author") or {}).get("name", "")
            lines.append(f"[{update.get('created_at', '')}] {author}: {update.get('title', '')}")
            lines.append(update.get("text") or "")
    except AsanaError as error:
        record_error("status_updates", gid, error)

    lines.append("--- PROJECT ATTACHMENTS ---")
    try:
        project_attachments = dump_attachments(session, gid, url)
        lines.extend(attachment_summary_lines(project_attachments))
    except AsanaError as error:
        record_error("project_attachments", gid, error)

    project_file = DUMP_DIR / "text" / "projects" / f"{gid}.txt"
    write_text(project_file, lines)
    record_index("project", project_file, gid, url)


def dump_projects(session, workspace_gid, seen_project_gids, seen_task_gids):
    projects = api_get_all(
        session, "/projects", {"workspace": workspace_gid, "opt_fields": PROJECT_FIELDS}
    )
    log(f"  {len(projects)} projects visible")
    for project in projects:
        gid = project["gid"]
        if gid in seen_project_gids:
            continue
        seen_project_gids.add(gid)
        log(f"  project {gid}")
        dump_project_details(session, project)
        try:
            tasks = api_get_all(session, f"/projects/{gid}/tasks", {"opt_fields": TASK_FIELDS})
        except AsanaError as error:
            record_error("project_tasks", gid, error)
            continue
        dump_task_queue(session, tasks, seen_task_gids)


# Workspace-level: users, My Tasks, per-assignee tasks, teams, goals


def collect_users(session, workspace_gid, people):
    users = api_get_all(session, "/users", {"workspace": workspace_gid, "opt_fields": "name,email"})
    for user in users:
        if user.get("name"):
            people["names"].add(user["name"])
        if user.get("email"):
            people["emails"].add(user["email"])
    return users


def dump_my_tasks(session, workspace_gid, seen_task_gids):
    """Private tasks with no project only show up in their owner's My Tasks list."""
    task_list = api_get(session, "/users/me/user_task_list", {"workspace": workspace_gid})
    list_gid = task_list["data"]["gid"]
    tasks = api_get_all(
        session, f"/user_task_lists/{list_gid}/tasks", {"opt_fields": TASK_FIELDS}
    )
    log(f"  {len(tasks)} tasks in My Tasks")
    dump_task_queue(session, tasks, seen_task_gids)


def dump_tasks_by_assignee(session, workspace_gid, users, seen_task_gids):
    """Catches tasks assigned to anyone that this token can see but that sit in no project."""
    for user in users:
        try:
            tasks = api_get_all(
                session,
                "/tasks",
                {"assignee": user["gid"], "workspace": workspace_gid, "opt_fields": TASK_FIELDS},
            )
        except AsanaError as error:
            record_error("tasks_by_assignee", user["gid"], error)
            continue
        dump_task_queue(session, tasks, seen_task_gids)


def dump_workspace_extras(session, workspace_gid):
    lines = ["SOURCE: workspace", f"GID: {workspace_gid}", "URL: ", "--- TEAMS ---"]
    try:
        teams = api_get_all(
            session,
            f"/workspaces/{workspace_gid}/teams",
            {"opt_fields": "name,description"},
        )
        for team in teams:
            lines.append(f"{team.get('name', '')}: {team.get('description') or ''}")
    except AsanaError as error:
        record_error("teams", workspace_gid, error)

    lines.append("--- GOALS ---")
    try:
        goals = api_get_all(
            session, "/goals", {"workspace": workspace_gid, "opt_fields": "name,notes"}
        )
        for goal in goals:
            lines.append(f"{goal.get('name', '')}: {goal.get('notes') or ''}")
    except AsanaError as error:
        # Goals may not be available on every plan; logged, not fatal.
        record_error("goals", workspace_gid, error)

    workspace_file = DUMP_DIR / "text" / "workspaces" / f"{workspace_gid}.txt"
    write_text(workspace_file, lines)
    record_index("workspace", workspace_file, workspace_gid, "")


def dump_for_token(session, me, people, seen_project_gids, seen_task_gids):
    for workspace in me.get("workspaces", []):
        workspace_gid = workspace["gid"]
        log(f"Workspace: {workspace.get('name', '')} ({workspace_gid})")
        users = collect_users(session, workspace_gid, people)
        dump_workspace_extras(session, workspace_gid)
        dump_projects(session, workspace_gid, seen_project_gids, seen_task_gids)
        try:
            dump_my_tasks(session, workspace_gid, seen_task_gids)
        except AsanaError as error:
            record_error("my_tasks", workspace_gid, error)
        dump_tasks_by_assignee(session, workspace_gid, users, seen_task_gids)


def write_users_file(people):
    """Merge with the existing file, since runs with different tokens share one export."""
    users_file = DUMP_DIR / "users.json"
    names = set(people["names"])
    emails = set(people["emails"])
    if users_file.exists():
        existing = json.loads(users_file.read_text(encoding="utf-8"))
        names.update(existing.get("names", []))
        emails.update(existing.get("emails", []))
    payload = {"names": sorted(names), "emails": sorted(emails)}
    users_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def identify_account(session):
    """First call: show whose account this token belongs to before doing anything else."""
    try:
        body = api_get(session, "/users/me", {"opt_fields": "name,email,workspaces.name"})
    except AsanaError as error:
        sys.exit(f"Token rejected: {error}")
    me = body["data"]
    log(f"Account: {me.get('name', '?')} <{me.get('email', '?')}>")
    return me


def main():
    token = read_token()
    session = make_session(token)
    me = identify_account(session)

    DUMP_DIR.mkdir(parents=True, exist_ok=True)
    log(f"Writing to {DUMP_DIR}")
    people = {"names": set(), "emails": set()}
    seen_project_gids = set()
    seen_task_gids = set()
    try:
        dump_for_token(session, me, people, seen_project_gids, seen_task_gids)
    finally:
        # Written even on Ctrl-C or a crash, so a partial run still records who it saw.
        write_users_file(people)

    log(
        f"Done with {me.get('name', '?')}: "
        f"{len(seen_project_gids)} projects, {len(seen_task_gids)} tasks."
    )
    log(f"Errors (if any) are in {DUMP_DIR / 'errors.jsonl'}")


if __name__ == "__main__":
    main()
