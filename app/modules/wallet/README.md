# modules/wallet

The only writer of wallets and ledger_entries. Debit/credit with before/after, cap, never negative.

**Task:** B03 · **Status:** stub (B01).

Layout when implemented: `router.py schemas.py service.py repo.py events.py interface.py tests/`.
Other modules may import only `app.modules.wallet.interface` and `app.modules.wallet.events`.
