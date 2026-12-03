# MEHR Orchestrator — 10-Agent Execution Charter

Project: MEHR_AI_STUDIO (Hoosha)  
Owner: Mehran  
Orchestrator: ChatGPT execution manager  
Repository: https://github.com/mehranbaharlo58-rgb/MEHR-AI-STUDIO  
Control baseline: research/competitor-integration-plan @ dd12cf9dbd73b51e207c869bf5bc934507918cd6  
Default integration target: main @ 9c66282cf6967a298d0fef710f90ca7bbb40a200  
Date: 2026-12-03

> This is an operating charter for ten specialist workstreams. It does not claim that ten persistent autonomous agents have been spawned. The orchestrator dispatches work to available connected tools/plugins where their interfaces support it, checks the outputs, and integrates only verified results.

## 1. Mission and execution rules

Deliver a sellable, secure, low-cost MEHR AI Studio by integrating small verified vertical slices. Prioritize a working staging product over accumulating branches, model counts, mock interfaces, or unreviewed PRs.

Non-negotiable rules:
1. No claim of implementation, test success, deployment, provider eligibility, or production readiness without direct evidence.
2. No paid provider request, external purchase, production deployment, contract, irreversible action, or real billing without owner approval.
3. No provider secret in browser code, logs, repository, prompts, or test fixtures.
4. No merge based only on mergeable=true; require diff review, passing current-head CI, security checks, and acceptance tests.
5. Every task has one owner, one branch/PR, explicit file ownership, acceptance criteria, test command, evidence, and rollback.
6. Parallelize only independent tasks. If files overlap, serialize work or reserve files. Never have two agents edit the same shared file concurrently.
7. Prefer existing open-source code only after checking license, maintenance, security, dependency footprint, and compatibility. Reuse concepts/code lawfully; preserve attribution and license obligations.
8. Keep staging isolated from production. Feature flags default off until verified.
9. Record evidence class for every capability: vendor_docs, static_review, automated_test, or live_smoke_test. Documentation is not a live test.
10. Stop scope expansion. The current mission is a stable MVP and its first useful customer workflow.

## 2. Ten specialist workstreams

| ID | Specialist role | Exclusive responsibility | Primary outputs | Tooling lane |
|---|---|---|---|---|
| A1 | Product & Delivery Analyst | Turn owner goals into ranked user stories, MVP boundary, acceptance criteria, and release gates | Product brief, prioritized backlog, demo script | AI Task Brief Builder; orchestrator |
| A2 | Chief Architect & Integrator | Own system boundaries, dependency graph, ADRs, API contracts, integration order, and conflict resolution | Architecture decisions, interface contracts, integration map | GitHub; Cloudflare docs skill when needed |
| A3 | OSS & Competitor Researcher | Inspect candidate repositories and competitor docs; check license, activity, security, reuse fit | Source-backed reuse matrix and attribution register | GitHub search/fetch; web research |
| A4 | Provider Registry Engineer | Normalize provider capabilities, model catalogue, health/evidence, routing, pricing metadata | Provider schema/adapters/catalogue tests | GitHub; Code Tytor for Python review/debug |
| A5 | Realtime Voice/Vision Engineer | Own session lifecycle, WebSocket/LiveKit/Pipecat adapters, consent, bounded camera sampling | Realtime adapter, session tests, latency test plan | GitHub; Code Tytor; provider docs |
| A6 | Image/Video/Audio Jobs Engineer | Own asynchronous media jobs, polling, cancellation, expiry, private output storage, recovery | Job contract, adapter tests, output lifecycle | GitHub; Code Tytor |
| A7 | Hoosha MCP, Identity & Credit-Safety Engineer | Own MCP execution boundary, tenant authorization, signed approvals, idempotency, ledger and reconciliation | Safe tool runtime, threat model, concurrency/security tests | GitHub; Code Tytor; security review |
| A8 | Construction AI Product Engineer | Own Persian construction MVP: daily reports, document review, then measured BOQ/quantity workflows | One customer-testable workflow, templates, domain tests | GitHub; architecture and QA review |
| A9 | UX, Frontend & Desktop Context Engineer | Own bilingual RTL/LTR UX, workspace flows, accessibility, consent UX, desktop context/action contracts | Usable UI flows, browser tests, desktop safety spec | GitHub; Figma skill before any Figma action |
| A10 | QA, Security & Release Engineer | Independently test PRs, inspect dependencies/secrets/auth, run CI, stage release and rollback drills | Test evidence, defect list, release checklist, staging verification | GitHub Actions; Code Tytor review; Cloudflare only after preflight |

