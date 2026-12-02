# Repository integration and recovery policy

## Canonical branch model

- `main` is the only integration base and the only production-release source.
- Every task starts from the current `main` and uses one short-lived branch.
- Pull requests target `main`; feature branches must never be used as another feature branch's base.
- A feature branch contains one independently reviewable capability. Split unrelated work into separate PRs.
- Never force-push, rebase a shared branch, delete a recovery branch, or merge a large divergent PR as a shortcut.

## Required PR gates

1. Confirm the PR base is `main`.
2. Review changed files and the complete diff; investigate unexpected generated files, secrets, binaries, and unrelated changes.
3. Run the full required CI suite on the exact PR head SHA.
4. Require a clean mergeability result and no unresolved review/security findings.
5. Deploy to staging only after CI passes; run smoke and end-to-end checks there.
6. Promote to production only after explicit release approval and successful staging verification.

The existing `tests` workflow enforces the base-branch rule on every pull-request event. Keeping this check in a workflow already present on `main` ensures it runs before the guardrail change itself is merged. This is a CI guardrail; repository administrators should additionally enable branch protection/rulesets on `main` requiring pull requests and the relevant status checks.

## Recovery of legacy divergent branches

Legacy branches are immutable recovery sources until their contents have been audited. Do not merge a divergent branch wholesale. For each required capability:

1. Identify the exact source commit(s) and files.
2. Port the smallest coherent change onto a fresh branch from current `main`.
3. Preserve behavior with focused regression tests.
4. Compare the resulting diff against the source branch and review every omitted change.
5. Close or retarget obsolete PRs only after the replacement PR has passed CI and its scope is verified.

## Current legacy state (2026-12-02)

- `feat/mehr-live-session-contracts` is the head of PR #25, which targets `feat/mehr-live-voice-vision`, not `main`.
- Direct comparison of that head with `main` reports divergence (296 commits ahead, 10 behind). This count is Git history, not 296 independently useful product changes.
- `feat/mehr-live-voice-vision` is also divergent from `main` (57 ahead, 10 behind).
- PR #30 targets `main` and is a separate Persian construction-documents MVP. It must not be treated as containing or validating the Live Engineer stack.
- Preserve both legacy feature branches and PR #25 while a file-by-file capability inventory is performed. No forced merge or production deployment is authorized by this policy.

## Release truth

CI success proves only the checks actually executed at a specific commit. It does not prove provider credentials, identity-provider configuration, Android camera/microphone behavior, network reachability, model vision quality, production deployment, or paid customer readiness. Report each separately with evidence.
