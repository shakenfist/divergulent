# Phase 5: increment reachability

Planning effort: high. Review effort: high — this phase writes to the live
curation ledger, which no earlier phase of this plan has done.

## Scope

**In.**

- Record phase 4's increments into the **real** curation ledger, which has
  held none of them until now.
- Make an increment findable by source package, not only by the blob
  fingerprint of the upload that produced it.
- Show a package's own increment history where that package's blob is
  reviewed, so a reviewer reads one upload's change against the package's
  distribution instead of against nothing.
- Decline the anomaly detector in writing, with the measurement that
  settles it.

**Out.**

- Any flag, threshold, score, verdict or queue position derived from an
  increment. This phase reports; it does not route. Phase 4 decided that
  and the evidence below strengthens it.
- Any change to `LEDGER_SCHEMA_VERSION`, `CATEGORY_ENUM_VERSION`,
  `NORMALISATION_VERSION` or `INCREMENT_VERSION`. The last of these is a
  trap and is discussed in decision 6.
- Anything client-visible: `classify/classification_bundle.py`,
  `classify/export.py` and the published bundle are untouched, as in
  phase 4.
- Backfilling the corpus with historical uploads, or changing what the
  corpus holds. That is the root cause named below and it is far larger
  than this plan.

## What the survey found

The survey verified the master plan's phase 5 section against the tree and
the live ledger. Two findings make the phase as written unbuildable, and
one makes a different phase worth building. Every number here was measured
by the survey and the decisive ones were re-measured by the management
session.

**1. The gate's evidence is split, not clean.** The plan's gate (the **Phase 5 is explicitly gated** paragraph)
asks whether these packages are "being reviewed at all" and prescribes
declining phase 5 if not. The machine tiers are alive: 61,430 live
heuristic and 28,555 live LLM decisions, both with rows written on
2026-12-28, and 63 of the 156 census blob fingerprints carry a live LLM
verdict. Human review is not: 424 human decisions in total, **none since
2026-10-05**, the monthly series running 85, 54, 109, 169 and then 8 in
October before stopping. The gate's own wording is "a human *or model*
actually reading a flagged increment", so it is met by the model tier and
failed by the human one. Mikal chose to re-aim the phase rather than take
either the declination or the original scope.

**2. The ledger is a release snapshot; the crawl is an upload history.**
This is the root cause and no part of the plan anticipated it.
`corpus/fingerprints.sqlite` holds **exactly one version per package**, for
all 18,821 of them — it describes trixie. Phase 4 keys an increment on the
**to-side blob fingerprint of a historical upload pair**, and those pairs
span each package's whole history from snapshot.debian.org. The two key
spaces therefore meet at one point per package: the upload whose version is
the one trixie shipped. Of phase 4's 393 recordable increments, **57 have a
fingerprint the ledger holds at all**; the other 336 would attach to rows no
reviewer can open, and by the corpus's design never will.

The consequence for this plan's own true positive is worth stating plainly:
the corpus's `anacron` is **2.3-43**, trixie's version, with blob
fingerprint `6d9a2933…`. The malicious upload is 2.3-46 and never reached
trixie, so **it has no ledger fingerprint and this phase cannot demonstrate
itself on it.** Phase 1's fixture holds the patch directly, which is how it
is a fixture at all.

