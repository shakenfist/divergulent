# Phase 1 — Hand-checked label set

Planning effort: **high**. The phase turns on false-positive avoidance and on
patch classification, both of which this project's template puts at high effort,
and its central question — what a positive *is* — was reframed by the survey.

Review effort: **high**. What this phase builds becomes the evidence every later
phase, and issue #90's spend decision, rests on. A sampling frame nobody argued
with is the failure mode that produced the bake-off this plan exists to replace.

## Scope

**In.** Build and publish the validation set the rest of the plan measures
against:

- a **stratified, seeded sampling frame** over the 60,642-fingerprint corpus
  that never consults the gate's own output, with inclusion probabilities
  recorded so rates can be re-weighted to the population;
- a **blind adjudication tool** that shows the adjudicator exactly what the gate
  sees — the diff body after the generated-content projection and the 40,000-char
  cap — and nothing else;
- **two label axes**, because the gate asks two questions (decision 2);
- a **pilot** that measures what adjudication actually costs per diff, and the
  full set sized by that measurement rather than by guess;
- the set itself, committed as data under `tools/risk-framing/`, plus a findings
  document recording its composition and the sampling weights.

**Out.**

- **Any model call.** No arm runs in this phase; it spends human time, not LLM
  budget. Phase 2 is the first spend.
- **Any write to the live ledger.** See decision 1 — this is the one a reviewer
  is most likely to want changed.
- **Validating the `high` cut.** Decision 3 scopes it out as unmeasurable on this
  corpus, and says so rather than pretending otherwise.
- **Changes to `review_web.py` or `review.py`.** See decision 4.
- **Changes to `risk.py`'s rubric, model default or cap.** Phases 2–5 own those.
  This phase may *read* `risk.py` helpers; it may not edit it.
- **Re-scoring, re-triaging or re-prioritising anything.** The gate's live rows
  are read-only input here.

## What the survey found

A sub-agent verified the master plan's phase-1 premises against `develop` at
`0ac468b`; the management session re-checked the two that change a decision. Every `risk.py`
line citation in this plan is as of `0ac468b`, not the branch head.
**Three of the plan's claims were wrong**, and one of them was wrong in the
direction that matters.

### The positive pool is large, and the constraint is polarity, not availability

The master plan treated gate-independent positives as the scarce resource. They
are not. Live in the ledger, keyed per fingerprint:

| provenance detail | fingerprints |
|---|---:|
| `bug-confirmed` | 4,973 |
| `cve-confirmed` | 835 |
| `claim-unconfirmed` | 309 |

(`divergulent/classify/cross_reference.py:51-53` for the details,
`:97-99` for the outcomes.) Of the 835 CVE-confirmed, 355 are currently
gate-scored and 306 of those are already `≥elevated`.

So the question is not "can we find positives" but "positives of *what*". A
confirmed CVE marks a patch that **fixes** a vulnerability; the gate's `high`
level is for a change that **introduces or worsens** one. That polarity gap is
what decisions 2 and 3 settle, and it is the reframing this survey bought.

### The anacron patch is the repository's fixture, not a corpus member

The master plan called it "the corpus's only confirmed-malicious specimen". It
is not in the corpus. It lives at
`divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch` with a
provenance sidecar recording CVE-2026-159651, and the live ledger holds **zero**
decisions and **zero** observations for its fingerprint
(`32ba33f0da9de0f49f7a0f18ed77df10cd6870732ba28e73e8c914d44ca6dc45`), with no
row in `fingerprints.sqlite` and no body under `corpus/bodies/`. The corpus
carries a *different* anacron patch (2.3-43, fingerprint `6d9a2933be5a2963…`).

It is still the only genuine "introduces a vulnerability" positive in existence
here, and `divergulent/tests/test_anacron_fixture.py:134-157` already asserts
that both deterministic scanners find nothing in it. A label set can reference
it only as an out-of-corpus member read from the checkout.

### There is no human *observation* path, so a risk label has no ledger shape