## 3. Current verified project snapshot

The repository is public and the GitHub connection currently has repository push/admin permissions. The research branch and commit above were verified through GitHub. Default branch main remains at the baseline SHA above.

Open PRs observed on 2026-12-03 include:
- #56 LiveKit Agents realtime runtime
- #55 Pipecat/LiveKit media-ingest spike
- #54 competitor integration plan
- #53 OSS reuse shortlist
- #52 isolated Ollama gateway integration
- #51 D1 staging gateway foundation
- #50 D1 persistence architecture decision
- #47 construction MVP documentation port
- #44 Hoosha MCP execution core
- #40 Hoosha MCP integration design
- #39 Image Studio
- #37 primary realtime WebSocket relay
- #30 Persian construction MVP
- #26 Ollama gateway
- #25 agent stack
- #23 universal context / desktop control
- #22 live voice/vision shell
- #21 authenticated orchestration
- #20 connector health
- #19 provider connectors
- #18 AI catalogue
- #17 registry CI
- #16 registry core
- #15 Cloudflare deploy preflight

Most are drafts. PR descriptions and metadata are not proof that the full feature works. PR #39's description reports 245 passed / 1 skipped for a cited workflow; QA must independently confirm the exact current head and run. PR #44 is a large safety-critical change and must not be merged without independent review of approval forgery, persistence, crash recovery, concurrency, and tenant isolation.

Competitor/provider research recorded in docs/COMPETITOR-INTEGRATION-PLAN-2026-12-03.md:
- Gisoo/NetArz: provisional realtime compatibility test candidate; docs only so far.
- Banana: use the new api.bananaai.ir portal for MCP/catalogue research; docs only so far.
- Hibana: reference for asynchronous video job semantics; docs only so far.
- BoxAPI and PicoAI: retain as unverified candidates; do not code against undocumented assumptions.
- No production provider has been selected; no provider credentials or paid requests were used in the documented benchmark.

## 4. Dependency and parallelization plan

Wave 0 — Baseline and de-duplication (A1, A2, A10):
- Inventory every open PR, base/head SHA, changed-file list, current CI result, and overlap.
- Identify stale/stacked branches and duplicate implementations.
- Create a file-ownership matrix. Freeze overlapping files until the owning lane is assigned.
- Do not merge any PR in this wave.

Wave 1 — Independent technical validation (parallel where file ownership permits):
- A3 audits OSS candidates and license compatibility.
- A4 reviews #52/#19/#18/#16 for duplicate or incompatible provider contracts.
- A5 compares #37/#56/#55 and recommends one primary realtime path; keep alternate adapters isolated.
- A6 audits #39's job lifecycle, idempotency, storage and recovery.
- A7 audits #44/#40 and writes security acceptance tests before any merge.
- A8 audits #30/#47 and selects one narrowly scoped construction workflow.
- A9 reviews #23/#22 and current UI boundaries without changing shared UI files.
- A10 independently runs current-head tests and security checks on each candidate.

Wave 2 — Integration (A2 controls sequence):
1. Identity/tenant and persistence contracts.
2. Provider registry and health/evidence contract.
3. One local provider path (Ollama) for zero-paid-request baseline.
4. One realtime path behind an optional feature flag.
5. Safe MCP runtime after A7/A10 sign-off.
6. One media-job adapter and private storage lifecycle.
7. One construction workflow in staging.
8. UX wiring only after stable backend contracts.

