# Recalibrate the filter, and make input staleness observable

## Prompt

> Are we getting further behind in divergulent reviews (including the
> automated ones), or are we slowly catching up? I suspect we're just
> getting more and more behind.

> I absolutely agree that we have to reduce the number of patches which
> are coming to me for review. I simply can't keep up and honestly have
> given up as a result. So in terms of that part of the experiment it's a
> failure -- we're not good enough at filtration for it to be workable.
> I am also concerned that we're not ingesting new patches correctly.

> I guess the other way to think of all of this is as a recalibration
> pass. We gathered a bunch of data about my agreement rates with the
> deterministic and LLM scans, and now we're using that to further tune
> the non-human filtration steps.

## Situation

The automated residue fell every week of the experiment, from 42,655
fingerprints to 22,242. The human queue rose in 24 of those 27 weeks,
from 450 items to 7,916. Both are true at once because the automation
*supplies* the queue: settling roughly 1.3 patches produces one more
item for a person to adjudicate. Measuring the automation's progress
told us nothing about whether the pipeline as a whole was converging,
and by the only measure that matters to its one human reviewer it was
diverging the whole time.

Two outright bugs were reproduced in the course of that measurement.
The LLM response parser matched `{.*?}` non-greedily, so any
verification whose JSON contained a nested object was truncated,
failed to parse, and was recorded as a refusal: 713 responses, 243 of
them agreements recorded as refusals. And `resolve_settled_review_items`
dequeued only heuristic verdicts, so 1,445 pending items already
carried a live verified LLM verdict and sat in the queue anyway.

Corpus intake had been frozen since 2026-06-21. Nothing was disabled:
all 12 workflows are active and no workflow ever referenced the crawl.
`divergulent/classify/corpus.py` had carried its own `main` since it
was written and was never wired into the dispatcher, so it was the one
input refresh that was not a verb -- which is why it was the one that
could fall out of `~/bin/divergulent-review` without anybody noticing,
and the one with no line on the `status` screen to say so.

Against that, 424 human verdicts exist, and they are the asset this
plan spends. Where both LLM passes were confident the human agreed 85%
of the time on agreement and 82% on refutation; where either pass was
unconfident, 29%. 3,514 fingerprints on which both passes already
agreed were sent to a human regardless.

## Mission and problem statement

Spend the 424 human verdicts on the non-human filtration steps, so
that the queue a person sees is the residue the automation genuinely
cannot settle rather than the residue plus its own defects. Make every
input report its own staleness on one screen, so that a stalled input
is visible without being looked for. Keep the human judgements already
gathered usable as calibration data, which means recording the
methodology each was taken under rather than quietly changing it.

The gating policy itself -- what *ought* to reach a human, as opposed
to what reaches one by accident -- is deliberately out of scope here
and is the subject of its own plan.

## Open questions

- **Does a confident double-agreement need a human at all?** 3,514 such
  fingerprints were queued; the measured agreement rate is 85%. Phase 2
  measures before any threshold moves.
- **Does the verifier's boolean carry its weight?** A refutation and an
  agreement are adjudicated at nearly the same rate (82% / 85%), which
  is weak evidence that the boolean is close to uninformative once
  confidence is held constant. Phase 2's first experiment gives the
  verifier the drafter's own category definitions before concluding
  anything.
- **Is anchoring inflating the agreement rates we are calibrating
  against?** All 424 verdicts were taken with the draft category and
  the author's DEP-3 claim on screen. Phase 1 closes that for future
  verdicts and records which methodology each verdict used; it cannot
  retroactively clean the existing 424.

## Execution

