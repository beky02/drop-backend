# tools/load

**B12:** the load scenarios live in `tests/load/` (`make load [SCENARIO=s1|s2|s3|s4|k]`) and the chaos ones in
`tests/chaos/` (`make chaos`): a Python harness on the processes as at launch, not k6 (B12 plan D2). Their numbers
go to `build/load_*.json` and `build/chaos_*.json`; `docs/tasks/B12/report.md` has the runs.