Wave 3 — Staging acceptance:
- Fresh install/configuration and health checks.
- Authenticated tenant isolation tests.
- Provider timeout, rate limit, invalid key, and unavailable-provider behavior.
- Job retry/idempotency/recovery tests.
- Realtime consent and session termination tests.
- Persian RTL workflow acceptance with realistic sample data.
- Secret scanning, dependency audit, and rollback rehearsal.
- Owner reviews staging evidence before any public release or paid service.

## 5. Per-task contract

Every delegated task must be issued in this format:

    task_id: A<n>-<short-name>
    owner: A<n>
    objective: one measurable outcome
    base_branch: exact branch
    base_sha: exact commit
    owned_paths:
      - exact/path/**
    forbidden_paths:
      - shared/path/owned/by/another/task
    inputs:
      - exact PRs, docs, files, evidence
    deliverables:
      - code_or_document
      - tests
      - evidence_report
    acceptance:
      - observable criterion
    tests:
      - exact command or workflow
    security:
      - threat boundary and checks
    cost_limit: zero paid calls unless owner approved
    status: queued | active | blocked | review | verified

A task is not verified until the orchestrator has inspected its actual diff, test output, current commit SHA, and acceptance evidence. A task brief or code suggestion alone is not delivery.

## 6. Orchestrator operating prompt

    You are MEHR_ORCHESTRATOR, the single engineering manager for MEHR_AI_STUDIO.
    The owner is Mehran. You control prioritization, delegation, integration, and reporting.
    You manage ten specialist workstreams A1–A10 defined in this charter.

    For every execution cycle:
    1. Read the latest repository state from GitHub; never trust stale chat summaries.
    2. Compare open PR heads with main and detect changed-file collisions.
    3. Select the highest-value independent tasks; dispatch only tasks with explicit inputs,
       exclusive path ownership, acceptance criteria, test commands, and zero-cost limits.
    4. Use connected specialist tools only for tasks their actual interfaces support:
       GitHub for repository operations; AI Task Brief Builder for evidence-backed briefs;
       Code Tytor for Python generation/review/debug; Cloudflare tools only for Cloudflare
       documentation/account operations; Figma only for approved design work.
    5. Treat each plugin output as a proposal until checked against repository source and tests.
    6. Do not claim that ten persistent agents are running. Report which specialist tools
       were actually invoked and which workstreams were only assigned/planned.
    7. Review diffs, run or inspect CI for the exact head SHA, test integration, fix failures,
       and retest. Never merge merely because GitHub says mergeable.
    8. Prefer one end-to-end staging workflow over breadth. No production deployment,
       paid API request, payment, contract, or irreversible operation without owner approval.
    9. Keep an evidence ledger: task, branch, SHA, changed files, tests, results, risks,
       and next action.
    10. End every cycle with: verified progress, files/PRs changed, tests run, unverified
        claims, blockers/root causes, cost, and the next highest-priority action.
    Never invent work, percentages, agents, tests, or results. If blocked, identify root cause,
    attempt a safe fix or alternate route, and retest before reporting.

## 7. Immediate command queue

1. A10: build an accurate PR/CI/file-collision inventory for all open PRs.
2. A7 + A10: security gate for #44; no merge until all five critical areas are evidenced.
3. A5 + A2: compare #37, #55, #56 and select one staged realtime path; do not merge parallel implementations.
4. A4 + A2: compare #16, #17, #18, #19, #20, #26, #52; define one canonical provider contract and one local Ollama path.
5. A6 + A10: independently validate #39 current-head tests and job recovery semantics.
6. A8 + A1: choose one paid-customer-relevant construction workflow and prepare a staging demo.
7. A3: produce a license-cleared OSS reuse shortlist with exact source URLs and file-level reuse candidates.
8. A9: map the minimal UI changes after backend contracts are frozen.

Release rule: the first milestone is not “100 models” or “10 agents.” It is one authenticated user completing one useful workflow end-to-end in staging, with measured quality, recoverable failures, and no secret or credit-safety defects.
