"""B09d (S2-6): `deserialize_job` returns only the shapes arq writes, so arq discards anything else instead of
crashing on it (probe N6)."""

from __future__ import annotations

import time

import pytest
from arq.jobs import DeserializationError, deserialize_job_raw, serialize_job, serialize_result

from app.entrypoints.worker import WorkerSettings, deserialize_job
from app.entrypoints.worker import serialize_job as our_serialize

XFAIL = pytest.mark.xfail(strict=True, reason="B09d review findings 1 and 2: fixed by the next commit")

BAD = [
    b'{"f":[]}',
    b'{"t":"x","f":"heartbeat","a":[],"k":{},"et":1}',
    b'{"t":0,"f":[],"a":[],"k":{},"et":1}',
    b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":"x"}',
    b'{"t":true,"f":"heartbeat","a":[],"k":{},"et":1}',
    b'{"t":0,"f":"heartbeat","a":{},"k":{},"et":1}',
    b'{"t":0,"f":"heartbeat","a":[],"k":[],"et":1}',
    b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":-1}',
    b'{"t":-1,"f":"heartbeat","a":[],"k":{},"et":1}',
    b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":1.5}',
    b'{"t":0,"f":"heart beat","a":[],"k":{},"et":1}',
    b'{"t":0,"f":"' + b"x" * 65 + b'","a":[],"k":{},"et":1}',
    b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":1,"zz":1}',
    pytest.param(
        b'{"t":null,"f":"reconcile_topups","a":[],"k":{},"et":999999999999999}', marks=XFAIL
    ),  # finding 2
    pytest.param(b'{"t":100000,"f":"reconcile_topups","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(
        b'{"t":1,"f":"reconcile_topups","a":[],"k":{},"et":1,"s":true,"r":1,"st":999999999999999,"ft":1}',
        marks=XFAIL,
    ),
    b"[1,2,3]",
    b"null",
    b"\xff\xfe",
]


@pytest.mark.parametrize("raw", BAD)
def test_refuses(raw: bytes) -> None:
    with pytest.raises(DeserializationError):
        deserialize_job_raw(raw, deserializer=deserialize_job)


@XFAIL
def test_every_cron_job_of_the_worker_is_accepted() -> None:
    """Review finding 1: arq queues a cron job as `cron:<name>`."""
    now = int(time.time() * 1000)
    for cron_job in WorkerSettings.cron_jobs:
        raw = serialize_job(cron_job.name, (), {}, None, now, serializer=our_serialize)
        assert deserialize_job_raw(raw, deserializer=deserialize_job)[0] == cron_job.name


def test_round_trips_jobs_and_results() -> None:
    now = int(time.time() * 1000)
    for job_try in (None, 0, 3):
        raw = serialize_job("reconcile_topups", (), {}, job_try, now, serializer=our_serialize)
        decoded_job: tuple[object, ...] = deserialize_job_raw(raw, deserializer=deserialize_job)
        assert decoded_job == (
            "reconcile_topups",
            [],
            {},
            job_try,
            now,
        )
    result = serialize_result(
        "reconcile_topups",
        (),
        {},
        1,
        now,
        False,
        RuntimeError("secret"),
        now,
        now,
        "ref",
        "arq:queue",
        job_id="abc",
        serializer=our_serialize,
    )
    assert result is not None
    decoded = deserialize_job(result)
    assert decoded["r"] == "RuntimeError" and decoded["s"] is False
