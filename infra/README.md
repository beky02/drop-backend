# infra

Deployment (compose/k8s/ansible), nginx/TLS, observability (dashboards, alert rules, OTel collector).
In-country hosting (Proc. 1321/2024). Filled in **B12**.

## Admin ingress (B05, ADR-010)

The admin console and the mini-app share the API process. They don't share an ingress.

| Ingress | Serves | Rules |
|---|---|---|
| Public LB (mini-app) | `/v1/*` except `/v1/admin/*` | `/v1/admin/*` → 404 at the LB, so admin routes are never reachable from the internet. |
| Admin ingress | `/v1/admin/*` only | VPN or an IP allowlist (TDD §8.2), then the **admin identity proxy**. |

The admin identity proxy:
- signs admins in with **TOTP 2FA** (an identity-aware proxy or IdP; the API never sees passwords or TOTP codes);
- issues a short **ES256 JWT** for the API: `aud=drop-admin`, `iss=$ADMIN_JWT_ISSUER`, `sub`=admin id (UUID),
  `role` ∈ ADMIN/OPS/FINANCE/SUPPORT/COMPLIANCE, lifetime ≤ 1 h;
- signs with its own key. The API gets only the public half (`ADMIN_JWT_PUBLIC_KEY_PATH`, from the secrets
  manager). It must never be the user-token key; staging and production refuse that at startup.

Key rotation: publish the new public key, switch the proxy, wait out the old tokens (≤ 1 h), then remove the
old key. Today the API accepts one admin key, so the switch is a deploy of the new public key at the same time
as the proxy switch. Accepting a list of keys is a follow-up.

If the proxy is down, admins can't get tokens and every `/v1/admin/*` call is 401. The mini-app is unaffected.
