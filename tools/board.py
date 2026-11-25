"""The task board (`make board`): where every task stands, in one short read, for the project-lead agent,
`/next`, `/pm` and the SessionStart hook. It changes nothing.

No spec carries its state by hand: the board works it out from git and the task's files, so it can't drift.

- **parked**: `docs/tasks/README.md` "## Parked" lists it (superseded, deferred or blocked: the owner's call);
- **open**: a `task/<ID>` (or `task/<ID>-…`) branch exists and isn't merged into main. With a report.md it is
  finished, and the owner's merge is next;
- **done**: its branch is merged into main, or main has a "Merge task/<ID>" commit;
- **ready**: none of these, and every task its `**Depends on:**` line names is done (or superseded);
- **waiting**: the rest, with what each waits for.

It also shows README's "Next:" line, the open rows of `docs/tasks/BACKLOG.md` per section, and
drop-frontend's contract requests (`../drop-frontend/docs/contract-requests`, or `DROP_FRONTEND_DIR`) that
are still ours to do.

    python -m tools.board            the summary (about 20 lines)
    python -m tools.board --brief    two lines, for the SessionStart hook
    python -m tools.board --json     everything, as JSON
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final, Literal

ROOT: Final = Path(__file__).resolve().parents[1]
TASK_ID: Final = re.compile(r"^B\d{2}[a-z]?$")
ID_IN_TEXT: Final = re.compile(r"\bB\d{2}[a-z]?\b")
PARKED_LINE: Final = re.compile(
    r"^- (?P<ids>.+?)\s+[—–-]\s+(?P<kind>superseded|deferred|blocked)\b:?[ \t]*(?P<why>.*(?:\n[ \t]+\S.*)*)$",
    re.M,
)
OURS: Final = ("proposed", "accepted")  # a contract request in these states is still drop-backend's to do
SHOWN: Final = 100  # characters of a spec's Status line on the board

State = Literal["parked", "open", "done", "ready", "waiting"]


@dataclass(frozen=True)
class Spec:
    id: str
    title: str
    depends_on: tuple[str, ...]
    status: str  # the spec's **Status:** line as plain text, "" when it has none
    has_plan: bool = False
    has_report: bool = False


@dataclass(frozen=True)
class Parked:
    kind: str  # superseded | deferred | blocked
    why: str


@dataclass(frozen=True)
class GitFacts:
    branch: str
    main: str
    changed: int  # tracked files with changes
    untracked: tuple[str, ...]
    branches: Mapping[str, bool]  # every local branch → merged into main
    merges: tuple[str, ...]  # subjects of main's merge commits, newest first
    # each unmerged task branch → the files in its docs/tasks/<ID>/ (its plan and report live there)
    on_branch: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Row:
    id: str
    title: str
    state: State
    note: str
    status: str


@dataclass(frozen=True)
class Request:
    id: str
    status: str
    requested_by: str
    title: str


@dataclass(frozen=True)
class Snapshot:
    git: GitFacts
    contract: str
    next: str | None
    rows: tuple[Row, ...]
    other_unmerged: tuple[str, ...]
    backlog: Mapping[str, int] | None  # open rows per "§n", None when BACKLOG.md is missing
    requests: tuple[Request, ...] | None  # None when drop-frontend isn't next to us
    last_merged: str | None


def plain(text: str) -> str:
    """Markdown → one plain line: links keep their text, bold and code marks go, whitespace collapses."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return " ".join(text.replace("**", "").replace("`", "").split())


def section(markdown: str, heading: str) -> str:
    """The body of `## <heading>` up to the next `## ` heading, or ""."""
    found = re.search(rf"^## {re.escape(heading)}[ \t]*\n(.*?)(?=^## |\Z)", markdown, re.M | re.S)
    return found.group(1) if found else ""


def parse_spec(task_id: str, text: str, *, has_plan: bool = False, has_report: bool = False) -> Spec:
    """Title, dependencies and Status line of a spec. Dependencies are the IDs on its `**Depends on:**` line,
    before any other bold label on that line (`**Blocks:**` names the other direction)."""
    title = re.search(r"^#\s+\S+\s+[—–-]\s+(.+)$", text, re.M)
    deps = re.search(r"^\*\*Depends on:\*\*(.*)$", text, re.M)
    named = ID_IN_TEXT.findall(deps.group(1).split("**")[0]) if deps else []
    status = re.search(r"^>?\s*\*\*Status\b[^*]*\*\*\s*(.+)$", text, re.M)
    return Spec(
        id=task_id,
        title=plain(title.group(1)) if title else "",
        depends_on=tuple(dict.fromkeys(dep for dep in named if dep != task_id)),
        status=plain(status.group(1)) if status else "",
        has_plan=has_plan,
        has_report=has_report,
    )


