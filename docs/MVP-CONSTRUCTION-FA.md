# MEHR Construction MVP — Persian-first

Status: implementation brief for the first sellable release.
Branch: mvp/construction-docs-fa

## Product decision

Launch a narrow, Persian-first construction office assistant for Iran and international Persian-speaking contractors. Keep the architecture and copy ready for an English interface later, but do not delay the first release for full localization.

### MVP module A — Site report and construction correspondence

Inputs:
- Plain-text site notes supplied by the user.
- Optional structured fields: project, date, location, weather, workforce, equipment, activities, delays, safety observations, instructions and pending actions.

Outputs:
- Daily site report with clearly separated facts, missing fields and AI-generated wording.
- Meeting minutes / action list.
- Formal project letter draft.

Rules:
- Never invent quantities, dates, people, approvals, site events or measurements.
- Mark absent information as «ثبت نشده» or ask for it.
- Label output as a draft requiring engineer review.
- Keep original user notes available alongside the generated report.

### MVP module B — Project document assistant (text-first)

Inputs:
- User-pasted text in the first release.
- File upload and extraction are a later gated increment, not a feature claim until PDF/DOCX/XLSX parsing and tests exist.

Outputs:
- Executive summary.
- Key obligations, dates, quantities and named parties extracted verbatim where possible.
- Risks, ambiguities and missing information.
- Questions to send to the employer / consultant / contractor.

Rules:
- Cite page/section/row only when the source provides reliable locations.
- Distinguish source facts from model interpretation.
- Do not provide legal certification or replace professional review.

## Explicitly out of MVP

- DWG parsing, image/video/audio generation, live camera, autonomous agents.
- Full project ERP, payroll, accounting, BOQ automation and automatic payment.
- Public multi-tenant access until real identity, tenant isolation, quotas, abuse controls and data retention are implemented and tested.
- Unlimited free usage or claims of guaranteed engineering accuracy.

## Initial customer and market

Primary beachhead: small and medium contractors, site supervisors and technical offices that prepare daily reports and project correspondence.
Markets: Iran first for reachable validation; international Persian-speaking customers in parallel through direct outreach. English UI is a follow-up after the Persian workflow has paying-user evidence.

Do not assume a payment processor or payout route is available. Start with manually invoiced pilot customers and verify each market's lawful payment and settlement route before enabling online checkout.

## Commercial validation

Before expanding scope:
1. Interview 5 reachable site supervisors / technical-office staff.
2. Collect 10 anonymized real examples of site notes and project documents with permission.
3. Produce 3 sample outputs per workflow and have a practicing engineer review them.
4. Offer a paid pilot to at least 3 prospects; record acceptance, objections, time saved and willingness to pay.
5. Track model/API cost per completed task and gross margin. Do not promise unlimited use.

## MVP acceptance criteria

- Persian is the default language and layout is RTL on first load.
- Two visible primary workflows only: «گزارش و مکاتبات کارگاه» and «تحلیل اسناد پروژه».
- Each workflow has a guided input structure and a usable result view.
- User input and output are not silently discarded; errors are visible and retryable.
- Uploaded file names are not represented as processed file contents. File extraction remains disabled until implemented.
- AI output explicitly separates provided facts, inferred suggestions and missing data.
- Every generated engineering document includes a human-review warning.
- Automated tests cover validation, prompt construction, provider errors and output structure.
- No customer-facing production launch until authentication, tenant isolation, secret management, rate limits, privacy/retention and payment route are reviewed.

## Delivery sequence

1. Persian-first home screen and the two workflow entry points.
2. Deterministic input schemas and tested prompt builders for site reports and document analysis.
3. Connect existing provider adapter behind the current API; test live response separately from mock tests.
4. Add safe text extraction for supported document formats only after the text workflows work.
5. Pilot with real users; measure time saved, repeat usage, willingness to pay and cost per task.
6. Add English UI and quantity takeoff only after the first paid pilot evidence.

## Architecture constraints found during repository review

- Existing Cloudflare Worker currently exposes a single owner-token protected generation endpoint and Workers AI binding.
- Existing UI is a single static HTML page; the MVP branch initializes Persian/RTL and displays an explicit preview-mode status. Browser/device QA and a live authenticated provider request remain pending.
- File selection currently displays filenames only; file content is not uploaded or parsed.
- Existing Python/MCP package and the open M1 local Ollama gateway PR are separate foundations. The M1 PR is still Draft and its live Ollama test is explicitly unverified.
- Do not merge the local Ollama gateway or expose it publicly as a substitute for hosted customer authentication.