**3. The anomaly detector would flag a fifth of the corpus into a surface
nobody can open.** A defensible rule — the package has 5 or more deltas, the
upload changed 100 or more lines, and it exceeds ten times the package's own
median — flags **269 of 1,243 non-zero uploads across 63 of 121 packages with a non-zero upload in the store** (21.6%; the store holds 1,272 non-zero
uploads in all, and 269/1,272 is 21.1%, so the conclusion does not turn on which is the denominator. The 29
difference is the measurement's own population and was not re-derived here).
Sweeping the multiplier from 5 to 40 and the floor from 0 to 500 lines moves
that between 115 and 531; the order of magnitude does not move. It does
catch `anacron 2.3-45→46` in every variant tried. But it also flags three
other `anacron` uploads, and **only 23 of the 269 have a to-side blob the
ledger knows**. There are no labels in the corpus beyond anacron, so a
false-positive rate is not measurable — only a flag rate.

**4. The addressing data is already recorded.** `increment.detail_for`
(`divergulent/classify/increment.py`) already writes `source_package`,
`from_version` and `to_version` into every observation's `detail`. Finding
an increment by package therefore needs no new column and no schema change
— only a reader that does not exist yet, since `live_increment_for` queries
on fingerprint alone.

**5. The lookup needs an index.** `observation` holds **803,239 rows** and
carries exactly one index, `idx_observation_fingerprint`
(`divergulent/classify/ledger.py:357`). A query by `kind` is a full scan of
all 803k rows, which is too slow to run on a page render and gets worse as
provenance accumulates — that kind alone is 717,431 of the rows.

**6. Nothing of phase 5's scope was already shipped.** A grep of
`divergulent/` and `tools/` for `baseline|median|outlier|anomal|percentile`
found no baseline or outlier code, only unrelated comments.

**Stale claims corrected at source in this phase's planning commit**, so the
next reader does not trip over them:

- The master plan's phase 3 row said 2,366 deltas and 203 errors; the store
  now holds 2,396 deltas, 1,124 of them zero, and 173 errors, after phase
  4a's re-crawl.
- The master plan's claim that anacron's 1,688 lines is "~42× against the
  package's own history" (`:84-86`) is true only of the window the table
  shows. Over the full 48-delta history the package also has uploads of 338,
  332 and 105 lines, which puts the malicious upload at about **5×** its own
  record. This matters: it is the difference between an obvious outlier and
  a merely large upload, and it is the strongest argument against a
  threshold rule.
- The master plan called the `maintenance-health` branch unpushed
  (the PLAN-maintenance-health note under Related work); `origin/maintenance-health` exists, though it is still not
  in `develop`.

## Decisions

1. **An increment becomes addressable by source package, reading the
   `detail` already stored.** No new column, no `LEDGER_SCHEMA_VERSION`
   bump, no migration. Phase 4 ruled a schema change out and the data turned
   out not to need one.

2. **An index on `observation (kind)` is created idempotently on write-side
   paths only**: `create_schema`, beside `ensure_note_table`
   (`ledger.py:359`), and the review front-ends' startup: the
   web app's startup as `review_web.py:505` does for notes, and in the CLI
   `_cmd_review` (and `_cmd_requeue`, which writes) in `review.py`. Notes have
   no CLI precedent, so that is a new call site, and `_cmd_history`, which is
   documented read-only, is excluded. It is not created from `open_ledger`,
   which read-only commands (`export`, `bundle`, `report`, `status`) use and
   where DDL would take a write lock, fail on a locked or read-only ledger,
   and build the index over 803,239 rows inside whichever command ran first.
   The reader must work without the index, falling back to a scan.
   Without it the new reader scans 803,239 rows. This is the one change in
   this phase that touches every ledger, which is why it is a decision and
   not an implementation detail.

3. **The reviewer is given the package's distribution as context, not a
   flag.** Where a reviewer meets a collapsed blob they also see that
   package's increment history: how many uploads were measured, the median,
   the largest, and where this upload sits among them. No threshold is
   applied and no verdict is implied. This is the part of phase 5's original
   intent that survives the evidence — the baseline was always the useful
   half, and the detector was the half that needed a reader it does not
   have.

4. **The anomaly detector is declined in writing**, in the master plan,
   citing finding 3 and the 5× figure above. The gate asked for a written
   declination if its evidence failed; the evidence split rather than
   failed, so what is declined is the detector specifically, not the phase.
   A plan that records why it did not build something is worth more than one
   that quietly drops it.

5. **Recording into the real ledger is a gated step** (approved 2026-12-29,
   see Execution notes; the second condition still stands), and only when no other session is writing to
   it. The ledger is 450 MB of shared curation state; `divergulent-classify
   record` was observed running during the survey. The recorder is already
   proven idempotent against throwaway ledgers from phase 4, and it appends
   only — it supersedes nothing — but that is a reason to be confident, not
   a reason to skip the ask.

6. **`INCREMENT_VERSION` stays at 1.** Phase 4 recorded the trap: the
   recorder keys its idempotence check on `rule_version` while the reader
   deliberately ignores it, so a bump appends a second row beside every live
   first one and makes every re-recorded fingerprint read as ambiguous. This
   phase must not bump it, and the step that writes to the real ledger must
   assert it is 1 before writing.

7. **The 336 unreachable increments are recorded anyway.** They cost about
   7 MiB, they are the package histories that decision 3's context is
   computed from, and a fingerprint that the corpus does not hold today may
   be held tomorrow when trixie moves. Recording them is what makes the
   distribution real rather than a sample of 57.

8. **No client-visible change**, tested the same way phase 4 tested it:
   against the merge base, never `develop..HEAD`, which named four innocent
   files during phase 4 when `develop` moved underneath the branch.

## Step plan

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 5a | medium | sonnet | none | Add the index and the package-keyed reader. In `divergulent/classify/ledger.py`, add `ensure_observation_kind_index(conn)` following `ensure_note_table` (`:362`) exactly — `CREATE INDEX IF NOT EXISTS idx_observation_kind ON observation (kind)`, called from `create_schema` (beside `ensure_note_table`), from the web app's startup and from `review.py`'s `_cmd_review` and `_cmd_requeue` (never `_cmd_history`, which is read-only), and NOT from `open_ledger` (so the first `review` run builds the index; the management session builds it once on a copy of the real ledger first and records wall time and file-size delta in the execution notes); it follows `ensure_note_table`'s shape but, unlike it, must swallow only a `sqlite3.OperationalError` whose message says locked or read-only (re-raising anything else, so a malformed statement or missing table is never a silent permanent scan) so the reader falls back to an unindexed scan, and must not alter `LEDGER_SCHEMA_VERSION`. In `divergulent/classify/increment.py`, add a reader that returns every live increment for a source package, ordered by `to_version` descending through `divergulent.debversion.try_parse` (never string comparison and never `parse`/`compare`, which raise; a missing, non-string or unparseable `to_version` sorts last, and `try_parse` is only called when `isinstance(to_version, str)` because it converts `ValueError` and nothing else, so never widen its except or touch `debversion.py`; partition into parseable and unparseable, sort the parseable with `key=(version, observed_at or '', id)` and `reverse=True`, sort the unparseable by `observed_at` then `id` descending, and concatenate parseable then unparseable; never one key with a sentinel, which raises `TypeError`), selecting only `detail`, `rule_version`, `observed_at`, `fingerprint` and `id`, never `evidence` (the whole diff, 8.3 MiB across the 393 rows) and not via `observations_for`, built from the `detail` fields `detail_for` already writes (`source_package`, `from_version`, `to_version`, `added`, `removed`, `changed`, `binary_files`, `max_lines`, `truncated`); filter in SQL only on `kind`, `observed_by` and `superseded_at IS NULL` using bound parameters, with the package match done in Python over `detail_fields(...)` (never a formatted `LIKE`), exactly as `live_increment_for` does, and deliberately NOT on `rule_version`. Add a summary type carrying the count, lower median (so it is always a real measured upload), max and this upload's rank (rank 1 is the largest `changed`, descending, ties sharing the lowest (best) rank, rendered as "Nth largest of M", e.g. "3rd largest of 12"), computed over `changed`, counting only a `changed` that is an int and not a bool (as `_count` does) and skipping the rest. When no row carries a usable `changed` (count > 0, zero usable numbers) the median, max and rank are `None` and 5b renders "N recorded increments for this package; no readable sizes"; neither `statistics.median` nor `max` may see an empty sequence. Do not change `live_increment_for`, `detail_for`, `INCREMENT_VERSION` or any version constant. Tests: a package with no increments, one, several, one with a superseded row, one whose detail is unparseable (`detail_fields` returns `{}` and the row must be skipped, not crash), one whose `to_version` is absent, non-string or not a Debian version (sorts last, no raise), one whose `changed` is missing, a string or a bool (excluded from the arithmetic, no raise), a package where every row is so unusable (the `None` summary, no raise), a rank test on a set where the upload is neither the largest nor the smallest so the direction is pinned, that the swallow re-raises an `OperationalError` that is not locked or read-only, a version set containing an epoch, a `~` pre-release and `2.3-46` versus `2.3-5`, that the index exists after `create_schema` and after a front-end starts on a ledger built without it, and that a locked or read-only ledger still opens and the reader still answers. Mutation-test every guard and report the script path. |
| 5b | high | opus | none | Show the package's distribution where its blob is reviewed. Extend `divergulent/classify/review.py` and `review_web.py` to render, beside the increment phase 4 already shows, the package's own increment history from 5a's reader, keyed on `context.source_package` (when `packages` holds more than one, show only that primary and nothing for the others; cross-package dedup is 1.02× so this is rare, but it is chosen here, not left to fall out): how many increments are recorded, the median and largest `changed`, and where this upload sits. The rendering must name the population it summarises ("N recorded increments for this package; uploads with no blob on one side, uploads that changed no upstream text, moved their orig tarball or left the blob unchanged, and pairs that could not be measured are not recorded and are not counted"), asserted by a test. 5e cross-checks that wording against the skip table in `docs/increment-observation.md` so the two cannot drift. It states no M: the count of measured pairs lives in the crawl store outside the checkout and is not a review input. A fingerprint with no increment of its own whose package has recorded history (the likely majority shape: 57 of 393 increments land on ledger fingerprints) shows the package distribution with the rank line reading "this upload has no recorded increment"; test it beside the no-history case. Read phase 4's `_format_increment` in `review.py` and `_diff_render_args`/`REVIEW_TEMPLATE` in `review_web.py` and follow their shape. Hard constraints, each with a test: a package with no recorded history renders **byte-identically** to today, as phase 4's `test_a_fingerprint_with_no_increment_renders_as_it_did_before` asserts for the increment itself; no threshold, no flag, no colour or badge implying a verdict, and no change to any comparison or sort key; `triage_driver.py` and `reviewability.py` stay untouched. Keep the decision-3 rationale under 15 comment lines, or put it in a docstring, so neither file needs a `tools/comment-block-baseline` entry. Both files are at their source-size baseline — `tools/source-size-baseline` holds 1790 and 1530 — so report both line counts; raise an entry only if the file actually crosses entry+5% (`HEADROOM_PERCENT`), and then to the new count plus a little, not the exact count. Put new tests in `divergulent/tests/test_increment.py`, borrowing `ReviewFixture` and `ReviewWebFixture` as phase 4 did, NOT in `test_review.py` or `test_review_web.py`, which are themselves baselined. Mutation-test and report. |
| 5c | medium | sonnet | none | Teach the recorder to assert before it writes. In `tools/increments/record.py`, refuse to run unless `INCREMENT_VERSION == 1` (decision 6) and report the assertion in the summary, with a refusal message and code comment that name "Do not just raise the rule version" in `docs/increment-observation.md` so the guard says what to write instead of inviting its deletion; add a `--require-empty` flag that refuses a ledger already holding increment observations, so the first real run cannot be a second real run by accident. Extend `tools/increments/README.md` and `docs/increment-observation.md` with what a run against the real ledger does and does not change. The `empty-increment` skip is accurate for a binary-only change (`record.py:280-281`); if anything is wanted, add a half-sentence to the README table noting that a binary-only upload did change something. Document what to do after a partial live run: re-run without `--require-empty` and expect `already-recorded` skips, recording before/after counts. Do not change the recording logic, the skip reasons or the idempotence key. Tests for both refusals. |
| 5d | — | — | — | **Approved 2026-12-29 (decision 5); still requires that no other session is writing to the ledger when it starts.** The management session, not a sub-agent, runs the recorder against the real ledger: `tools/increments/record.py --require-empty`, with no `--limit`, having first confirmed no other session is writing and taken a note of `select count(*) from observation`. Record the before and after counts, the recorded total, every skip reason, and the evidence bytes in this plan's execution notes. If anything other than 393 is recorded, stop and report rather than investigating by writing more. |
| 5e | medium | sonnet | none | Document and decline. The declination already landed in this plan's planning commit, so verify it against the final measured numbers rather than writing it a second time; add only what is missing. The declination is in `docs/plans/PLAN-patch-increments.md` — finding 3's numbers, the 5× figure, and why a 22% flag rate into a surface with 23 reachable rows is a cost rather than a control. State in `docs/increment-observation.md` that the median the reader computes is over recorded (non-zero) increments, not over all of a package's uploads (1,124 of 2,396 deltas are exactly zero and are never recorded), and say the same beside the 5× figure in the master plan so it is not read as the plan's all-uploads "median of 0". Update `docs/increment-observation.md` with the release-snapshot-versus-upload-history finding, since it is the fact a reader most needs and it is currently written nowhere. Check `ARCHITECTURE.md` needs only the reader and index, and touch `AGENTS.md` only if a convention changed. Every `file:line` and every count must match the tree and this plan's execution notes; verify each rather than copying it. |

5a before 5b, since 5b consumes 5a's reader. 5c before 5d. 5e last, so it
documents what the run actually did. No two steps may run at once: they
share one worktree and both `tox` and `pre-commit` would trip over each
other.

## Risks and mitigations

- **The first write to the live ledger is the riskiest act in this plan.**
  It is 450 MB of shared curation state that other sessions write to, and
  this plan has never touched it. *Mitigation:* 5d is gated on an explicit
  yes; `--require-empty` makes a double run refuse; the recorder appends and
  supersedes nothing, proven idempotent in phase 4 across two runs over 400
  pairs with 60 rows before and after; the management session records the
  row count before and after. There is no rollback beyond deleting rows by
  `kind` and `observed_by`, which is why the assertion comes first.

- **The index creation touches the live ledger.** A bad DDL statement would
  affect it and every reviewer's copy, and a write-side DDL can meet a locked
  or read-only ledger, which is why it is kept off `open_ledger` and must
  tolerate failure.
  *Mitigation:* `CREATE INDEX IF NOT EXISTS` on an existing column, which
  adds no column and changes no row; the precedent is `ensure_note_table`;
  a test opens a ledger built without the index and asserts it appears. The
  management session runs that test against a copy of a real ledger's
  schema, not only a fixture.

- **Context becomes a flag by accident.** A median and a maximum next to a
  number invite a threshold, and the next reader may add one. *Mitigation:*
  decision 3 is stated in the rendering code's own comment; 5b carries a
  test that no comparison or sort key changed; `triage_driver.py` and
  `reviewability.py` stay untouched and criterion 7 asks that against the
  merge base.

- **A package's distribution is computed from pairs that are not ancestry.**
  The crawl pairs version-order neighbours, so a distribution can include
  the delta between two uploads that were never parent and child, for
  instance across an epoch change. *Mitigation:* the rendering says
  "measured upload pairs" rather than "changes", and 5e documents the
  limitation. Not fixable here: fixing it needs ancestry the archive does
  not publish.

- **The phase demonstrates itself on nothing.** The one known true positive
  has no ledger fingerprint. *Mitigation:* accepted and written down rather
  than worked around. 5b's tests use fixtures; the end-to-end check is that
  57 fingerprints gain a visible history, not that anacron does.

## Definition of done

Each item is falsifiable and the command is given where one settles it. Run
every one and report it as passed, failed or unchecked.

1. `divergulent/classify/ledger.py` defines `ensure_observation_kind_index`,
   `create_schema` and both review front-ends' startup call it, `open_ledger` does not, and
   `LEDGER_SCHEMA_VERSION` is unchanged. Each clause has its own check: grep
   the three call sites and confirm `open_ledger` has none, and
   `! git diff $(git merge-base develop HEAD)..HEAD -- divergulent/classify/ledger.py | grep -qE '^[+-].*LEDGER_SCHEMA_VERSION'` exits 0.
2. A ledger built without the index gains it when a front-end starts, and a
   locked or read-only ledger still opens, each asserted by a test.
3. The package-keyed reader returns rows in `debversion` order of `to_version`, skips a row whose
   `detail` will not parse, ignores `rule_version`, and honours
   `superseded_at`. One test per clause.
4. A fingerprint whose package has no recorded increment history renders
   byte-identically to `develop` in both front-ends — asserted by a test in
   each, not by inspection.
5. No threshold, flag, badge or sort-key change reaches either front-end:
   `git diff $(git merge-base develop HEAD)..HEAD` touches neither
   `divergulent/classify/triage_driver.py` nor
   `divergulent/classify/reviewability.py`, and no comparison function is
   added to `review.py` or `review_web.py`.
6. `python3 -I tools/source-size-ratchet.py` exits 0, and `test_review.py`
   and `test_review_web.py` are untouched by this branch.
7. No client-visible change: the branch touches none of
   `classify/classification_bundle.py`, `classify/export.py`, and changes
   none of `LEDGER_SCHEMA_VERSION`, `CATEGORY_ENUM_VERSION`,
   `NORMALISATION_VERSION`, `INCREMENT_VERSION`. Ask this against
   `$(git merge-base develop HEAD)`, never `develop..HEAD`.
8. The recorder refuses to run with `INCREMENT_VERSION != 1`, and
   `--require-empty` refuses a ledger already holding increment rows. One
   test each.
9. **After 5d:** the real ledger holds exactly 393 live increment
   observations: `select count(*) from observation where kind='increment' and observed_by='increment-crawl' and superseded_at is null`
   returns 393. That count is the binding criterion. The total row delta
   should also be 393 and is corroborating evidence: a difference that
   another rule's concurrent rows explain is investigated, not failed.
    Also **before 5d, against a copy of the real ledger, and again after:**
    `report`, `status`, `bundle` and a full `export` run and are reported;
    `bundle` is run with the same explicit `--generated-at` both times and the
    parsed payloads are compared (`classification_bundle.load(before).to_dict()
    == classification_bundle.load(after).to_dict()`), not the file bytes,
    because the gzip header carries the mtime and filename; that is what makes
    "no client-visible change" a measurement. Wall time for each command is
    recorded on both sides: `ledger.live_observations` is `SELECT *`, so every
    caller (`risk`, `reach`, `reviewability`, hence `bundle` three times over,
    `status` and the worklist) now materialises the 8.3 MiB of evidence; and an `import` of that export
    into a scratch ledger re-exports byte-identically, confirming none of
    them errors or miscounts on an observation whose fingerprint is absent
    from `fingerprints.sqlite` (336 of the 393 are). Expect the next export
    commit to grow one ISO-week shard by about 8.3 MiB.
10. **After 5d:** two figures, the second predicted in the execution notes
    before 5d so it is falsifiable: (a) how many of the packages with a
    recorded increment (a different population from finding 3's 121, measured
    separately) render a history through the new reader, and (b) how
    many of the 156 census blob fingerprints resolve to such a package. The
    survey's 57 is the fingerprint-keyed measure this phase exists to get
    away from, so it is not the bar.
11. The anomaly detector's declination is in `docs/plans/PLAN-patch-increments.md`
    with its measured flag rate and the 5× anacron figure, and the phase 5
    row no longer promises a detector.
12. The release-snapshot-versus-upload-history finding is stated in
    `docs/increment-observation.md`, and no fact about what an increment is
    keyed on is stated differently on two pages.
13. `pre-commit run --all-files` exits 0, checked by its exit status and not
    by reading its last lines. The suite's pass, skip and fail counts are
    recorded in the execution notes, as is every mutation total, each
    re-run by the management session rather than taken from a step's report.
14. The stale master-plan claims listed under *What the survey found* are
    corrected, and the phase 4 row carries its merge commit `aa93d70`.

## Execution notes

*(filled in as the phase runs)*

The gate's evidence, measured on 2026-12-28 AEDT and re-measured by the
management session: 0 increment observations in the real ledger; live
decisions 61,430 heuristic / 28,555 LLM / 424 human; no human decision since
2026-10-05; `observation` at 803,239 rows with one index. The corpus holds
one version per package across all 18,821, and its `anacron` is 2.3-43
against the malicious 2.3-46.

**The back brief was answered on 2026-12-29 AEDT, before 5a started.** All
three answers leave the step plan as written; what they settle is the
authority to run it.

1. *The live write.* Approved, so decision 5's first condition is discharged
   and 5d is an ordinary step rather than a gated one. Its second condition
   stands on its own: the management session still checks for a concurrent
   writer immediately before the run, and reports `observation`'s row count
   on both sides of it. The expectation is 803,239 to 803,632. A count that
   does not move by exactly 393 is a result to report, not to retry.
2. *Which front-ends.* Both, as 5b planned. The CLI's vertical cost was the
   argument for the web page alone, and it was not persuasive against the two
   reviewers disagreeing about what a blob's history looks like.
3. *The source-size baselines.* Raising them is approved if 5b's rendering crosses the headroom, which
   would widen issue #188 to both review front-ends for a second time; 5b
   reports both final line counts either way, and #188 is touched only if a
   baseline really moved.

The phase cannot demonstrate itself on the plan's own true positive, and that
is recorded as a limit rather than worked around: anacron 2.3-46 never
reached trixie, so the corpus will never hold its fingerprint. Adding it to
the corpus was offered and declined, because the corpus's value is that it is
an unedited release snapshot. The reachability criteria therefore prove
themselves against a package the ledger does hold.

## Back brief

Answered before 5a started (see Execution notes):

1. **The live write (5d).** It is the one step that cannot be undone by
   dropping a branch, and decision 5 gates it. Confirm when it may run, and
   whether the management session should wait for a window when no other
   session is writing.
2. **Whether the context belongs in both front-ends or only the web one.**
   The CLI's is a terminal page where a distribution costs vertical space a
   reviewer may not want; the web one has room. Both is planned; one is
   defensible.
3. **Whether to raise the two source-size baselines again** or surface the
   distribution somewhere that is not at its threshold. Phase 4 raised them
   on Mikal's decision and this phase would raise them again, widening issue
   #188 further.
