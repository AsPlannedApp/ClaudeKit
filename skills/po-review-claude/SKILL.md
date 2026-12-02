---
name: po-review-claude
description: Run the independent product-owner / code-quality review before declaring a larger change complete, with a fresh headless Claude as reviewer (read and git tools only, it reads the code itself), falling back once to Codex on quota, auth failure or missing CLI. Same procedure as po-review-codex. Skip it for small scoped fixes.
---

# Product-owner review — Claude preferred

Run the independent product-owner / code-quality review with **Claude** as the preferred
reviewer. The procedure — when, the ≤2,000-character brief, severity and what to do with each
finding (older P1s get fixed too), rounds and the cap — is in
`claude-memory/scripts/PO-REVIEW.md` (adjust the path to your memory repo). Read it in full
first and follow it, passing `--reviewer claude`.

If Claude is out of quota, not logged in or not installed, the runner falls back once to
Codex; say which reviewer produced the verdict in the report. Add `--fallback off` only when
the user asks for Claude alone.