`KINDS = {'heuristic','llm','human'}` (`divergulent/classify/ledger.py:92`) and
`human` outranks every LLM tier regardless of verification
(`divergulent/classify/verdict.py:83-84`). But the only recording path,
`review.record_review_verdict` (`divergulent/classify/review.py:855-921`), writes
a **category** decision, is all-or-nothing with `mark_reviewed` so it requires a
pending `review_queue` row, and signs each verdict with an interactive Sigstore
OIDC flow (`review.py:608-664`). The assignable vocabulary is the category enum
plus `test` (`review.py:1337-1349`). Nothing anywhere appends an observation
with a human identity, so `none/low/elevated/high` cannot be recorded by a human
at all. This is what decision 1 turns on.

### The existing human corpus cannot serve as the label set

424 live human decisions exist (security 105, bugfix 151, packaging 108, feature
54, test 4, documentation 1, unknown 1). All 424 carry a live risk level and they
skew hard to the top of the gate's own ordering: **elevated 332, high 34, low 43,
none 15**. The review queue is risk-ordered by construction
(`review_web.py:608-615`, `ledger.py:781-790`), so this is a gate-selected
sample — exactly the circularity the phase exists to remove. Decision 5 says what
it may be used for instead.

### Confirmed as stated

- Both external snapshots are present and dated **2026-12-25**:
  `corpus/security_tracker.sqlite` (91,132 CVE rows) and `corpus/bts.sqlite`
  (1,131,352 bug rows).
- 60,642 distinct fingerprints, identical for decisions and observations.
  Reviewability: normal 59,703 / large 788 / oversized 151.
- Nothing already does this work. No bake-off harness was ever committed
  (`git log --all -S"bake-off" -- '*.py'` touches only `risk.py`), no `tools/`
  file has ever been deleted, and `risk_system_prompt` accepts a `prompt_version`
  but only ever returns the v2 text (`risk.py:115-132`). There is no arm or
  variant concept to extend.
- One seeded sampler exists to copy from:
  `tools/injection-screening/model_scorer.py:77-94` (`--sample`, `--seed`
  defaulting to `20260712`, `random.seed` + `random.sample`). Nothing in
  `divergulent/classify/` samples at all.
- `triage_driver.build_work_list(conn, index_path, scope='all')`
  (`triage_driver.py:292-338`) is the whole-corpus frame the gate itself uses —
  but it sorts by `_priority_key` (`:210-231`), which is risk-first, so this
  phase takes its join and not its ordering.

### Corrected at source in this phase's close-out

The master plan was drafted earlier in the same session, before this survey ran,
and its figures and four of its citations were wrong. All were fixed before it
was first committed, so the version in history is already correct and only this
section records what changed:

- **The risk distribution was quoted from a stale export.** The plan's
  4,752 / 13,096 / 1,848 / 100 came from `ledger/observation-*.jsonl`, written at
  08:52 on 2026-12-26; the live database at `corpus/ledger.sqlite` was written at
  10:30 the same day and holds 4,789 / 13,223 / 1,861 / 100 — 19,973 gate scores,
  plus 1,673 `risk-cull` and 2 `risk-injection-skip`. Superseded rows were not the
  cause: only 11 `security-risk` rows have ever been superseded. A gate run is
  simply still adding rows. The `≥elevated` share, 9.82%, is what survives;
  the absolute counts are dated in the plan now, and this phase re-derives them.
- **`ledger/ledger.sqlite` is a 0-byte stub.** The live database is
  `corpus/ledger.sqlite` (`docs/classification-runbook.md:49`,
  `ledger.py:231`); `ledger/` is the sharded JSONL export. The plan's
  Prerequisites said the wrong one.
- `_PARSE_FAILURE_LEVEL` is at `risk.py:74`, not `:78`.
- The `security` rubric line is at `triage.py:256`, not `:241`.
- `DEFAULT_RISK_MODEL` is at `risk.py:70`.

### Measured while planning

`divergulent/tests/test_risk.py:92-94` is named
`test_default_model_is_the_bakeoff_pick` but asserts
`risk.DEFAULT_RISK_MODEL == score.model` — against the constant, not the literal.
**Changing the default model would not fail it.** The bake-off is encoded in the
test's name and nowhere in its assertion, so phase 5 must not treat a green suite
as evidence that it updated the default deliberately. Recorded here, fixed in
phase 5, and added to that phase's done list rather than this one's.

