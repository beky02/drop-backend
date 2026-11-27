# B27 plan — the dev stack starts

auto-approved (chain mode, /pm). D1 and D2 take the recommended answers under **the owner's standing approval
(27 Nov 2026)**. The project-lead scope step was folded into the spec /pm wrote from the lead's pick (gates and
panel are in `spec.md`); nothing in it was missing for a plan.

## Decisions
- **D1 = B** (the owner's standing approval, 27 Nov 2026): all five `_KEY_PATHS` refuse an empty value at load,
  naming the variable. The three JWT/admin paths read `""` as `.` exactly like the telebirr ones; one validator
  covers them. The preflight checks every key path that is set; the two telebirr paths must also be set (the
  worker and the API refuse without them). Only the two telebirr paths get a dev default (spec scope 2).
- **D2 = A** (the owner's standing approval, 27 Nov 2026): a changed `POSTGRES_HOST_PORT` means editing the four
  database URLs in `.env` by hand; `.env.example` says so beside the port. No derived URLs: the URLs stay
  explicit, and the production "set explicitly" guards read them unchanged.

## Design
1. `app/shared/config.py`
   - `field_validator(*_KEY_PATHS, mode="before")`: a blank string → `ValueError("<NAME> is set but empty …")`.
   - In `_production_guards` (first thing): `drop_env in ("dev", "test")` and `telebirr_mode == "mock"` → an unset (not in `model_fields_set`)
     `telebirr_private_key_path` / `telebirr_public_key_path` becomes `DEV_KEYS_DIR / merchant_dev_private.pem` /
     `telebirr_mock_public.pem` (absolute, from the repo). Staging and production: untouched, so their guards are
     unchanged. `TELEBIRR_MODE=real`: stays `None` (the adapter's "set …").
2. `tools/dev_preflight.py` (new): loads `Settings()` exactly as the processes do (env over `.env`). A settings
   error → prints each error's field and message only (never `input_value`: other fields hold passwords) and
   exits 1. Then each key path: set but not a readable regular file → `NAME=<path> is not a readable file: run
   `make keys`, or copy the line from .env.example`; a telebirr path unset → `set NAME`. Exit 1 on any. Never
   opens a key.
3. `tools/dev.sh`: `uv run --frozen python -m tools.dev_preflight` after `tools.dev_keys`, before `docker compose`.
4. `docker-compose.yml`: `"127.0.0.1:${POSTGRES_HOST_PORT:-5432}:5432"`. `.env.example`: `POSTGRES_HOST_PORT=5432`
   with the D2 comment; the key-path comment says an empty value is refused and unset means the dev key.
5. `infra/README.md` / `README.md`: the dev note (port, preflight).

No contract, migration, golden, dependency, money, lock or clock change. Files shared with B16e: none so far
(B16e told of `config.py` / `.env.example`).

## Criteria → tests
| Criterion | Evidence |
|---|---|
| 1 preflight: empty, directory, missing → exit 1 naming the variable and `make keys`; dev keys → 0; no key content | `tests/unit/test_dev_preflight.py::test_empty_path_fails`, `::test_directory_fails`, `::test_missing_file_fails`, `::test_dev_keys_pass`, `::test_output_has_no_key_content`, `::test_settings_error_hides_values`; by hand: `tools/dev.sh`'s check step with `TELEBIRR_PRIVATE_KEY_PATH=` (quoted in report) |
| 2 settings: empty refused; dev/test+mock default; real unset; staging/production no default, guards hold | `tests/unit/test_dev_key_defaults.py::test_empty_key_path_refused[5 names]`, `::test_dev_and_test_mock_default_to_dev_keys[dev,test]`, `::test_real_mode_keeps_unset`, `::test_staging_gets_no_default`, existing `test_production_refuses_missing_or_dev_keys` |
| 3 compose port reads `POSTGRES_HOST_PORT`, default 5432, loopback | `tests/unit/test_dev_stack.py::test_postgres_port_is_configurable_and_loopback`; by hand: `docker compose config` with 5433 |
| 4 docs read as built, no new dependency | review; `uv.lock` untouched |

## Gates
`make check` + the new unit tests. `make gate` owed (compose is a fallback file → every slow test; the owner's
word, 27 Nov 2026): `make gate` on `task/B27` against `main` at ed772ba. No perf path. Review: security-privacy.

## Risks / conflicts
- Defaulting in `test` changes `Settings(_env_file=None)` in unit tests: the telebirr paths are now set. Only a
  field not in `model_fields_set` is defaulted, so an explicit `None` (a test's override) stays `None`. Checked: no
  current test relies on an unset path (integration tests pass explicit paths).
- No doc conflict found.
