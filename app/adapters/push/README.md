# adapters/push

Implements `PushPort` (`app/shared/ports.py`). **Task:** B10. telebirr hasn't said whether merchants may push
to mini-app users (`docs/telebirr.md` Q6), so `build_push(settings)` by `PUSH_MODE`:

- `none` (the default; required in production): `NoPush`, `available = False`. No push row is queued at all.
- `mock` (dev, tests): `MockPush` keeps the last 200 in `sent`; in dev it also posts them to the SMS sink's
  `/push`.

A real adapter replaces `NoPush` once Q6 is answered; the outbid push (plan D9) waits for it too.