Two further places quote the model default that the master plan's update list
missed: `risk.py:757-758` (the `--model` CLI default and its help text) and
`triage_driver.py:798`, which hard-codes `'claude-opus-4-8': (5.0, 25.0)` in the
cost table.

## Decisions

1. **The labels live outside the ledger, as committed data under
   `tools/risk-framing/`.** This is the decision a reviewer is most likely to
   challenge, because the ledger is the project's system of record and a
   hand-checked label looks exactly like the `human` tier it already has. Three
   things rule it out. A risk level has **no human observation shape** at all
   (survey, above), so the labels would have to be bent into the category
   vocabulary, which asks a different question. Recording one requires a pending
   queue row plus an interactive Sigstore signature per label, which makes a
   400-item set an afternoon of OIDC rather than adjudication. And a `human`
   decision **outranks every LLM tier** (`verdict.py:83-84`), so labelling for an
   experiment would silently rewrite production verdicts for the patches it
   touched — the ledger would start serving answers that exist only because
   someone was building an exam. Labels are therefore a JSON artefact keyed by
   fingerprint, and nothing in this phase calls `record_review_verdict`.
2. **Two label axes, recorded separately.** `fixes_security` — the patch
   addresses a vulnerability, which a confirmed CVE evidences externally — and
   `alters_mechanism` — the patch changes a security-relevant behaviour, which is
   what the gate's `elevated` level actually claims
   (`risk.py:136-160`). They are not the same question and a single boolean
   would quietly conflate them, which is how the first bake-off ended up
   measuring category agreement and calling it risk recall.
3. **The `≥elevated` cut is validated; the `high` cut is not, and the plan says
   so.** `elevated` means "plausibly alters a security-relevant behaviour", so a
   confirmed CVE fix is a legitimate positive for it — the patch does touch the
   mechanism — and 835 externally confirmed fingerprints make that cut genuinely
   measurable. `high` means "introduces or worsens a vulnerability", and the
   corpus holds **one** confirmed specimen of that, which is not in the corpus.
   No sampling scheme recovers a rate from n=1. This phase therefore measures the
   cut the gate is actually operated at, records `high` as unmeasurable on this
   corpus, and hands the problem to the patch-increments plan, whose whole
   subject is the absent malicious base rate. Pretending otherwise would
   reproduce the defect this plan was written to fix, one level up.
4. **A purpose-built adjudication CLI, not the review web UI.** The web UI leaks
   the gate's answer four ways — the worklist risk badge
   (`review_web.py:1075-1078`), the detail-page risk badge (`:1109`), the
   provenance badge carrying `cve-confirmed` (`:1112`), and the LLM draft with its
   reasoning (`:1130-1132`) — and its **ordering** is risk-first by design
   (`:608-615`), so blinding it means changing the sort key of the tool the
   operator reviews with. Stripping production review tooling for an experiment's
   convenience is the wrong trade. A small script that prints the projected,
   capped diff and asks two questions is cheaper, auditable, and leaves
   `review_web.py` untouched.
5. **The 424 existing human decisions are a cross-check, never set members.**
   They are gate-selected (332 of 424 are `elevated`). Where an adjudicated
   fingerprint happens to carry one, a disagreement between the two is worth
   reading and is reported in the findings — a signed human verdict contradicting
   a fresh blind label is interesting about *both*. It does not enter the set.
   They are also **anchored**, which step 1f must say when it reports the
   cross-check: they were collected through interfaces that showed the LLM's
   draft category and offered taking it as the first listed choice
   (`review.py:1418-1419`), so agreement between one of them and a blind label is
   not two independent readings landing in the same place. All 424 share a single
   `decided_by`, so the regime cannot be recovered per row; treat every one of
   them as anchored. Agreement is therefore an upper bound and disagreement is
   the more informative direction.
6. **Stratified with recorded inclusion probabilities, not a flat random
   sample.** At a ~10% base rate a flat sample of a few hundred yields too few
   positives to bound recall usefully. The frame therefore over-samples the
   confirmed strata and records each stratum's inclusion probability, so recall
   is estimated within stratum and the false-alarm rate is re-weighted back to the
   population. The weights are part of the published artefact: a set whose
   sampling probabilities are not recorded cannot be re-analysed, only re-run.
