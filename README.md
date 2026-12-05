# MEHR AI STUDIO

An extensible AI production studio built around reusable workflows, project memory, quality checks, and provider-independent model adapters.

> Status: early development. The repository is the source of truth. Features are considered complete only after automated tests and integration checks pass.

## Product direction
- Store explicit project and brand context in a local database.
- Convert briefs into structured content plans and production prompts.
- Assess output against configurable structural quality criteria.
- Record human feedback to improve workflow decisions.
- Connect compatible AI providers through replaceable adapters.
- Expose capabilities through an MCP server.

Feedback storage is **not** model training. The system does not silently train or fine-tune a model.

## Current foundation — 0.4.1
- Modular Python package and environment-based configuration.
- Persistent SQLite storage for project context and human feedback.
- OpenAI-compatible chat-completions adapter with response validation.
- MCP tools for status, memory, content planning, quality review, generation, and workflow orchestration.
- Automated tests, lint checks, and package-build verification in GitHub Actions.

## Requirements
- Python 3.11+
- Install development dependencies: `pip install -e ".[dev]"`
- For a normal local installation: `pip install .`

## Local development
```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest -q
python -m build
```

Run the MCP server with `python -m mehr_ai_studio` or the installed `mehr-ai-studio` command. It uses stdio by default.

### Experimental Native DWG intake

The local MCP server exposes `analyze_dwg_drawing(file_path)` for a read-only
first-pass intake of a local `.dwg` file. It requires a separately installed
LibreDWG `dwgread` executable available on `PATH`, or an explicit
`MEHR_DWGREAD_BIN` environment variable pointing to that executable.
The wrapper validates the JSON envelope, records the source SHA-256, inventories
symbolic entity/object types, audits selected handle references, reports the
header's declared `$INSUNITS` value when recognized, and extracts a bounded
raw-geometry inventory for LINE, CIRCLE, ARC, POINT, and LWPOLYLINE records.
The receipt includes aggregate counts and at most five primitive previews.
Raw handles and entity-specific metadata are retained where present. LWPOLYLINE
vertices are retained even when bulge metadata is missing or has a different
count; such records are explicitly marked as partial and must not be used for
arc reconstruction until the vertex/bulge relationship is verified.

This is **not** a normalized geometry or quantity-takeoff engine. OCS/WCS,
block expansion, verified coordinate units, source-entity completeness, CAD
reconciliation, and BOQ remain unverified. Coordinates are labelled as
unverified source-serialized values; no measurements are calculated. Run the parser in an isolated OS account or sandbox
with resource limits before processing untrusted files. LibreDWG's GPL-3.0-or-later
license and beta status require a distribution review before bundling it.
See [DWG Native Intake v1](docs/DWG-NATIVE-INTAKE-V1.md) for the runtime contract
and acceptance gates.

For installation from the tested GitHub Actions wheel artifact and local MCP setup, see [Local MVP Quick Start](docs/LOCAL-MVP-QUICKSTART.md).

Run the offline installation check with `python -m mehr_ai_studio.selfcheck`. It verifies SQLite write/read, content-brief creation, and structural assessment without an API key or network connection. A successful offline check does not claim that a live AI provider or hosted HTTP authentication has been tested.

### Approval-gated local execution (proposal)

An opt-in local task runner is available through `mehr-ai-studio-local-agent`. It exposes only fixed, reviewed tasks; it does not accept arbitrary shell commands, does not start a network listener, and requires an exact interactive confirmation for every run. It is intended for local development checks only. It does not yet provide remote ChatGPT-to-Windows connectivity; that requires a separately reviewed relay and authentication design. See [Local Execution Agent Security](docs/LOCAL-EXECUTION-AGENT-SECURITY.md).

## AI provider configuration
Copy `.env.example` to `.env`, then set:
- `AI_BASE_URL`: provider API base URL, normally ending in `/v1`.
- `AI_API_KEY`: provider secret key.
- `AI_MODEL`: model identifier supported by that provider.
- `AI_TIMEOUT_SECONDS`: request timeout in seconds.

The adapter appends `/chat/completions` unless the supplied base URL already ends with that path. Provider compatibility must be verified against the selected service. Never commit `.env`, API keys, access tokens, database files, or private user data.

## Security and limitations

