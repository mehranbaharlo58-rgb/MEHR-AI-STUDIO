# MEHR Construction MVP — Pilot and Release Runbook

## 1. Product and target customer

Initial offer: a Persian-first construction office assistant with two text-first workflows:
- Daily site report and construction correspondence.
- Project-document text review.

Reachable beachhead: small and medium contractors, site supervisors, and technical-office staff in Iran. In parallel, validate demand with Persian-speaking contractors and technical offices outside Iran. The product is not country-specific, but payment, privacy, and contracting must be checked separately for each market.

## 2. First customer validation

Do not buy ads or scale infrastructure before direct validation.

Interview five prospective users. Ask:
1. How do you currently prepare daily reports and project correspondence?
2. How many reports or document reviews do you prepare in a normal week?
3. Which part takes the most time or causes rework?
4. What format must the employer/consultant receive?
5. What errors or omissions are most costly?
6. Would you pay for a pilot that saves measurable time? What budget owner approves it?

Collect up to ten anonymized examples only with explicit permission. Remove personal data, project-sensitive details, signatures, phone numbers, coordinates and commercially confidential information.

Pilot protocol:
- Each participant submits three representative tasks.
- Compare their normal workflow with MEHR.
- A responsible engineer reviews every output before it is sent externally.
- Record completion time, edit time, factual errors, omitted facts, user acceptance and repeat intent.
- Offer a paid pilot to at least three qualified prospects. Do not count verbal interest as revenue.

## 3. Pricing and unit economics

Use a limited paid pilot or prepaid task credits. Do not offer unlimited generation.

For every workflow, record:
- provider and model;
- input/output tokens or provider usage units;
- API cost per task;
- retry rate and failed-task cost;
- human support/review time;
- payment and settlement fees;
- gross margin after variable costs.

Minimum price floor:

price per task >= (AI cost + variable infrastructure + payment/settlement fees + support cost) / (1 - target gross-margin rate).

Set the target margin only after measuring real task costs. Keep a hard usage cap per customer and an explicit retry policy.

Do not enable online payments until a lawful, operational collection and settlement route is verified for the relevant customer market. For the first pilot, use a manually agreed invoice/payment method that is lawful and verifiable.

## 4. Security and public multi-user release gate

The current Cloudflare Worker is protected by one shared owner token. It is suitable only for controlled owner testing; it is not acceptable as authentication for unrelated public customers.

Before public multi-user access:
- implement verified user identity and tenant isolation;
- use per-user/per-tenant quotas and abuse protection;
- implement rate limiting with a durable backend (not in-memory Worker state);
- store secrets only in Cloudflare secrets, never browser localStorage or source;
- remove shared owner-token distribution to customers;
- define retention, deletion, backup, incident and support procedures;
- inspect Worker observability settings and verify exactly which request/response fields are captured; the connected account currently reports persistent invocation logs enabled, so do not submit real customer or confidential project data until log contents, access controls and retention are verified or logging is safely minimized;
- publish a privacy notice and terms appropriate to each market;
- test cross-tenant access denial, expired/invalid tokens, quota exhaustion, request size, prompt abuse and provider outage;
- verify Cloudflare configuration, allowed origins, secret presence and deployment rollback.

The repository has an OIDC/JWT foundation for its separate Python/MCP architecture, but that is not automatically a secure authentication layer for this Cloudflare Worker. Do not claim it protects the Worker unless an actual verified integration and deployment test exist.

## 5. Technical QA before a paid pilot

- Run GitHub Actions for Python tests, Worker tests, lint, and package build.
- Verify inline browser script parses.
- Verify Persian is default and RTL.
- Verify only the two supported workflows are visible.
- Verify no file upload is advertised until file bytes are safely uploaded, parsed, size-limited, and tested.
- Verify the live Worker rejects unauthorized requests and unapproved origins.
- Run a live provider request with a non-sensitive test prompt and record model, latency, output and usage.
- Verify provider errors and quota errors are shown without leaking secrets.
- Manually test on Android Chrome and desktop browsers.
- Check every sample output against its source notes; record any fabricated fact as a release-blocking defect.

## 6. Expansion gate

Do not start quantity takeoff, English localization, DWG parsing, image/video/audio generation, or live camera features until:
- at least three paid pilot customers have completed real tasks;
- at least two customers repeat usage in a second week or month;
- measured time saved is positive and accepted by users;
- no unresolved critical factuality or security defect remains;
- measured gross margin is positive after support and settlement costs.

After the gate:
1. add English UI and language tests;
2. add a deterministic quantity-takeoff worksheet workflow with auditable formulas;
3. only then assess PDF/DOCX/XLSX ingestion;
4. defer DWG until a separate parser and geometry validation project is scoped.

## Current verified blockers

- The Worker currently uses one owner token and does not provide customer accounts or tenant isolation. The UI stores this token in browser `sessionStorage`; this limits persistence to the browser session but does not create per-customer identity or authorization. The token must remain owner-only.
- File selection in the UI is not file upload or content extraction; it must remain hidden.
- Direct Cloudflare API inspection of the deployed Worker settings confirms: observability is enabled; logs are enabled with 100% head sampling, persistent storage enabled, and invocation logs enabled. Traces are enabled and persisted with 10% head sampling. Query-string redaction is disabled.
- A seven-day telemetry query returned seven invocation events, including two `POST /api/generate` calls: one HTTP 200 and one HTTP 502. The event records exposed request metadata including client IP, country/city/region, request URL/path, origin, referer, user-agent, and request-header names. The Authorization header value appeared masked in the returned event. This query did not establish whether request/response bodies or application-level prompt content are retained elsewhere.
- Cloudflare's current Workers Logs documentation states retention is plan-dependent: up to 3 days on Workers Free and up to 7 days on Workers Paid (maximum 7 days). The account's actual plan-specific retention and the complete set of people/roles able to access stored events were not established by the account API query. Do not send customer or confidential project data until account access/retention are verified and unnecessary personal/request metadata is minimized.
- A live provider test and browser/device test are not yet evidenced. The HTTP 200 event is not proof that a valid model answer was returned; the HTTP 502 event confirms a failed generation request occurred.
- Customer interviews, sample collection, paid pilot conversion, payment route and per-task unit economics require real-world evidence.
- The PR remains a draft until CI and review are complete. Do not merge or publish the branch solely because it builds.