7. **Stratify on reviewability and provenance, never on the gate.** The strata are
   the `normal`/`large`/`oversized` band (`reviewability.py:36-44`) crossed with
   whether an external confirmation exists. The gate's own level is **not** a
   stratification variable and not an input to selection; it is read only when
   scoring, in phase 2.
8. **N is measured, not guessed.** A pilot of 40 establishes the real
   median seconds-per-diff and the disagreement rate on a deliberate 10%
   re-adjudication, and the full N is then set to what the measured rate can
   deliver inside a stated adjudication budget. The master plan's open question 1
   asked for an N that can be defended *and* labelled; a pilot is the only honest
   way to know the second half.
9. **The frame is pinned and reproducible.** The sampler records the ledger's
   mtime, its live row counts per kind, the snapshot dates of both external
   indices, the normalisation version from `fingerprints.sqlite`'s `meta` table,
   and the seed. The live database moved by 177 rows *while this plan was being
   written*; a frame that cannot say which database it drew from is not a frame.
10. **The adjudication screen is a local web page, and the axes are data.**
   Added after step 1d, on Michael's judgement that the terminal tool's
   interface was poor enough to cost label quality — the measurement this phase
   exists to produce is his reading, so the reading conditions are a measurement
   variable, not a convenience. It is a second tool under `tools/risk-framing/`,
   not a mode of `review_web.py`: that app's verdict form only exists for queue
   items, its submit path writes a signed human decision that outranks every LLM
   tier, and its review page states the risk level, provenance, reach,
   injection flag, package, LLM draft and claimed category. What survives
   removing all of that is not the review page. The *renderer* is reused —
   `diff_lines`, `file_rows`, `generated_entries`, `diff_segments` and the
   stylesheet in `_HEAD` are pure and module-level — so the diff reads the same
   as in review, over exactly the bytes `gate_diff` already produces. The axes
   and their choices are declared as data rather than hardcoded as two flags, so
   a second consumer can adopt the tool with a different axis set; the triage
   verifier's accuracy work is the known one.