Authentication architecture decision: [ADR-0001 — Authentication boundary for multi-user MCP deployment](docs/adr/0001-authentication-boundary.md). The current release remains local single-user stdio; hosted multi-user operation is blocked until the implementation gates in that ADR are completed and tested. A fail-closed identity resolver requires a non-empty verified token subject and maps the SDK-verified token's trusted `tenant_id` claim to a tenant (`src/mehr_ai_studio/auth_context.py`). An opt-in authenticated server factory (`src/mehr_ai_studio/authenticated_server.py`) now accepts an injected SDK `TokenVerifier` and `AuthSettings`, requires HTTPS issuer/resource URLs and at least one required scope, and binds memory, feedback, and workflow operations to the request's verified tenant. It builds a server but does not start or expose a network listener. A standards-based RS256 OIDC/JWT verifier is implemented in `src/mehr_ai_studio/oidc.py`: it resolves signing keys from the configured HTTPS JWKS endpoint, validates signature, exact issuer, audience, expiry, issued-at/not-before, subject, client identity, required scopes, finite timestamps, and a bounded token lifetime (maximum 24 hours). The tenant claim name is configurable and normalized into the trusted `tenant_id` request claim after validation. `build_oidc_authenticated_server_from_env()` wires it to environment configuration. The local `stdio` server remains the only default entry point; OIDC HTTP hosting is opt-in and requires real issuer values and an account system that issues the `tenant_id` claim. The MCP SDK minimum is pinned to 1.27.2 because that release line provides the `AccessToken.claims` field used by the resolver.
- Secrets are read from environment variables and are never intentionally included in error messages.
- Project memory is stored in local SQLite by default; it is not encrypted at rest by this application.
- The default MCP entry point remains a local, single-user stdio process. The opt-in authenticated factory is separate and is not activated by default.
- `StudioStore` supports tenant-scoped records, but its `tenant_id` argument is only a data-partitioning parameter. Only the opt-in authenticated factory supplies it from the verified request context.
- Do not deploy the opt-in factory until a real provider-specific verifier has been implemented and tested against the selected issuer, including signature/introspection, issuer, audience/resource, expiry, scopes, and stable tenant mapping. Actual HTTP transport tests, TLS, secret management, logging redaction, rate limiting, and deployment hardening remain mandatory.
- No automatic publication, payments, or irreversible external actions are performed.
- Content assessment is structural only; it does not verify factual accuracy, originality, or legal compliance.
- Feedback is analytics data, not model training.
- Sending a prompt to a configured external provider transmits that prompt and any included context to that provider. Do not include confidential data unless the provider and data handling are approved.

## Competitive research

A source-informed review of ten leading AI workflow, agent, memory, and MCP projects is available in [Competitive Architecture Review — 2026-11-22](docs/competitive-analysis-2026-11-22.md). It records inspected upstream files, license constraints, reusable patterns, current MEHR gaps, and the recommended implementation sequence.

## Roadmap
- [x] Repository and modular package
- [x] SQLite memory and feedback store
- [x] Optional AI provider adapter
- [x] MCP tools and content workflow
- [x] Unit and workflow tests
- [x] CI lint, test, and package-build checks
- [ ] Live provider integration test with a real configured provider
- [x] OIDC/JWT verifier implementation and cryptographic claim tests
- [ ] Configure a real issuer, provision tenant claims/scopes, and test with live-issued tokens
- [ ] Deployment, authentication, monitoring, and operational hardening
- [ ] Public release review and installation validation

## License
No open-source license has been selected. All rights remain with the project owner unless a license is added.


### Provider retry policy

The OpenAI-compatible adapter retries transient transport failures and HTTP `408`, `409`, `425`, `429`, `500`, `502`, `503`, and `504` responses. Retries are bounded and use exponential backoff. Configure `AI_MAX_ATTEMPTS` (1–5, default 3) and `AI_RETRY_BACKOFF_SECONDS` (0–10 seconds, default 0.5). Permanent client errors and malformed provider responses are not retried. Provider response bodies and API credentials are not included in raised error messages.

Each content workflow run records the content prompt version (`content-v1`) and configured/actual model identifier in its persisted run snapshot. Increment the prompt version when changing the production prompt template so historical runs remain attributable.


### Audit an existing real LibreDWG JSON export

If a DWG has already been exported with LibreDWG, audit that exact JSON file
without running the parser again:

```powershell
mehr-ai-studio-dwg-json-audit "C:\path\to\drawing.json" --output ".\dwg-audit-report.json"
```

The report includes the source SHA-256, structural and handle inventories,
primitive extraction counts, observed field shapes, LWPOLYLINE bulge-count
status, and a bounded preview. The input is read-only and limited to 100 MiB.
This command does not normalize coordinates or calculate engineering quantities.


On Windows, run the included PowerShell wrapper from the repository root:

```powershell
.\scripts\audit-real-dwg-json.ps1
```

It defaults to the previously exported
`C:\MEHR-DWG-AI-PREVIEW\1401-04-09.json` and writes a sibling
`1401-04-09.json.audit.json` report. Override the paths when needed:

```powershell
.\scripts\audit-real-dwg-json.ps1 -JsonPath "D:\Drawings\sample.json" -OutputPath "D:\Drawings\sample.audit.json"
```
