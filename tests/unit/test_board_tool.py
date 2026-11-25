"""`make board` (`tools/board.py`): a task's state comes from git and its files, never a hand-kept field."""

from __future__ import annotations

from pathlib import Path

from tools.board import (
    GitFacts,
    Parked,
    Spec,
    backlog_open,
    build,
    format_brief,
    next_line,
    parse_parked,
    parse_request,
    parse_spec,
    snapshot,
)

ROOT = Path(__file__).resolve().parents[2]


def _git(
    branches: dict[str, bool] | None = None, merges: tuple[str, ...] = (), **on_branch: tuple[str, ...]
) -> GitFacts:
    return GitFacts(
        branch="main",
        main="abc1234",
        changed=0,
        untracked=(),
        branches=branches or {},
        merges=merges,
        on_branch={name.replace("__", "/"): files for name, files in on_branch.items()},
    )


def _states(
    specs: list[Spec], git: GitFacts, parked: dict[str, Parked] | None = None
) -> dict[str, tuple[str, str]]:
    return {row.id: (row.state, row.note) for row in build(specs, git, parked or {})}


def test_a_spec_gives_its_title_dependencies_and_status() -> None:
    spec = parse_spec(
        "B09d",
        "# B09d — Webhook and worker hardening\n\n"
        "**Status:** listed from [B09](../B09/report.md)'s review. **Not approved.**\n"
        "**Depends on:** B09, B09a (the durable word of success), B09d itself\n",
    )
    assert spec.title == "Webhook and worker hardening"
    assert spec.depends_on == ("B09", "B09a")
    assert spec.status == "listed from B09's review. Not approved."


def test_dependencies_stop_at_the_next_bold_label() -> None:
    spec = parse_spec("B16", "# B16 — Login\n**Depends on:** nothing. **Blocks:** B12a and the demo\n")
    assert spec.depends_on == ()


def test_a_dated_status_label_is_read() -> None:
    spec = parse_spec("B12", "# B12 — Hardening\n\n> **Status (25 Nov 2026):** plan approved with D1 = A\n")
    assert spec.status == "plan approved with D1 = A"


def test_merged_branch_is_done_and_a_merge_commit_counts_when_the_branch_is_gone() -> None:
    specs = [Spec("B01", "a", (), ""), Spec("B02", "b", (), "")]
    git = _git({"task/B01": True}, merges=("Merge task/B02: core rules",))
    assert _states(specs, git) == {"B01": ("done", ""), "B02": ("done", "")}


def test_a_merge_commit_of_a_split_is_not_its_parent() -> None:
    specs = [Spec("B09", "a", (), "")]
    assert _states(specs, _git(merges=("Merge task/B09a: refund safety",)))["B09"][0] == "ready"


def test_an_unmerged_branch_is_open_and_reads_its_report_from_the_branch() -> None:
    specs = [
        Spec("B05", "join", (), ""),
        Spec("B06", "bid", (), "", has_plan=True),
        Spec("B07", "engine", (), ""),
    ]
    git = _git(
        {"task/B05": False, "task/B06-bid": False, "task/B07": False},
        task__B05=("plan.md", "report.md", "spec.md"),
    )
    states = _states(specs, git)
    assert states["B05"] == ("open", "task/B05 — finished (report.md written): the owner's merge is next")
    assert states["B06"] == ("open", "task/B06-bid — in progress (plan.md written)")
    assert states["B07"] == ("open", "task/B07 — started, no plan yet")


def test_parked_beats_a_stale_branch() -> None:
    specs = [Spec("B09a", "refunds", ("B09",), "")]
    parked = {"B09a": Parked("superseded", "by B09g")}
    assert _states(specs, _git({"task/B09a": False}), parked) == {"B09a": ("parked", "superseded: by B09g")}


