---
name: po-review-codex
description: Run the independent product-owner / code-quality review before declaring a larger change complete, with Codex as reviewer (read-only, it reads the code itself; one call per repository, about 2 minutes), falling back once to Claude on quota, auth failure or missing CLI. Fix rounds review only the delta; three-round cap. Skip it for small scoped fixes.
---

# Product-owner review — Codex preferred

Run the independent product-owner / code-quality review with **Codex** as the preferred
reviewer. The procedure — when, the ≤2,000-character brief, severity and what to do with each
finding (older P1s get fixed too), rounds and the cap — is in
`claude-memory/scripts/PO-REVIEW.md` (adjust the path to your memory repo). Read it in full
first and follow it, passing `--reviewer codex`.

If Codex is out of quota, not logged in or not installed, the runner falls back once to
Claude; say which reviewer produced the verdict in the report. Add `--fallback off` only when
the user asks for Codex alone.