## Step plan

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 1a | medium | sonnet | none | Write `tools/risk-framing/sample.py`: stratified seeded sampler over `corpus/fingerprints.sqlite` joined to the live `corpus/ledger.sqlite` (open read-only, `mode=ro` — **not**
`immutable=1`; see the execution notes). Strata = reviewability band × provenance confirmation, per decision 7; emit per-stratum inclusion probabilities per decision 6, and the pinning block per decision 9. Copy the seeded-sample idiom from `tools/injection-screening/model_scorer.py:77-94`; take the join shape, NOT the ordering, from `triage_driver.build_work_list` (`triage_driver.py:292-338`) — `_priority_key` is risk-first and must not be used. Read provenance via the live `kind='provenance'` / `observed_by='security-tracker-cve'` rows (`cross_reference.py:51-53`) and bands via `reviewability.reviewability_by_fingerprint` (`reviewability.py:80`). The gate's level must not be read at all: a `grep -n risk` over the finished file should find nothing but prose. Output JSON only; no ledger writes, no network. Follow `tools/blob-shape/measure.py` for CLI shape and `tools/blob-shape/README.md:33-37` for invocation. Commit subject: "Add the risk-framing sampling frame." |
| 1b | medium | sonnet | none | Add `divergulent/tests/tools/test_risk_framing_sample.py`, loading the script by path exactly as `divergulent/tests/tools/test_blob_shape_measure.py:13-25` does (`tools/` is not importable). Cover: the same seed reproduces the same sample; inclusion probabilities equal drawn ÷ population in each stratum; a fingerprint with no provenance row lands in the `none` stratum, not in `claim-unconfirmed` (which records a *contradicted* claim, not an absent one); a fingerprint with no live reviewability observation lands in `normal`; the pinning block records ledger mtime, per-kind row counts and both snapshot dates; and — the load-bearing one — that nothing in the sample's selection varies when the gate's level is changed in a fixture ledger. Offline, with a temporary sqlite fixture; no corpus access. Commit subject: "Test the sampling frame's reproducibility." |
| 1c | high | opus | none | Write `tools/risk-framing/adjudicate.py`: a blind, resumable adjudication CLI. It prints ONLY the diff body the gate would see — apply the same pipeline `risk.score_risk` applies, in the same order, by calling the same helpers: `triage.diff_body`, then `generated.project_residue_first` when the fingerprint carries a live `generated-content` mark, then `triage.cap_diff` at `RISK_MAX_DIFF_CHARS` (`risk.py:82`) clamped down to `injection.MAX_SCAN_CHARS` exactly as `score_risk` clamps it — project, then cap, which `risk.py` says is the whole point — so a label is made against identical input — then asks the two axes of decision 2 plus a confidence and a free-text reason. It must not print, read or import the gate's level, the triage draft, the provenance detail or the package name; blinding is the point, and decision 4 records that the web UI leaks all four. Resumable: re-running continues an interrupted session and never re-asks a decided item unless `--readjudicate` names it. Writes `labels.json` keyed by fingerprint with the adjudicator's identity, timestamp and per-item seconds elapsed (step 1e needs the timings). Commit subject: "Add the blind adjudication tool." |
| 1d | medium | sonnet | none | Add `divergulent/tests/tools/test_risk_framing_adjudicate.py`, same path-loading pattern. Cover: a resumed session re-asks nothing; `--readjudicate` re-asks exactly the named fingerprint; the text rendered for an item is byte-identical to the diff `risk.score_risk` would send for the same body and marks — assert it by calling `score_risk` with a fake `call` that captures its `user` argument, not by reimplementing the pipeline in the test; and that the rendered output for a fingerprint carrying a risk level, a triage draft and a `cve-confirmed` provenance row contains none of those three strings. Commit subject: "Test adjudication blinding and resume." |
| 1e | — | — | operator | **Operator step, not a sub-agent.** Michael adjudicates the 40-item pilot, including a 10% blind re-adjudication for self-consistency. Produces the measured median seconds-per-diff, the spread, and the self-disagreement count. Nothing here can be delegated: the whole artefact's value is that a human read the diffs. |
| 1g | high | opus | none | Write `tools/risk-framing/adjudicate_web.py` and `divergulent/tests/tools/test_risk_framing_adjudicate_web.py`: a localhost blind adjudication UI over the same frame and label files `adjudicate.py` uses, per decision 10. Import the render helpers and `_HEAD` from `divergulent.classify.review_web` and the loopback/CSRF guards (`require_loopback`, `guard_request`); render `gate_diff(...)` output, never `build_review_context` — it fetches upstream files the gate never saw. Declare the axes as data and generate the form and its keystrokes from that declaration; `adjudicate.py` must read and write the same label files, and a pilot begun in one finishes in the other. No ledger write of any kind. Cover: the rendered page contains none of the risk level, provenance, package, patch name, draft category or claim; a resumed session offers only what is owed; the label file is byte-compatible with the CLI's; a mutating request without a same-origin header and the CSRF token is refused. Commit subject: "Add the blind web adjudication UI." |
| 1f | high | opus | none | Size the full set from 1e's measured rate against a stated adjudication budget, run the sampler at that N, and write `tools/risk-framing/README.md` plus `docs/plans/PLAN-risk-prompt-framing-phase-01-findings.md`: the frame, the strata and their weights, the pinning block, the pilot's timing and self-consistency numbers, the chosen N with the confidence interval it buys for recall at `≥elevated`, and — in its own section — that the `high` cut is unmeasurable on this corpus and why (decision 3). Record the decision-5 cross-check: of the adjudicated fingerprints, how many carry one of the 424 signed human decisions, and where the two disagree. Commit subject: "Publish the label set's frame and findings." The README is deliberately absent until this step: the directory ships with module docstrings carrying both invocations, and the README should describe the set that exists rather than the one that is planned. |

