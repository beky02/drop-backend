# B09 probes (second review, reproduced at f1f63be)

Starting points for the failing tests of B09a–e. They are `.py.txt` so that neither pytest nor the linters collect
them: they print what they saw (`CHECK …`) instead of asserting it. `contract_schema.py.txt` is the exception: a
finished draft test that passes on the contract of f1f63be and fails on mutated ones.

Run one in a throwaway copy (Testcontainers only, never the dev stack):

```
git archive HEAD | tar -x -C <dir>
cp docs/tasks/B09/probes/money.py.txt <dir>/tests/integration/test_probe.py
cd <dir> && <repo>/.venv/bin/python -m pytest -s -p no:cacheprovider tests/integration/test_probe.py
```

| File | Task | What was seen |
|---|---|---|
| `money.py.txt` | B09a | H1: success stored, then reversed, paid twice, invariants clean. M1: a stored answer never due. M2: a stored window refusal reversed. R01: the R11 double payment. |
| `security.py.txt` | B09a, B09b, B09d | N2: malformed success, reversed. N3: no evidence. N1: 3 and 5 statements per replay. N4: 1.9 / 23.5 / 130 ms per claim. N5: four spellings reach the route. N6: bad job shapes accepted. |
| `concurrency.py.txt` | B09b, B09c | N1: about 700 ms per claim at 2,050 due. N2: 990th of 1,001. N3: 224–275 ms with `wait_ms=50`. N4: 300.1 s. N6: no alert. N7: run ended after 2 of 12. |
| `contract_schema.py.txt` | B09e | Catches the four wrong contract edits that the B09 test and the drift check missed. |
