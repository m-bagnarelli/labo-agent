# ADR 0089 — WhatsApp numbers per laboratory: Tech Provider, coexistence, one number per conversation

**Date:** 2026-10-19 · **Status:** accepted (increment 1 built 2026-10-20; 2–4 pending)
**Does not change:** webhook signature check and inbound routing by `phone_number_id` (F0), Argentine id normalization
(ADR 0004), `/reset` (ADR 0016/0046), `DRY_RUN` (ADR 0018), the operator panel's tenant scoping (ADR 0028)

## Context

A second laboratory is about to be added: a simulation of the first real customer, which will most likely be the
first production laboratory. It has one sede and one WhatsApp number, used today in the **WhatsApp Business app** on a
phone, and every patient already has that number. It must stay.

Today the product has one Meta app (LAC, development mode, webhook → staging) and one sending identity for all
tenants: `WhatsAppProvider` is built once from `WA_ACCESS_TOKEN` and `WA_PHONE_NUMBER_ID` (`app/main.py`). Inbound
messages already reach the right tenant (`tenants.wa_phone_number_id`), but replies always leave from LAB DEMO's number.
Two tenants with the same `phone_number_id` break ingest (`scalar_one_or_none` raises), so the number cannot simply be
shared.

Mariano asked for the WhatsApp architecture that covers every case: more laboratories, laboratories with a number per
sede, staging versus production. He does not want to revisit it later.

Options considered for how laboratories reach Meta:

1. **Every number in our business portfolio.** Rejected. The laboratory would not own its number, and Meta expects the
   display name to match the account owner. We would pay and re-bill all messaging, and one enforcement action would hit
   every customer.
2. **One Meta app per laboratory.** Rejected. Each laboratory would need its own webhook, app secret and token, and
   onboarding would be manual. It does not scale.
3. **A BSP** (Twilio, 360dialog…). Rejected by the stack: Meta's Cloud API directly, no BSP.
4. **Tech Provider.** Chosen. This is Meta's model for software sold to many businesses. Each laboratory owns its
   business portfolio, its WhatsApp account and its number, and shares them with our app. The laboratory pays Meta
   directly with its own card.

## Decision

1. **We become a Meta Tech Provider.** Mariano verifies his business with Meta. He is registered under monotributo,
   and a domain, a simple website and an email on that domain are still to be done. Then the production app passes
   App Review for `whatsapp_business_messaging` and `whatsapp_business_management`. This is the long pole, so it starts
   now, in parallel with the code. Which documents Meta accepts for Argentina is to be confirmed when the process starts.

2. **Two Meta apps, one per environment.**

   | | LAC (existing) | Production app (new) |
   |---|---|---|
   | Environment | Staging, development mode | Production, live mode |
   | Webhook | Staging | Production |
   | Review | None | Tech Provider App Review |

   The app id, app secret and verify token are per environment: today's global variables, unchanged. The two webhooks
   cannot cross.

3. **Laboratories already on the WhatsApp Business app keep their number through coexistence.** The number keeps
   working in the app on the reception's phone and is also served by the Cloud API. Constraints:
   - Meta offers coexistence only through **Embedded Signup**, so it is only open to Tech Providers. We integrate
     **v4**, because v2 and v3 were deprecated on 2026-10-15.
   - **Hosted Embedded Signup** (a link to a page Meta hosts) is preferred if it supports coexistence; otherwise the
     button lives in the operator panel.
   - Throughput is fixed at 20 messages per second.
   - Fallback if verification stalls: migrate the number fully to the Cloud API. The number is kept, but the phone app
     stops working on it, and everything is answered from the panel.

4. **A WhatsApp number is its own entity.**
   - A tenant has one or more numbers. Each holds its `phone_number_id`, its WhatsApp account id (`waba_id`), its
     display phone and an optional sede. A number with no sede is a central line.
   - This one model covers one number per laboratory, one per sede, and a central line plus sede lines.
   - `tenants.wa_phone_number_id` moves into it.
   - The token is the environment's system-user token by default. A per-laboratory business token from Embedded Signup
     is a secret and never goes in git. Where it is stored is decided with increment 3.
   - `labwin_bearer_token` leaves `tenants.json` for the same reason before a real laboratory is configured. Done
     2026-10-21 (ADR 0094): the file names an environment variable.

5. **A conversation belongs to a number, not to a tenant.**
   - A conversation is (laboratory, number, patient phone); it was (laboratory, patient phone). The laboratory stays
     in the key so a staging number lent to another laboratory starts fresh conversations there, and the panel keeps
     scoping on `tenant_id` (ADR 0028).
   - Every reply leaves from the number the patient wrote to. Meta's 24-hour window is per number–patient pair, and a
     reply from another number would come from a stranger.
   - A number with a sede pre-fills the request's sede, as `sole_sede` does today. The patient can still change sede,
     and the reply still leaves from the same number.
   - Meta message templates, which are needed to write after 24 hours, are per WhatsApp account, so a laboratory with
     several numbers creates each template once per account.

