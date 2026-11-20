# modules/auth

telebirr auth-code exchange, ES256 JWT, refresh rotation with reuse detection, consent gate.

**Task:** B04 · **Status:** stub (B01).

Layout when implemented: `router.py schemas.py service.py repo.py events.py interface.py tests/`.
Other modules may import only `app.modules.auth.interface` and `app.modules.auth.events`.