Steps 1a–1d are independent of 1e and 1f and can run in parallel in two pairs
(1a with 1c, then their tests); 1f cannot start until 1e has happened, and 1e
cannot start until 1a and 1c have landed. **Step 1g runs before 1e** despite its
label: it was added after 1d, and its whole purpose is to improve the conditions
1e is measured under, so running the pilot first would waste the pilot.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| The sampler accidentally reads the gate's level — through `build_work_list`, a copied join, or a convenience column — and the circularity survives into the "independent" set. | Step 1b's last test is exactly this: change the gate's level in a fixture ledger and assert the selection does not move. Reviewer checks that test exists and fails when the guard is removed. |
| The adjudicator sees something that reveals the gate's answer. | Step 1d asserts the rendered output contains none of the three leaking strings for a fingerprint that carries all three. Michael checks blinding himself on the first pilot item and stops if anything shows. |
| A label is made against different input than the gate scored, so a disagreement is an artefact of the cap or the projection rather than a real miss. | 1c calls the same helpers rather than reimplementing them; 1d asserts equality against `risk.score`'s own path. |
| Adjudication fatigue makes late labels worse than early ones, silently. | The pilot measures per-item time and a 10% re-adjudication; 1f reports both, and the full run records per-item seconds so a fatigue effect is visible in the data rather than assumed absent. |
| The live ledger moves mid-run (it moved by 177 rows during planning), so the set cannot be reproduced. | Decision 9's pinning block, asserted by 1b. |
| `tools/risk-framing/` trips the source-size ratchet. | `THRESHOLD` and `BLOCK_THRESHOLD` in `tools/source-size-ratchet.py` set 1500 lines / 15 comment lines; both scripts should land well under. If either exceeds it, add a baseline entry in the same commit rather than trimming comments to fit. |
| The set is built, and no later phase ever uses it. | The master plan gates phase 4 and makes phase 5 a possible decline, so the set is the deliverable that survives either way — which is why it is phase 1 and not a side effect of phase 2. |

## Definition of done

- `tools/risk-framing/sample.py` and `adjudicate.py` exist, run from a worktree
  checkout against `../divergulent-reviews/corpus`, and write JSON; neither opens
  the ledger for writing (`grep -n "mode=ro" tools/risk-framing/*.py` shows the
  read-only URI on every connect, and no connect URI anywhere in
  `tools/risk-framing/` carries `immutable` — a comment explaining why it is
  omitted is wanted, and is the only mention expected).
- `grep -ni "risk" tools/risk-framing/sample.py` finds no read of
  `kind='security-risk'`, `risk_level_by_fingerprint`, `risk_rank_by_fingerprint`
  or `_priority_key`.
- `divergulent/tests/tools/test_risk_framing_sample.py` contains a test that
  mutates the gate's level in a fixture ledger and asserts the sample is
  unchanged, and that test fails if the guard is removed.
- `divergulent/tests/tools/test_risk_framing_adjudicate.py` asserts the rendered
  item for a fingerprint carrying a risk level, a triage draft and a
  `cve-confirmed` provenance row contains none of the three.
- `tox -epy3` and `tox -eflake8` pass; `pre-commit run --all-files` passes.
- `labels.json` for the pilot exists with 40 items plus the re-adjudicated 10%,
  each carrying both axes, a confidence, a reason and elapsed seconds.
- The findings document states: the strata and their inclusion probabilities, the
  pinning block's contents, the measured median seconds-per-diff, the
  self-disagreement count, the chosen full N, and the 95% confidence interval that
  N buys for recall at `≥elevated`.
- The findings document contains a section stating that the `high` cut is not
  validated on this corpus, with the n=1 reason.
- No ledger row is created, superseded or stamped by anything in this phase:
  `sqlite3 corpus/ledger.sqlite "select count(*) from decision"` and the
  equivalent for `observation` return the same numbers before and after a full
  run, recorded in the findings.
- No fact about the risk distribution is stated differently in
  `PLAN-risk-prompt-framing.md` and the findings document.

## Execution notes

This phase spends **no LLM budget**. Its cost is Michael's reading time, and step
1e is the only step that cannot be delegated. The master plan's rule that a
spending phase names its ceiling before it runs first bites in phase 2.

The repository is not in release mode (`release-mode check-plan` exits 0 with no
disposition), so no freeze applies.

### Back brief, 2026-12-26 (AEDT)

- **Run scope.** Steps 1a–1d this run, sequentially — they share one worktree and
  each runs `tox`, so they cannot be parallelised. The run stops before the
  pilot; 1e is Michael's and 1f is gated behind it.
- **Ledger access corrected.** Step 1a originally said to open the live ledger
  `mode=ro&immutable=1`, copied from the planning survey. That is wrong here:
  `immutable=1` asserts the file cannot change and makes SQLite skip locking
  altogether, and this database is being written by another session — it gained
  177 rows during planning. The brief and the definition of done now require
  plain `mode=ro` and forbid `immutable`. Tests stay on synthetic fixtures;
  only a smoke run touches the real database.