def test_ready_needs_every_dependency_done_or_superseded() -> None:
    specs = [
        Spec("B09", "top-up", (), ""),
        Spec("B09a", "refunds", (), ""),
        Spec("B09f", "finance", (), ""),
        Spec("B09d", "webhook", ("B09", "B09a"), ""),
        Spec("B09k", "later", ("B09f", "B99"), ""),
    ]
    parked = {"B09a": Parked("superseded", "by B09g"), "B09f": Parked("deferred", "telebirr phase 2")}
    states = _states(specs, _git({"task/B09": True}), parked)
    assert states["B09d"] == ("ready", "")
    assert states["B09k"] == ("waiting", "waits for B09f (deferred), B99 (no spec)")


def test_parked_lines_take_several_ids_and_links_and_stay_in_their_section() -> None:
    readme = (
        "## Next up\n- B12a — deferred: not here\n\n"
        "## Parked\n"
        "- [B09a](B09a/spec.md) — superseded: by B09g (no returns), the owner, 22 Nov 2026.\n"
        "- B09f, B09i, B09k — deferred: telebirr phase 2,\n  after Ethio Telecom accepts.\n"
        "- B12b — blocked: the ingress vendor\n\n"
        "## Other\n- B13 — deferred: not here either\n"
    )
    parked = parse_parked(readme)
    assert set(parked) == {"B09a", "B09f", "B09i", "B09k", "B12b"}
    assert parked["B09a"] == Parked("superseded", "by B09g (no returns), the owner, 22 Nov 2026.")
    assert parked["B09k"] == Parked("deferred", "telebirr phase 2, after Ethio Telecom accepts.")
    assert parked["B12b"].kind == "blocked"


def test_next_line_keeps_its_continuation_and_drops_link_syntax() -> None:
    readme = (
        "## Next up\n\n- **In flight:** none\n"
        "- **Next:** [B16](B16/spec.md) — phone login (M,\n  ~2 h).\n- **Then:** x\n"
    )
    assert next_line(readme) == "B16 — phone login (M, ~2 h)."
    assert next_line("## Next up\n- **Then:** x\n") is None


def test_backlog_counts_unticked_rows_per_numbered_section() -> None:
    backlog = (
        "# Backlog\n## 1. Fixes\n- [ ] a\n- [x] b\n## 2. Waits\n  - [ ] c\n- [ ] d\n## 3. Owed runs\nnone\n"
    )
    assert backlog_open(backlog) == {"§1": 1, "§2": 2, "§3": 0}


def test_a_contract_request_reads_its_status_without_the_comment() -> None:
    text = (
        "---\nstatus: proposed # proposed → accepted → in-contract → synced\n"
        "requested_by: F04e\n---\n\n# Repeat a key\n"
    )
    request = parse_request("020-repeat.md", text)
    assert (request.id, request.status, request.requested_by, request.title) == (
        "020",
        "proposed",
        "F04e",
        "Repeat a key",
    )


def test_the_brief_names_open_ready_and_the_next_line(tmp_path: Path) -> None:
    tasks = tmp_path / "docs" / "tasks"
    for task_id, deps in (("B01", "—"), ("B02", "B01"), ("B03", "B01")):
        (tasks / task_id).mkdir(parents=True)
        (tasks / task_id / "spec.md").write_text(
            f"# {task_id} — t\n**Depends on:** {deps}\n", encoding="utf-8"
        )
    (tasks / "README.md").write_text(
        "## Next up\n- **Next:** B02 — go.\n\n## Parked\n- B03 — deferred: later\n"
    )
    snap = snapshot(tmp_path, frontend=tmp_path / "nowhere")  # not a git repository: no branch is merged
    assert {row.id: row.state for row in snap.rows} == {"B01": "ready", "B02": "waiting", "B03": "parked"}
    assert snap.requests is None and snap.backlog is None
    brief = format_brief(snap)
    assert "open: none · ready: B01 · parked: B03." in brief
    assert "Next up (docs/tasks/README.md): B02 — go." in brief


def test_this_repository_has_a_row_for_every_task_folder() -> None:
    folders = {path.parent.name for path in (ROOT / "docs" / "tasks").glob("B*/spec.md")}
    assert {row.id for row in snapshot(ROOT).rows} == folders
