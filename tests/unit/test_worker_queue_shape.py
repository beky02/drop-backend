"""B09d (S2-6): `deserialize_job` returns only the shapes arq writes, so arq discards anything else instead of
crashing on it (probe N6)."""

from __future__ import annotations

import time

import pytest
from arq.jobs import DeserializationError, deserialize_job_raw, serialize_job, serialize_result

from app.entrypoints.worker import deserialize_job
from app.entrypoints.worker import serialize_job as our_serialize

XFAIL = pytest.mark.xfail(strict=True, reason="B09d: fixed by the next commits")

BAD = [
    b'{"f":[]}',
    pytest.param(b'{"t":"x","f":"heartbeat","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":[],"a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":"x"}', marks=XFAIL),
    pytest.param(b'{"t":true,"f":"heartbeat","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":{},"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":[],"k":[],"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":-1}', marks=XFAIL),
    pytest.param(b'{"t":-1,"f":"heartbeat","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":1.5}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heart beat","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"' + b"x" * 65 + b'","a":[],"k":{},"et":1}', marks=XFAIL),
    pytest.param(b'{"t":0,"f":"heartbeat","a":[],"k":{},"et":1,"zz":1}', marks=XFAIL),
    b"[1,2,3]",
    b"null",
    b"\xff\xfe",
]


@pytest.mark.parametrize("raw", BAD)
def test_refuses(raw: bytes) -> None:
    with pytest.raises(DeserializationError):
        deserialize_job_raw(raw, deserializer=deserialize_job)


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