def parse_parked(readme: str) -> dict[str, Parked]:
    """README's "## Parked" lines: `- <one or more IDs> — superseded|deferred|blocked: why, who, when`."""
    parked: dict[str, Parked] = {}
    for line in PARKED_LINE.finditer(section(readme, "Parked")):
        for task_id in ID_IN_TEXT.findall(line["ids"]):
            parked[task_id] = Parked(line["kind"], plain(line["why"]))
    return parked


def next_line(readme: str) -> str | None:
    """README's `- **Next:**` bullet under "## Next up", with its continuation lines, as plain text."""
    bullet = re.search(r"^- \*\*Next:\*\*[ \t]*(.+(?:\n[ \t]+\S.*)*)", section(readme, "Next up"), re.M)
    return plain(bullet.group(1)) if bullet else None


def backlog_open(backlog: str) -> dict[str, int]:
    """Unticked rows (`- [ ]`) under each numbered `## n. …` section of BACKLOG.md."""
    counts: dict[str, int] = {}
    for head in re.finditer(r"^## (\d+)\.", backlog, re.M):
        body = backlog[head.end() :].split("\n## ", 1)[0]
        counts[f"§{head.group(1)}"] = len(re.findall(r"^\s*- \[ \]", body, re.M))
    return counts


def parse_request(name: str, text: str) -> Request:
    """A drop-frontend contract request (`NNN-slug.md`): frontmatter status and requester, and its title."""
    front = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.S)

    def value(key: str) -> str:
        found = re.search(rf"^{key}:[ \t]*(.*)$", front.group(1), re.M) if front else None
        return re.sub(r"\s+#.*$", "", found.group(1)).strip() if found else ""

    title = re.search(r"^#\s+(.+)$", text, re.M)
    return Request(
        name[:3], value("status") or "unknown", value("requested_by"), plain(title.group(1)) if title else ""
    )


def _order(task_id: str) -> tuple[int, str]:
    return int(task_id[1:3]), task_id[3:]


def task_branches(task_id: str, branches: Mapping[str, bool]) -> list[str]:
    return sorted(
        name for name in branches if name == f"task/{task_id}" or name.startswith(f"task/{task_id}-")
    )


def is_merged(task_id: str, git: GitFacts) -> bool:
    if any(git.branches[name] for name in task_branches(task_id, git.branches)):
        return True
    subject = re.compile(rf"^Merge (?:branch ')?task/{task_id}(?:[-:' ]|$)")
    return any(subject.match(line) for line in git.merges)


def build(specs: Sequence[Spec], git: GitFacts, parked: Mapping[str, Parked]) -> list[Row]:
    """Each spec's state, in ID order. Parked comes first (an owner's call beats a stale branch), then an
    unmerged branch, then merged."""
    known = {spec.id for spec in specs}
    done = {spec.id for spec in specs if is_merged(spec.id, git)}
    met = done | {task_id for task_id, park in parked.items() if park.kind == "superseded"}

    def label(dep: str) -> str:
        if dep in parked:
            return f"{dep} ({parked[dep].kind})"
        return dep if dep in known else f"{dep} (no spec)"

    rows: list[Row] = []
    for spec in sorted(specs, key=lambda spec: _order(spec.id)):
        unmerged = [name for name in task_branches(spec.id, git.branches) if not git.branches[name]]
        files = {file for name in unmerged for file in git.on_branch.get(name, ())}
        if spec.id in parked:
            park = parked[spec.id]
            rows.append(
                Row(spec.id, spec.title, "parked", f"{park.kind}: {park.why}".rstrip(": "), spec.status)
            )
        elif unmerged:
            if spec.has_report or "report.md" in files:
                note = "finished (report.md written): the owner's merge is next"
            elif spec.has_plan or "plan.md" in files:
                note = "in progress (plan.md written)"
            else:
                note = "started, no plan yet"
            rows.append(Row(spec.id, spec.title, "open", f"{unmerged[0]} — {note}", spec.status))
        elif spec.id in done:
            rows.append(Row(spec.id, spec.title, "done", "", spec.status))
        else:
            missing = [dep for dep in spec.depends_on if dep not in met]
            if missing:
                note = "waits for " + ", ".join(label(dep) for dep in missing)
                rows.append(Row(spec.id, spec.title, "waiting", note, spec.status))
            else:
                rows.append(Row(spec.id, spec.title, "ready", "", spec.status))
    return rows


