# tests/concurrency

N parallel bidders, bid vs closer races, invariants after each run. From **B03/B06**.

**B08** `test_gateway_fanout_load.py`: the gateway as a subprocess, 5,000 sockets from 5 client subprocesses
(`_ws_load_client.py`), 50 bids/s for 30 s; commit → client latency to `build/gateway_fanout.json`. Knobs:
`DROP_FANOUT_SOCKETS`, `DROP_FANOUT_RATE`, `DROP_FANOUT_S`, `DROP_FANOUT_CLIENTS`, `DROP_FANOUT_GATEWAYS`. Run it
alone: it is timing-sensitive and uses most of the machine for about a minute.

**B13, B13a: what runs where.** A test that measures time, or whose outcome races a short deadline, is marked
`perf`: `make perf` runs it without coverage (and `AB=main` against `main`), `make verify` and `make check` never
do. Each perf test writes its numbers with `tests/_perf.py::report` into `build/*.json`. Every other clock read
or deadline in `tests/` is in `tests/meta/timed_in_verify.py` with its margin (bound ÷ worst seen under a
loaded `make verify`, at least 4×), which `tests/meta/test_b13_gate.py` checks with `tools/timing_scan.py`.
`python -m tools.timing_scan` shows what it finds and what the list is missing.
