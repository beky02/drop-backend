# SMS providers for login codes and notices (research, 25 Nov 2026)

> **Since then:** the owner chose AfroMessage (ADR-018 D2) and created the account on 30 Nov 2026; B16b built the
> adapter (`app/adapters/sms/README.md`), from the docs below. The token, the approved sender name and the
> answers to the questions at the end are still the owner's to get.

For B16b (the real SMS adapter) and the owner's choice of provider (plan O11 / B16 D2). DROP generates and checks
codes itself and only sends text, so the provider sits behind `SmsPort` and can be swapped later. This is
desk research from public pages: every price and feature below links to its source; anything not confirmed is marked
**unverified**. Ask the provider before signing (questions at the end).

## Comparison

| Provider | API | OTP / voice | Sender-ID approval | Networks | Price | Local? | Notes |
|---|---|---|---|---|---|---|---|
| **AfroMessage** | REST (GET/POST), Bearer token; send, bulk_send, status, balance; delivery callback (GET with `message_id`); status reply includes `parts` and `cost` [1] | Own code API (`/challenge`, `/verify`) [1], not needed by us; no voice found | unverified | Separate Ethio Telecom and Safaricom price routes [2] | 0.1725 ETB/SMS before VAT (0.198 with VAT); Safaricom route 0.15 ETB with a 460 ETB monthly minimum; plans 0 / 499 / 1,999 / 4,999 / 9,999 ETB a month with daily caps 100 / 100 / 1,000 / 20,000 / unlimited [2] | Yes (AfroReach Technology Plc) [4]; ETB | No sandbox found (the free plan can serve for tests); status lookups limited to 30/min [1]; callbacks appear unsigned |
| **GeezSMS** | REST (GET/POST); the token goes in the form or query, not a header; send, otp, bulk, balance; callback URL [5] | `/otp` endpoint [5]; no voice found | unverified | Docs say numbers "must start with 2519" [5]: **Safaricom (+2517) may not work** | 0.65 / 0.35 / 0.25 ETB by volume tier before VAT; credit never expires; shared short code [6] | Yes (Aquila ICT Solutions, Addis Ababa) [7]; ETB | Unicode up to 335 characters [5] |
| **Infobip** | Mature REST API, SDKs | 2FA product; voice in Ethiopia unverified | unverified | Averaged Ethiopian rate [8] | $0.26054/SMS (page dated 16 Nov 2026) [8] | No; USD | Data leaves Ethiopia |
| **Twilio** | Mature REST API, SDKs, webhooks | Verify $0.05 per success + channel [9]; voice to Ethiopian mobiles $0.4903/min [10] | 14 days; unregistered sender IDs blocked on Ethio Telecom since 8 Oct 2026 [11] | Registered alphanumeric ID on Ethio Telecom [11] | $0.3425 per segment [12] | No; USD | No promotional traffic on alphanumeric IDs [11]; data leaves Ethiopia |

**Dropped:** HahuCloud (SMS "Coming Soon" [13]); YeneSMS (no trace found); Ethio Telecom direct (a short-code
partnership with licence and roadmap requirements, one network only [14]; it revoked 47 companies' short codes over
consent [15]); Safaricom direct (sold through partners, one network only [16]); Plivo ("Delivery receipts not
supported" in Ethiopia [17]); Africa's Talking, Vonage, Termii (no Ethiopia rate found; unverified [18]).

**Amharic:** UCS-2, 70 characters per SMS (67 per part once split). Keep every template ≤ 70 characters; AfroMessage
bills per part [1].

**Data residency:** Proclamation 1321/2024 is reported to require personal data collected in Ethiopia to be stored
in Ethiopia, with transfers abroad only under conditions [19][20]. Numbers and message text are personal data, so
Infobip and Twilio send it abroad. Where AfroMessage and GeezSMS host their servers is unverified.

## Recommendation

1. **AfroMessage as the main provider.** Clean REST API with a Bearer token, delivery callbacks and a status lookup;
   the only local provider found with priced routes to both networks [2]; ETB billing at well under 1% of the
   international rates.
   - **Risk: the daily caps.** Real login volume needs the 4,999 ETB/month plan (20,000 SMS a day) or Enterprise.
     The demo fits the free or 499 plan.
   - Adapter rules for B16b: send with POST, never GET (no codes in URL logs); treat a callback as a hint and confirm
     with a status lookup (callbacks look unsigned); stay under the status rate limit.
2. **Backup:** GeezSMS if it confirms +2517 delivery (local, ETB, Unicode [5][6]; but its token travels in the body
   or URL). Otherwise Infobip as an emergency-only fallback ($0.26/SMS [8]; data leaves Ethiopia).
3. **Voice codes** ("Call me with the code") are only confirmed through Twilio ($0.4903/min [10]). Consistent with
   O35: no voice in phase 1.

## Ask the provider before signing

1. Sender-ID approval time and documents (licence, TIN, VAT). Does one approval cover Ethio Telecom and Safaricom?
2. AfroMessage: do the daily caps apply to API sends? What does the Safaricom 460 ETB minimum cover?
3. Throughput (messages/second), uptime commitment, delivery-report delay, every status value, signed callbacks?
4. A sandbox or test mode? Payment by telebirr? VAT invoices?
5. Where servers and message logs are hosted, how long message text is kept, and a data-processing agreement under
   Proclamation 1321/2024.
6. Do drop-start reminders count as promotional? Safaricom requires prior approval for promotional bulk SMS [16];
   Ethio Telecom revokes senders over consent [15].
7. GeezSMS: is +2517 supported, and can the token go in a header?
8. What happens to messages during regional network shutdowns?
9. Any local voice OTP?

## Sources

1. https://afromessage.com/developers
2. https://api.afromessage.com/api/public_subscriptions (the feed behind https://afromessage.com/pricing)
3. https://shega.co/news/afromessage-is-rising-as-ethiopias-sms-powerhouse (sponsored)
4. https://shega.co/news/afromessage-new-platform-to-empower-businesses-with-sms-communications-enters-ethiopian-market
5. https://documenter.getpostman.com/view/11254016/TzK2YZ2J
6. https://pricing.geezsms.com/#/pricing-dark (embedded at https://geezsms.com/#price)
7. https://geezsms.com
8. https://www.infobip.com/sms/pricing
9. https://www.twilio.com/en-us/user-authentication-identity/pricing/verify
10. https://www.twilio.com/en-us/voice/pricing/et
11. https://www.twilio.com/en-us/guidelines/et/sms
12. https://www.twilio.com/en-us/sms/pricing/et
13. https://hahucloud.com/sms
14. https://www.ethiotelecom.et/preliminary-engagement-criteria-for-vas-mt-payment-api-service-partnership/ (seen via a search summary)
15. https://addisfortune.news/telecom-to-resumes-short-code-sms-numbers
16. https://safaricom.et/index.php/products-services/personal-products-and-services/bulk-sms (now 404; seen via search index)
17. https://www.plivo.com/sms/coverage/et/
18. https://termii.com/pricing
19. https://digitalpolicyalert.org/change/12100-data-localisation-requirements-in-personal-data-protection-proclamation-proclamation-no-13212024
20. https://www.techhiveadvisory.africa/insights/review-of-ethiopias-data-protection-act (seen via a search summary)