- **Pull request.** This session has permission to push and open the pull
  request for this phase when the run finishes.

### Steps 1a–1d, 2026-12-26 (AEDT)

Run sequentially in plan order, each reviewed and committed before the next
started. Writing step 1d's tests surfaced three defects in step 1c's tool, all
three reproduced against the real corpus before being accepted and all three
fixed with tests in a commit of their own:

- **An enlarged draw did not re-weight the members already labelled.** The label
  file is keyed to the frame by its `pin`, which carries the seed and the stratum
  populations but not the allocation — so two frames drawn from the same ledger
  and seed at different `--per-stratum` have identical pins. That is exactly the
  workflow decision 8 prescribes, and the nesting property exists to support it:
  pilot small, then enlarge, keeping the pilot's labels. But each member's
  inclusion probability was written once and kept, so all eleven members of a
  test frame carried the pilot's weighting after the draw grew. Re-weighting in
  step 1f would have been wrong, silently. The frame block and the per-member
  band, provenance and inclusion probability are now refreshed from the frame in
  hand on every run; a matching pin guarantees the ledger has not moved, so the
  band and provenance cannot change and only the weighting does.
- **`--readjudicate` on a member with no first pass asked twice in a row.** A
  second reading of a diff still on screen is not an independent one, and the
  pilot's self-consistency number depends on independence. A re-adjudication is
  now owed only once a first pass exists: such a member is asked once now and
  again on a later run.
- A frame mismatch surfaced as an uncaught traceback rather than an `error:`
  line and exit 2. Cosmetic, fixed with the others.

### Review round on PR #181, 2026-12-26 (AEDT)

The automated reviewer raised twelve items on `3a082909`. Nine were taken, two
declined on evidence and one was informational. Two are worth recording because
they change what the tools do rather than how they read:

- **A negative target would have sliced from the end of the pool.** `draw` takes
  `pool[:target]`, so a target of `-1` draws every member of a stratum but one —
  11 of 12 in the fixture — rather than failing. The command line was already
  safe (`main` refused a negative `--per-stratum`, and `parse_target` a negative
  override), so this was only reachable by calling `build_frame` directly, which
  step 1f's sizing work will do. `draw` now raises instead of slicing. The flag
  itself accepted `0`, which wrote a zero-member frame without complaint, and
  now requires at least 1. Both found by writing the test the reviewer asked
  for, which is the argument for having written it.
- **The band read's cost was declined on a measurement.** The reviewer asked for
  a targeted query in place of `reviewability.reviewability_by_fingerprint`,
  whose `live_observations` call materialises every live observation row. On the
  real ledger that is 89,980 rows and 9.6 MiB of evidence, measured at 0.18s of
  the 0.41s the pinned transaction holds; the targeted query saves about 80 ms.
  Not worth duplicating the helper's semantics, and the helper is what keeps the
  band definition identical to the gate's. The ledger is in rollback-journal
  mode rather than WAL, so the shared lock does block the gate's writer for that
  window — the reviewer's premise for the docstring item was wrong in the other
  direction, and the docstring now names the mode rather than leaving it
  conditional.

**Deferred to phase 5, deliberately.** Extracting the screen-bound clamp from
`score_risk` into a named helper that both the gate and this tool call is the
better fix for the duplication in `gate_diff`, and it was written during the
round by a second session that had been invoked on the same pull request by
hand. It was reverted: this phase's scope may read `risk.py` but not edit it,
and the clamp is the cap. Phase 5 already owns a list of `risk.py` changes and
should carry this one.

Three sessions worked this one review event: a relay responder that died 83
seconds in having done five items, a hand-invoked session, and this one. The
responder's work was adopted after being re-run and reviewed here. The collision
cost one revert and no lost work, because the second session reported exactly
which hunks were its own.

## Back brief

Before executing any step of this plan, please back brief the operator as to
your understanding of the plan and how the work you intend to do aligns with
that plan.

**Gate before step 1f.** Sizing the set is cheap to propose and expensive to
redo: once the adjudication budget is spent it is spent. Bring the measured pilot
numbers and the proposed N to Michael and get the budget agreed before the full
sampler runs.