| Phase | Status | Merged |
|-------|--------|--------|
| 1. Filter repair, blind review, intake visibility | Complete | 771a88f (reconstructed: PR #186) |
| 2. Verifier calibration | Not started | |
| 3. Restart ingestion | Not started | |
| 4. Push audit | Not started | |

### Phase 1 -- filter repair, blind review, intake visibility

1. `_first_json_object` decodes with `json.JSONDecoder.raw_decode`
   from each `{` rather than matching a non-greedy regex. `risk.py`
   shares the helper and is fixed by the same change.
2. Dequeue extended to verified LLM verdicts and human ones, not
   heuristics alone.
3. `VERIFY_PROMPT_VERSION` re-runs what it should. Deliberately
   narrower than first planned: the row identity stays the draft's and
   the already-triaged predicates read the verify version out of the
   evidence instead. Making it part of the row identity would have
   invalidated all 26,792 LLM rows and forced a full re-triage, at
   roughly $800 and a churned ledger, for no gain. Bypass rows record
   no verification at all, so they match any verify version; without
   that they would be retried on every run.
4. Blind human review in both front-ends, blind by default, with
   `--anchored` to opt out. `review_methodology` (`blind` or
   `anchored`) goes into the decision evidence; signatures cover only
   `canonical_record(fingerprint, category, now)`, so this needs no
   migration and invalidates no existing signature. The cutover date
   is in `meta.human_review_blind_since`, and the 424 verdicts that
   predate it are anchored by their absence of the field.

   Three leaks that a column-level fix would have missed are closed
   and tested: the routing reason names the drafted category outright;
   the worklist `?category=` filter reveals drafts by which items it
   returns; and `accept` had to be refused server-side rather than
   merely hidden, because its radio button arrived `checked`.

   The author's DEP-3 claim is withheld as well. A claim/content
   mismatch is a third of the queue, so the header anchors the
   reviewer exactly where the judgement is hardest, and hiding it puts
   the human on the same claim-blind footing as the LLM tiers. The
   blinding is real rather than cosmetic because `triage.diff_body`
   already cuts at the first diff marker, so the header never rides
   along inside the diff. The irreducible exception is a patch that
   touches `debian/changelog` or adds a patch file, where that text is
   diff content and is legitimately reviewable.

   The web UI blinded without ever revealing, so it now renders the
   same reveal the CLI prints, from the context already in hand. No
   cookie or flash is involved: the app has no `secret_key` by design,
   its CSRF defence being a token plus an Origin check.
5. `reroute` re-parses the stored raw responses, re-routes through the
   same rules the driver uses, and appends corrections. The rules were
   extracted into `triage.route_draft` and called from both, rather
   than copied, so the repair cannot drift from the driver. No model
   calls, append-only, idempotent.

   The pass is deliberately narrow. Re-deriving every row's routing
   would have moved 2,270 decisions the parser never touched, so it
   acts only where re-parsing actually changes the evidence. Of the
   243 recoverable false refusals only 131 sit on live rows; the other
   112 are on drafts a later re-triage has already superseded, and
   repairing those would resurrect them.

   `--requeue-security` is a separate opt-in pass over a separate
   defect: 594 security verdicts were recorded `verified` before the
   rule that sends every security draft to a human, so they settled
   with nobody looking. It preserves the category -- it asks for
   confirmation, it does not retract the call -- and skips any
   fingerprint that has a human decision or is already queued.
6. `corpus` wired into the dispatcher as a verb, discovering the
   stored bundle the way every other input does.
7. A corpus-coverage line on `status`, with its own nag when a crawl
   is due. Coverage intersects the current bundle because
   `packages.jsonl` is append-only.
8. `divergulent-classify corpus` added to `~/bin/divergulent-review`
   between the snapshot pulls and `record`. That script is in
   `src/private/llm-setup`, so it lands as its own commit there.
9. Runbook: the staleness rule stated as a rule, the coverage line,
   `reroute`, and the blind cutover with what blinding cannot hide.

Applied to the live ledger on 2026-12-27, after a consistent backup
taken with the sqlite backup API: `reroute` made 131 false-refusal
repairs and 265 category recoveries, re-routed 358 decisions, and
dequeued 1,547 items; `--requeue-security` re-opened 594. The queue
went 7,916 -> 6,369 -> 6,963. `PRAGMA integrity_check` passes and a
repeat run of each pass reports zeros.

Four `tools/source-size-baseline` entries were raised by hand, and the
ratchet requires the pull request to say why. `review.py` 1,639 ->
1,755 and `review_web.py` -> 1,510: the methodology concept, the blind
presenter and the reveal belong in the review front-ends, and
splitting those front-ends is a larger change than this one.
`test_review.py` -> 1,554 and `test_review_web.py` -> 1,559: blinding
has to be asserted per channel, with a positive control per channel,
or it is the vacuous kind -- a peer session found its own blinding test
passing against rows it had never committed. That the ratchet fired
four times in one change is itself a finding: both review front-ends
are at the threshold and want splitting, which is worth its own
change and not this one.

### Phase 2 -- verifier calibration

#181, the risk-gate prompt-framing work, merged as 069021b, which
unblocks this phase. That plan owns `risk.py`'s prompt and cap,
`risk_user_message`, `diff_body` and `cap_diff`; this plan touches none
of them. Its sampling and adjudication tooling
(`tools/risk-framing/sample.py`, `adjudicate.py`) and its blind
labelling UI are built for both axes, and this phase reuses them rather
than building a second harness. This axis has one question and six
choices.

Reuse means a separate label file, not a shared one. `PROMPTS` is
`AXES + (CONFIDENCE,)` (`adjudicate.py:123`), and it drives
`answers_from`, which rejects any value outside `axis.values`, and
`ask_item`, which collects one answer per axis, so the record
`build_record` writes carries one key per axis. Substituting this axis
set therefore changes the schema of the file the labels land in, and
not only the questions asked. Pooling both sets in one file would need
the axis set recorded per adjudication; the fingerprint already joins
them across two files, so leave that unbuilt until something needs it.

10. Label blind, both arms, weighted. Pin the arm assignment from a
    snapshot taken before labelling, because the rows move, and keep
    the adjudicator blind to which arm an item came from or per-arm
    precision stops meaning anything.
11. Add the anacron fixture as a must-not-regress case. One anchor,
    not an accuracy set, so it does not add to the labelling cost.
12. Give the verifier the drafter's category definitions, then re-run
    a bounded slice and compare before going wider.
13. Only if those numbers hold: have the verifier propose a category
    instead of a boolean. A separate change with its own measurement.

This phase rewrites verdicts, so it stops at the measurement gate.

### Phase 3 -- restart ingestion

14. Crawl the 361 uncrawled pairs with the new verb, then `record`,
    with `--findings` at a scratch path so tracked notes survive.
15. The backlog will grow when intake restarts. That is correct, and
    it is the point: a queue that was not growing because nothing was
    arriving was not a filter that was working.
15a. Re-measure the blind-review leak (`docs/classification-runbook.md`)
    with a seeded sample over the moved queue, stratified by priority
    band as `tools/risk-framing/sample.py` does (adapt it: it samples
    corpus fingerprints, not queue rows). Include a planted
    `debian/changelog`-touching diff and assert the scan flags it, then
    update the runbook figure.

### Phase 4 -- push audit

16. Run `PUSH-AUDIT.md` over the landings recorded in the `Merged` column,
    read as `<sha>^1..<sha>` each and pooled -- not as one span.

<!-- shared-block: plan-push-audit-phase v6 -->
Push audit phase (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-push-audit-phase.md`):

- Every master plan ends with a phase that runs the repository's
  `PUSH-AUDIT.md` over the whole plan's work. It is the last row of
  the Execution table and it is not optional. The rule binds every
  plan that carries the phase, which is decidable from the plan file
  alone: a plan that is already `Complete`, `Abandoned` or
  `Superseded` and does not carry the phase is not reopened to
  acquire one, and a plan that has the phase runs it even if it
  reaches `Complete` before the phase does.
- That phase audits what every phase of the plan landed, taken
  together, not the last phase alone. Read it from the recorded
  landings, either in one pass per landing with the findings pooled,
  or as the union of the landings' diffs. Never read it as one span
  from the first landing to the last, which also holds unrelated
  work. Auditing one phase at a time without pooling would miss what
  the phases did to each other -- the duplicated helper that only
  exists once phases three and six have both landed, the doc page
  that phase two made wrong and phase five never revisited.
- Once the plan's phases have merged, a diff against the default
  branch is empty and would read as a clean audit. The range is not
  reliably derivable after the fact either: unrelated work lands on
  the default branch between phases, so anything anchored on "since
  the plan file appeared" is far too wide. It has to be recorded. As
  each phase lands, what put it on the default branch goes into the
  plan: the merge commit of its pull request, whose diff against its
  first parent is the whole of what landed, or -- where the phase
  landed directly -- every commit of the phase, or its `first..last`
  range. A single commit is only ever enough when it is a merge
  commit. `first..last` is the label, not the range to diff: `A..B`
  excludes `A`, so a direct landing is read as `<first>^..<last>`.
  Drop the caret and the first commit of the phase falls out of the
  diff silently, which is where a version bump or a column addition
  tends to live.
- Where the Execution phases are a table, that record is a `Merged`
  column, added last so that a row which omits it still reaches
  `Status`; where they are prose sections it is a `Merged:` line in
  the phase's own section. The `Status` column keeps its single
  vocabulary term and nothing else (see `plan-status-vocabulary`).
  A phase that landed in another repository records `<repo> <sha>
  (#pr)` and is audited against that repository's default branch, as
  part of the pull request that lands it; the plan's own push-audit
  phase cites that audit rather than re-running it.
- Phases that landed before the plan started recording them are
  reconstructed rather than left blank. Recover what you can from
  `gh pr list --state merged` and `git rev-list --first-parent`, and
  say in the plan that the range was reconstructed. Do not trust a
  path-filtered `git log` on its own: it lists the commits that
  touched a path without saying which arrived directly and which
  arrived inside a pull request, and recording a commit that came in
  under a merge audits one commit of that pull request rather than
  the pull request. A reconstructed record may be a summary table in
  the audit phase's own section rather than a column or a line in
  the Execution table, which keeps retrospective archaeology out of
  a table that tracks live status. Where a phase accreted over
  months of unrelated commits and no range is recoverable, say that
  instead and name the paths the audit read -- an audit that says
  what it could not scope is a result; one that silently audits
  nothing is not.
- Findings land as their own pull request against the default
  branch, and the plan is not complete until they are resolved or
  explicitly declined in writing. A finding that is declined says
  why, in the plan, where the next reader will find it.
- Where the audit finds nothing, record that in the plan in one
  sentence. It is a real result, and a run of them is the evidence
  for making the phase conditional rather than mandatory.
- A repository with no `PUSH-AUDIT.md` still carries the phase, and
  the phase says that the runbook does not exist yet and what was
  done instead. Silently omitting it is what let the audit go
  untriggered for as long as it did. What is done instead is at
  least the checklist below, applied to the recorded ranges: it is
  a floor, not a substitute for a runbook, and a plan adds the
  questions its own repository's blast radius raises. Each item
  gets a verdict, or a sentence saying why it does not apply.
  Do not borrow another repository's runbook instead: a runbook is
  written for one repository's blast radius.
  1. Every recorded landing takes one of the forms above: a merge
     commit with two parents, whose diff is read against its first
     parent; every commit of a direct landing, or its `first..last`
     range read as `<first>^..<last>`; a landing in another
     repository, whose own audit is cited; or a statement that no
     range is recoverable, naming the paths the audit read.
  2. Anything the diff added that runs unattended -- cron, a timer,
     a scheduled workflow, a self-update -- reports its own failure
     somewhere a human sees, or is named as not doing so.
  3. No secret or token entered any repository, and no private
     hostname or IP address entered a repository more public than
     the one it came from.
  4. Anything the diff removed or renamed has no consumer left,
     checked by grep across every repository that could consume it
     rather than by assumption, with the greps stated.
  5. Where the repository publishes something -- an image, a
     release, a package -- a broken change fails closed: one that
     publishes nothing is recoverable, one that publishes something
     wrong is not.
<!-- shared-block-end -->

## Constraints

- Phases 1 and 3 are reversible. Phase 2 rewrites verdicts and stops
  at the measurement gate.
- The ledger sqlite is not tracked. Changing it changes nothing for
  any client until `export` runs and the result is committed and
  pushed, which is the publish gate.
