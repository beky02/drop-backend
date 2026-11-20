# modules/flags

Feature flags from the feature_flags table, default OFF, enforced server side.

**Task:** B03/B04 · **Status:** stub (B01).

Layout when implemented: `router.py schemas.py service.py repo.py events.py interface.py tests/`.
Other modules may import only `app.modules.flags.interface` and `app.modules.flags.events`.