def _git(*args: str, cwd: Path) -> str:
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 B607
            ["git", *args],  # noqa: S607
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout if done.returncode == 0 else ""


def collect_git(cwd: Path = ROOT) -> GitFacts:
    def names(*args: str) -> list[str]:
        out = _git("branch", *args, "--format=%(refname:short)", cwd=cwd)
        return [line.strip() for line in out.splitlines() if line.strip() and not line.startswith("(")]

    merged = set(names("--merged", "main"))
    branches = {name: name in merged for name in names()}
    status = _git("status", "--porcelain", cwd=cwd).splitlines()
    on_branch: dict[str, tuple[str, ...]] = {}
    for name, is_in in branches.items():
        task = re.match(r"^task/(B\d{2}[a-z]?)(?:-|$)", name)
        if task and not is_in:  # an open task's plan and report live on its branch, not in this checkout
            listed = _git("ls-tree", "--name-only", f"{name}:docs/tasks/{task.group(1)}", cwd=cwd)
            on_branch[name] = tuple(listed.split())
    return GitFacts(
        branch=_git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd).strip() or "?",
        main=_git("rev-parse", "--short", "main", cwd=cwd).strip() or "?",
        changed=sum(1 for line in status if line and not line.startswith("??")),
        untracked=tuple(line[3:] for line in status if line.startswith("??")),
        branches=branches,
        merges=tuple(_git("log", "main", "--merges", "--format=%s", "-n", "500", cwd=cwd).splitlines()),
        on_branch=on_branch,
    )


def read_specs(tasks: Path) -> list[Spec]:
    if not tasks.is_dir():
        return []
    return [
        parse_spec(
            folder.name,
            (folder / "spec.md").read_text(encoding="utf-8"),
            has_plan=(folder / "plan.md").is_file(),
            has_report=(folder / "report.md").is_file(),
        )
        for folder in tasks.iterdir()
        if folder.is_dir() and TASK_ID.match(folder.name) and (folder / "spec.md").is_file()
    ]


def read_requests(frontend: Path) -> tuple[Request, ...] | None:
    folder = frontend / "docs" / "contract-requests"
    if not folder.is_dir():
        return None
    return tuple(
        parse_request(path.name, path.read_text(encoding="utf-8"))
        for path in sorted(folder.glob("[0-9][0-9][0-9]-*.md"))
    )


def snapshot(root: Path = ROOT, frontend: Path | None = None) -> Snapshot:
    tasks = root / "docs" / "tasks"
    readme = (tasks / "README.md").read_text(encoding="utf-8") if (tasks / "README.md").is_file() else ""
    backlog = tasks / "BACKLOG.md"
    openapi = root / "contracts" / "openapi.yaml"
    version = (
        re.search(r"^  version:\s*(\S+)", openapi.read_text(encoding="utf-8"), re.M)
        if openapi.is_file()
        else None
    )
    git = collect_git(root)
    rows = build(read_specs(tasks), git, parse_parked(readme))
    task_owned = {name for row in rows for name in task_branches(row.id, git.branches)}
    last = next(
        (
            found.group(1)
            for line in git.merges
            if (found := re.match(r"^Merge (?:branch ')?task/(B\d{2}[a-z]?)", line))
        ),
        None,
    )
    if frontend is None:
        frontend = Path(os.environ.get("DROP_FRONTEND_DIR", str(root.parent / "drop-frontend")))
    return Snapshot(
        git=git,
        contract=version.group(1) if version else "?",
        next=next_line(readme),
        rows=tuple(rows),
        other_unmerged=tuple(
            sorted(n for n, merged in git.branches.items() if not merged and n not in task_owned)
        ),
        backlog=backlog_open(backlog.read_text(encoding="utf-8")) if backlog.is_file() else None,
        requests=read_requests(frontend),
        last_merged=last,
    )


