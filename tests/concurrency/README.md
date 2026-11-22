# tests/concurrency

N parallel bidders, bid vs closer races, invariants after each run. From **B03/B06**.

**B08** `test_gateway_fanout_load.py`: the gateway as a subprocess, 5,000 sockets from 5 client subprocesses
(`_ws_load_client.py`), 50 bids/s for 30 s; commit → client latency to `build/gateway_fanout.json`. Knobs:
`DROP_FANOUT_SOCKETS`, `DROP_FANOUT_RATE`, `DROP_FANOUT_S`, `DROP_FANOUT_CLIENTS`, `DROP_FANOUT_GATEWAYS`. Run it
alone: it is timing-sensitive and uses most of the machine for about a minute.
