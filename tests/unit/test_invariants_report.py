"""modules/invariants.report: logs every violation, alerts once on errors, never includes PII."""

from __future__ import annotations

import pytest

from app.modules.invariants.interface import Violation, report


def test_alerts_once_with_counts_only(capsys: pytest.CaptureFixture[str]) -> None:
    alerts: list[str] = []
    n = report(
        [
            Violation("wallet_ledger_mismatch", "error", 2, ("u1", "u2")),
            Violation("bid_hash_chain", "error", 1, ("d1",)),
            Violation("balance_above_cap", "warning", 1, ("u3",)),
        ],
        alert=alerts.append,
    )
    assert n == 2
    assert alerts == ["invariant violations: wallet_ledger_mismatch=2, bid_hash_chain=1"]
    assert "+251" not in alerts[0]


def test_no_alert_when_only_warnings() -> None:
    alerts: list[str] = []
    assert report([Violation("balance_above_cap", "warning", 1, ("u",))], alert=alerts.append) == 0
    assert report([], alert=alerts.append) == 0
    assert alerts == []


def test_default_alert_is_sentry(monkeypatch: pytest.MonkeyPatch) -> None:
    import sentry_sdk

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(sentry_sdk, "capture_message", lambda msg, level: sent.append((msg, level)))
    report([Violation("audit_hash_chain", "error", 1, ("7",))])
    assert sent == [("invariant violations: audit_hash_chain=1", "error")]


def test_worker_schedules_nightly_invariants_at_0200_addis() -> None:
    from app.entrypoints.worker import WorkerSettings, nightly_invariants

    jobs = [j for j in WorkerSettings.cron_jobs if j.coroutine is nightly_invariants]
    assert len(jobs) == 1
    assert (jobs[0].hour, jobs[0].minute) == ({23}, {0})  # 23:00 UTC = 02:00 EAT
