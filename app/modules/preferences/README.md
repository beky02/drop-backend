# modules/preferences

**Folded into `modules/users` in B04 (plan D4).** The preference columns (`locale`, `show_masked_phone`,
`reminders_enabled`, `sms_reminders`, `new_drop_alerts`) live on `users`. TDD §12.1 forbids one module
writing another's table, so `modules/users` owns them and serves `PATCH /me/preferences`. This package stays
empty so the module list in KICKOFF still resolves.
