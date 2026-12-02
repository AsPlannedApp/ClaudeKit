# 05 — The independent product-owner review

A second, independent reviewer reads the change as a product owner and code-quality gate before
I call larger work complete. **The reviewer is a fresh, read-only agent** started headless. It has
none of my implementation context, which is the point, and it **reads the code itself**: I hand it a
short brief and the commit range, never pasted diffs or context. Which agent runs it comes from the
skill the person picks: `/po-review-claude` (a headless Claude) or `/po-review-codex` (Codex).
Either one falls back once to the other when its provider is out of quota, not logged in or not
installed. The review log records which reviewer produced the verdict.

The runnable steps are in those skills and the procedure they share (`scripts/PO-REVIEW.md` in
the memory repo).

---

## When it runs: size-gated

| Change | Gate |
|---|---|
| **Small, scoped fix:** a targeted bug fix, one review comment, a one-file correction | Skip the review. Green lint/tests is enough. |
| **Larger:** a new feature, a multi-file implementation, a design-facing change | **Confirm the plan with the person first**, then implement, then run the review before reporting done. |

Never classify a large change as small yourself; ask when unsure.
*Why:* the person wants to be in the loop on what's about to be reviewed and shipped, not just
see a pass/fail afterwards.

---

## The brief: at most 2,000 characters

What was asked, the approved plan in a few lines (with approved exceptions and the person's
decisions the reviewer must respect), what was built, the tests actually run with their counts,
and gaps not verified. The runner refuses a longer one.

- **Fix rounds:** replace the body with the previous findings and how each was fixed, so the
  reviewer can confirm them. Don't append round after round.
- **Cut first:** file lists, live-check narration. **Keep:** what was asked, decisions, changes,
  tests, gaps.
- Don't paste code, diffs or audits: the reviewer opens what it needs.

*Why:* an earlier design pasted the diff, nearby code and an invariant audit into several parallel
prompts (150–270 KB a round). It timed out on large parts and re-sent the whole branch every round.
One read-only reviewer reading the code itself took about 2 minutes and found more.

---

## Severity and stop rules

- **P1:** wrong results or data loss on realistic inputs, a security hole, or a concrete
  user-visible regression.
  - **Introduced or made worse by the change: blocks** (FAIL).
  - **Already there before the change: doesn't block, but gets fixed**, in its own commit, then a
    fix round. An older bug found is still a bug.
- **P2:** wrong only on rare or exotic inputs, or a guarantee violated without visible harm. Fix it
  if trivial; otherwise record it as a follow-up in the plan step's README.
- **P3:** test or documentation gaps. As P2.

Strict wording doesn't promote an exotic issue to P1.

- After **any** finding, name its class and search all sibling sites. Fix every P1 sibling inside
  the approved scope in the same round; report the ones outside it and checkpoint before fixing.
- Follow-ups that need the person become "For you to decide" items (`01-voice.md`); never point
  them at a log or a follow-ups file.
- **Fix rounds review only the delta:** the commits since the HEAD the previous round saw (the
  runner stores it per repository), plus uncommitted changes.
- **At most three rounds per session.** If round 3 still fails, stop and present the unresolved P1s,
  uncertainty and options to the person. Don't restart the session to dodge the cap.
- **A hard time budget per round** (180 s by default): the reviewer reads, never runs tests or
  scripts; the brief says which tests I ran.
- **Invalid output, a timeout or a crash is an unsuccessful review, never a PASS.**

---

## Visual fidelity

A text-diff review can't establish that a UI matches a design. When there's a design reference,
compare screenshots at matched widths yourself, check the full computed style of the changed
interactive elements, and say in the brief what was checked.

---

## Reporting the result

Report the result in the shape of `01-voice.md`: the outcome, not the history of the rounds (only
when asked). Review details (skipped, reviewer, base, a trivial follow-up fixed) appear only when
they affect the outcome or something the person decides or does. Follow-ups that need the person
become "For you to decide" items; never point them at the follow-ups file. If the cap was reached,
lead with that.
