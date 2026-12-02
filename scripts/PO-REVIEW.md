# Independent product-owner review — procedure

Shared by both launcher skills: `codex-po-gate` (Codex preferred, the owner's default) and
`po-review-claude` (Claude preferred). The runner is `scripts/po-review.py` in the memory repo (`claude-memory/scripts/`; adjust the path to yours).

The reviewer **reads the code itself**: one read-only call per repository, a 2 KB prompt, about
2 minutes. An earlier design pasted the diff, nearby code and an invariant audit into several
parallel prompts (150–270 KB a round); it timed out on large parts, re-sent the whole branch every
round and, judging older bugs as blockers, often never converged.

## When

- **Larger changes** (a new feature, multi-file or multi-repo, design-facing) need the review before
  they are declared done, after the owner has confirmed the plan.
- **Small scoped fixes skip it:** lint and tests green are enough.
- A review bot on the pull request (e.g. Codex on GitHub), if you have one, is a free second pair of
  eyes; answer its comments like a finding.

## How

1. Write a brief, at most 2,000 characters: what was asked, the approved plan in a few lines, what was
   built, the owner's decisions the reviewer must respect, and the tests actually run with their
   counts. Keep it outside the reviewed repositories (the scratchpad).
2. Run, from the workspace root:

   ```bash
   python3 claude-memory/scripts/po-review.py --brief "$BRIEF" \
       --repos backend-php[,logged-app,…] --base main --session <task-id> --reviewer codex
   ```

   - `--base`: the branch the change is compared with (your integration branch; for a stacked
     branch, the branch below it). Uncommitted changes are included automatically.
   - `--session`: one stable id per change. It counts rounds and remembers the HEAD each repository
     was reviewed at.
   - `--reviewer codex|claude`; `--fallback off` only when the owner asks for one reviewer alone.
   - `--timeout` (default 180 s, at most 600) and `--effort low|medium|high` (default medium).
3. Per repository, in parallel, the reviewer runs read-only:
   - Codex: `codex exec -s read-only`;
   - Claude: `claude -p` with read and git tools only.

   It gets the brief, the commit range and the severity rules, opens what it needs, runs no tests and
   writes nothing. Its answer has a fixed JSON shape: verdict, summary, findings. It falls back once
   to the other reviewer on a quota, login or missing-CLI error, never on a real verdict, a bad answer
   or a timeout.

## Severity and what to do

| Finding | Meaning | Action |
|---|---|---|
| P1, `pre_existing: false` | the change introduces or worsens a wrong result, data loss or a security hole | **FAIL**: fix, then a fix round |
| P1, `pre_existing: true` | the same, already there before the change | fix it in its own commit, then a fix round: an older bug found is still a bug to fix |
| P2 | wrong only on rare input, or a guarantee broken without visible harm | fix if trivial; otherwise record it as a follow-up in the plan step's README |
| P3 | a missing test or a documentation gap | as P2 |

After any finding, look for the same mistake at its sibling sites and fix those too.

Exit codes: 0 PASS · 1 FAIL (or no valid answer) · 4 PASS, but older P1s to fix · 3 round cap reached ·
124 a reviewer ran out of time · 2 bad invocation.

## Rounds

- **Round 1** reviews `<base>...HEAD` plus uncommitted changes.
- **Each later round** of the same session reviews only what changed since the HEAD the previous round
  saw (stored per repository), so a fix round never re-reads the branch. Its brief lists the previous
  findings and how each was fixed, so the reviewer can confirm them.
- **At most three rounds per session.** After the third, the runner refuses: each unresolved P1 goes to
  the owner as a "For you to decide" item (issue → why → choices). A new session needs the owner's OK
  and carries the open findings in its brief.
- Logs: `scripts/logs/<time>-<session>-r<round>/` (keep `scripts/logs/.gitignore`) (prompt, full reviewer output, `results.json`).
  In the report to the owner, never link them: a finding that needs the owner becomes a decision.

## Measured (first real use, a 2,000-line PHP change)

- Round 1: 127 s, one call, a 2.4 KB prompt, about 104k tokens (the reviewer reading the code
  included). 3 P1 + 4 P2, all real.
- Round 2 (the fixes plus a 105-file refactor): 146 s, PASS. It confirmed each fix and found one
  older P1 (a sibling of a fix) and one P2.

## Requirements

Python 3.9+ (standard library only), and `codex` and/or `claude` on `PATH`. Check the runner with
`python3 -m unittest discover -s scripts/tests` (fake CLIs, no model calls).