def _tree(git: GitFacts) -> str:
    if not git.changed and not git.untracked:
        return "clean"
    parts = [f"{git.changed} changed"] if git.changed else []
    if git.untracked:
        shown = ", ".join(git.untracked[:3]) + (
            f" and {len(git.untracked) - 3} more" if len(git.untracked) > 3 else ""
        )
        parts.append(f"{len(git.untracked)} untracked ({shown})")
    return ", ".join(parts)


def _requests(requests: tuple[Request, ...] | None) -> str:
    if requests is None:
        return "drop-frontend not found (set DROP_FRONTEND_DIR)"
    ours = {state: [r.id for r in requests if r.status == state] for state in OURS}
    theirs = [r.id for r in requests if r.status == "in-contract"]
    return (
        "; ".join(f"{state} {' '.join(ids) or 'none'}" for state, ids in ours.items())
        + f" · in our contract, their sync pending: {' '.join(theirs) or 'none'}"
    )


def _short(text: str) -> str:
    return text if len(text) <= SHOWN else text[: SHOWN - 1].rstrip() + "…"


def format_board(snap: Snapshot) -> str:
    git = snap.git

    def rows(state: State, show_status: bool = False) -> list[str]:
        chosen = [row for row in snap.rows if row.state == state]
        if not chosen:
            return ["  - none"]
        lines = []
        for row in chosen:
            line = f"  - {row.id} {row.title}" + (f" — {row.note}" if row.note else "")
            lines.append(line)
            if show_status and row.status:
                lines.append(f"      status: {_short(row.status)}")
        return lines

    done = sum(1 for row in snap.rows if row.state == "done")
    backlog = (
        " · ".join(f"{key} {count}" for key, count in snap.backlog.items()) + " open rows"
        if snap.backlog is not None
        else "no docs/tasks/BACKLOG.md"
    )
    parked = [row for row in snap.rows if row.state == "parked"]
    return "\n".join(
        [
            f"Board — branch {git.branch} · main {git.main} · {_tree(git)} · contract {snap.contract}",
            f"Next (docs/tasks/README.md): {snap.next or 'no - **Next:** line'}",
            "Open (a task branch not merged into main):",
            *rows("open", show_status=True),
            "Ready (every dependency done):",
            *rows("ready", show_status=True),
            "Waiting on another task:",
            *rows("waiting", show_status=True),
            "Parked (docs/tasks/README.md, the owner's call):",
            *([f"  - {row.id} — {_short(row.note)}" for row in parked] or ["  - none"]),
            f"Other branches not merged: {', '.join(snap.other_unmerged) or 'none'}",
            f"Backlog (docs/tasks/BACKLOG.md): {backlog}",
            f"drop-frontend contract requests waiting on us (their status): {_requests(snap.requests)}",
            f"Done: {done} tasks" + (f" (last merged: {snap.last_merged})" if snap.last_merged else ""),
        ]
    )


def format_brief(snap: Snapshot) -> str:
    def ids(state: State) -> str:
        return ", ".join(row.id for row in snap.rows if row.state == state) or "none"

    git = snap.git
    first = (
        f"Board: branch {git.branch} · main {git.main} · {_tree(git)} · contract {snap.contract} · "
        f"open: {ids('open')} · ready: {ids('ready')} · parked: {ids('parked')}."
    )
    if snap.next:
        second = (
            f"Next up (docs/tasks/README.md): {_short(snap.next)} "
            "/next shows the whole picture; /pm runs the queue, each task in its own session; "
            "/task next runs one here."
        )
    else:
        second = "docs/tasks/README.md has no '- **Next:**' line: /next (project-lead) makes the pick."
    return f"{first}\n{second}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.board", description=__doc__.split("\n\n")[0])
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument("--json", action="store_true", help="everything, as JSON")
    shape.add_argument("--brief", action="store_true", help="two lines, for the SessionStart hook")
    args = parser.parse_args(argv)
    snap = snapshot()
    if args.json:
        print(json.dumps(asdict(snap), indent=2, ensure_ascii=False))
    elif args.brief:
        print(format_brief(snap))
    else:
        print(format_board(snap))
    return 0


if __name__ == "__main__":
    sys.exit(main())
