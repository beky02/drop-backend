# modules/admin

Admin console endpoints (RBAC, 2FA, IP allowlist).

**Task:** B05+ · **Status:** stub (B01).

Layout when implemented: `router.py schemas.py service.py repo.py events.py interface.py tests/`.
Other modules may import only `app.modules.admin.interface` and `app.modules.admin.events`.