6. **Under coexistence, a reply from the phone silences the bot.**
   - When reception answers from the phone, Meta sends a `smb_message_echoes` event. That conversation goes to human
     control so the bot never talks over a person. Its exact state and how the panel shows it are designed with
     increment 2.
   - The chat history Meta syncs at onboarding (180 days) is not imported at first.

7. **The bot is enabled per number, gradually.** The steps are a list of patient phones, then opening hours, then
   everyone. While the bot is off for a patient, the message is stored, the bot does not answer, and reception answers
   from the phone. This works only with coexistence, and it is what makes the first production rollout safe
   (principle 3).

8. **Numbers per environment.**
   - **Staging only has numbers we own**, two of them however many laboratories there are. Each number has a role,
     not an owner: what stays with a laboratory in staging is its data, and a number is lent to it.

     | Staging number | Role |
     |---|---|
     | A: Mariano's prepaid chip | **Laboratory under test.** Lent to the laboratory being onboarded, today the first one. Anyone can write to it. In increment 3 it is deregistered, installed in the WhatsApp Business app on a spare phone and onboarded again through coexistence; that phone plays reception, so staging mirrors production. |
     | B: Meta's free test number | **Development sandbox**, always `labdemo`. It only messages 5 verified phones. Staging left it for the chip on 2026-09-17 and the reason was not recorded (the Argentine `9` had been fixed earlier, ADR 0004), so increment 1 starts by checking a send and a receive on it; if it fails, `labdemo` gets no number. |

   - **Every laboratory keeps a staging tenant** with the same slug as in production: sedes pointing at `mock-labwin`,
     catalog, coverage, synonyms, and its panel with its operators. Tenants without a number are still tested through
     the panel, golden and `order_eval`.
   - **Onboarding a further laboratory in staging:**
     1. Create its tenant and load its data.
     2. Move number A to it in `tenants.staging.json` and push.
     3. Its staff and Mariano test it over WhatsApp.
     4. Once it is in production on its own number, A is free for the next one.
   - **Two laboratories under test at once** (rare): one more chip per laboratory, or a staging-only `/lab <slug>`
     command so all share A. That command is only worth building if this happens often.
   - **Production only has the laboratories' own numbers.** Our chips never go to production, and a laboratory's real
     number never goes to staging, which runs `DRY_RUN=false` and would answer real patients.
   - The shared slug means the data scripts (`seed_practices`, `import_coverage`, `seed_practice_aliases`) run
     unchanged in both environments. In production a new laboratory starts with the bot enabled for Mariano's phone only.
   - A prepaid chip stays topped up: a recycled chip hands someone else a number wired to staging.

## Order of work

| # | What | Kind |
|---|---|---|
| 0 | This ADR | Doc |
| 1 | Number entity; conversations keyed by (laboratory, number, patient); replies from the conversation's number; the first laboratory (`dralorenzatti`) added to `tenants.staging.json` with the chip; `labdemo` on the Meta test number; `scripts.create_admin` for a new tenant's first admin. Built 2026-10-20 | Code, migration |
| — | Business verification and Tech Provider App Review on the production app | Mariano, in parallel |
| 2 | `smb_message_echoes` → human control; gradual enablement per number | Code + ADR |
| 3 | Embedded Signup v4 (hosted or in the panel) and per-laboratory token storage; the chip re-onboarded through coexistence in staging | Code + ops |
| 4 | The first laboratory's real number onboarded to production | Ops |

## Open points

- Whether LAC, in development mode and before App Review, can run Embedded Signup with coexistence on our own chip.
  If it cannot, the coexistence test waits for the review, or runs on the production app with a test tenant and
  `DRY_RUN=true`.
- Whether a number deregistered from the Cloud API can go back to the WhatsApp Business app at once.
- Whether coexistence is available in Argentina. Meta's pages do not list countries. Third-party providers list the
  countries excluded at the May 2025 launch (EU/EEA, UK, Australia, Japan, South Korea, Nigeria, the Philippines,
  South Africa, Turkey, Russia), and Argentina is not among them. Meta's changelog later added most of those
  (2025-10-23). The Embedded Signup flow is the confirmation.
- Whether Hosted Embedded Signup supports coexistence.

## Consequences

- The «per-tenant providers before a second laboratory» blocker becomes this track (roadmap «WhatsApp numbers per
  laboratory»).
- Sending, media download, read receipts and reactions take the conversation's number and token instead of the global
  provider's.
- The README's WhatsApp setup section is rewritten with increment 1, when the staging numbers change.
- The production shell still holds Meta's test number (ADR 0015). Its WhatsApp variables are replaced when the
  production app is wired.

Sources: Meta for Developers — [Become a Tech Provider](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/get-started-for-tech-providers),
[Embedded Signup](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/overview/),
[Onboard WhatsApp Business app users](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-business-app-users/),
[Hosted Embedded Signup](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/hosted-es.md)
(read 2026-10-19).

**Amended by ADR 0109 (2026-12-16):** staging sedes no longer point at `mock-labwin` (removed with the LabWin API); a
staging tenant carries only its sedes' name, address and hours.
