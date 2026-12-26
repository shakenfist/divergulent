# Phase 2 — Opacity signal

Planning effort: **high**. The phase turns on the scoring model and on a
published-schema change, both of which this project's template puts at high
effort, and the survey overturned the phase's stated mechanism.

## Scope

**In.** Make a collapsed-blob source package distinguishable from a genuinely
tidy one wherever divergulent reports divergence:

- a shape predicate over the patch names `DebianPatchesSource.summary()`
  already holds, with no new fetching;
- a `shape` field on `DivergenceSummary`, four-valued, carrying *unknown*
  honestly;
- that field published as an optional per-entry key in the cache bundle, and
  read back such that an old bundle means *unknown* and never *no blob*;
- the shape rendered in `divergence`, `score` and `show`, in text and JSON;
- `docs/` describing the new axis; `ARCHITECTURE.md` updated, because the
  bundle's entry shape genuinely changes.

**Out.**

- **Any change to the numeric score.** See decision 4 — this is the one a
  reviewer is most likely to want changed.
- Anything needing snapshot.debian.org, tree reconstruction or per-upload
  increments. That is phase 3.
- The reviewability band and the ledger. The survey established they are not
  the route to this signal; see *What the survey found*.
- The curation web review interface. It renders per-patch badges, not
  per-package counts, so there is nothing there for this signal to attach to.
- Re-measuring the census. Phase 1 measured it; this phase reads its output.

## What the survey found

A sub-agent verified the master plan's phase-2 premises against `develop` at
`9c8fe7e`, and the management session re-ran the load-bearing ones. **The
phase's stated mechanism was wrong in two ways**, which is the highest-value
thing this survey produced.

### The bundle does not carry patch names, so the predicate is not free

The master plan describes phase 2 as "a predicate over data already held" with
"no new acquisition", and says nothing in the plan "changes what a client does
at runtime beyond rendering what the bundle already carries"
(`PLAN-patch-increments.md`, phase table and *Curation-side only*).

The bundle carries counts, not names. The builder writes exactly four keys per
entry (`divergulent/cli.py:715-722`), and the reader reconstructs a
`DivergenceSummary` from them (`divergulent/sources/bundle_backed.py:33-49`),
which has no name field (`divergulent/sources/debian_patches.py:46-52`).
Re-verified directly against `~/.cache/divergulent/cache-trixie.json.gz`: all
**37,591 entries** hold exactly `format`, `state`, `total`, `version`, and no
entry contains a patch name. anacron reads
`{'format': '3.0 (quilt)', 'state': 'patched', 'total': 1, 'version': '2.3-43'}`
— indistinguishable in shape from a genuinely tidy one-patch package.

The names *are* in hand one layer up: `_interpret()` takes them from the API
response (`divergulent/sources/debian_patches.py:177`) and `summary()` returns
only the count. The bundle builder calls that same `summary()`
(`divergulent/cli.py:713`) and discards them. So **no new fetch is needed, but a
new bundle field is** — the claim "no new acquisition" survives, the claim that
the client merely renders what the bundle already carries does not.

### A reviewability penalty would not reach `score` or `divergence`

The phase table says the signal is "surfaced as a reviewability penalty".
`reviewability.classify(profile) -> str` is a pure function of one patch's
changed-line count (`divergulent/classify/reviewability.py:52-61`) with no
escalation mechanism, its only production caller records a per-**fingerprint**
observation (`divergulent/classify/record.py:407`), and the module itself
records that no client command imports `classify/`
(`divergulent/classify/reviewability.py:22`). The ledger's observation table is
keyed by fingerprint with no package or version column
(`divergulent/classify/ledger.py:346-348`), so a per-package signal has no home
there either.

A reviewability penalty is therefore curation-side and per-patch, while the
success criterion is about `score`/`divergence`, which are client-side and
per-package. **The mechanism in the master plan cannot satisfy the criterion in
the master plan.** This phase takes the divergence axis instead.

### Confirmed as stated

- `corpus.py:241-243` records `patch_name` per `(source_package, version)`.
- Patch count enters the score as `score += divergence.total * W_PATCH`, with
  `W_PATCH = 1` (`divergulent/score.py:39-44`), so a blob scores 1, or 3 when
  also behind. There is no penalty, modifier or opaque state;
  `DivergenceState` has only patched, clean, native and unknown.
- The category enum is as quoted (`divergulent/classify/triage.py:84`).
- The inline per-host interval dicts are at `divergulent/cli.py:70` and
  `divergulent/cli.py:785-786`.

### Corrected at source in this phase's close-out

Per the `next-phase` skill, the survey's false claims are corrected in the
master plan rather than only recorded here, in the close-out commit that
precedes this plan. A later step should not redo them:

| Claim | Was | Now |
|---|---|---|
| `min_interval` default | `http.py:37` | `http.py:35` |
| CVE cross-reference code | `record.py:544+` | `_record_external_cve` at `record.py:141`, called at `:562-564` |
| Deterministic-rules exception | `docs/deterministic-rules.md:36-38` | `:39-41` |
| `patches.jsonl` location | "in the reviews repository" | a local, gitignored file (`corpus/*.jsonl` is excluded) |
| Moving orig tarball | "Phase 2 must detect and report" | phase 3 — it needs reconstruction |
| Anomaly calibration | "Phase 3's calibration" | phase 5 |
| Baseline helper | "phase 3's baseline", "phase 3 must not be planned around it" | phase 5 |
| Per-host table | "the per-host table" (success criteria) | contradicted the plan's own finding that there is no shared table |
| "before phase 1 reports" | pending | it has reported |

Two further corrections are not line references. The release-1.0 bullet says
"Nothing here changes … the bundle's schema"; this phase adds a bundle field,
so that is now false and is amended. And the success criterion "does not fire
on the eight benign uploads around it" miscounts: one of those eight is the
remedial `2.3-53.1`, which changed 1,404 lines and which the plan's own
baseline explicitly excludes. A size-only detector would fire on it, so the
criterion as written is unmeetable; it is amended to name seven benign uploads
and the remedial one separately.

### Measured while planning

Two figures this phase needs, both computed offline during planning and both
reproducible:

- **The 60-name cap's blind spot is 27 packages.** The patches API renders at
  most 60 names (`divergulent/sources/debian_patches.py:196-205`, whose
  docstring documents it), so a "contains a blob" *negative* is unreliable for
  any package carrying more than 60 patches. Against the trixie bundle that is
  **27 of 18,854 patched packages, 0.14%**, and none of them is in phase 1's
  carriers list — consistent with never having seen their names. A
  "single blob" answer is unaffected, because a one-patch series is always
  rendered whole.
- **All 116 of phase 1's single-blob packages appear in the December trixie
  bundle with `total == 1`**, none missing and none with a different total.
  The June corpus and the December bundle agree on the pool.

## Decisions

1. **The signal is published in the bundle, not confined to `show` and
   `--classify`.** The alternative — surface it only where names are already
   available — needs no schema change and was tempting, but `score` and
   `divergence` on the default path read the bundle, and those are exactly what
   the success criterion names. A signal absent from the default ranked view is
   not a signal.

2. **The field is four-valued, not a boolean:** `single-blob`, `carries-blob`,
   `no-blob`, `unknown`. The master plan's open question — key on "series is one
   blob" or "series contains a blob" — is answered *both*, as distinct values,
   because phase 1's findings argue the carriers are the worse shape (a healthy
   count hiding a blob) and separating them costs one comparison.

3. **`unknown` is load-bearing and must never collapse to `no-blob`.** Two
   sources: a truncated name list (the 27 packages above), and an old bundle
   without the key. This is the project's standing rule that a failed
   measurement degrades to unknown rather than to "nothing here", and it is the
   specific error this session made repeatedly yesterday — reading a clean
   negative from a path that could not have produced a positive. A package with
   more than 60 patches and no blob among those rendered is `unknown`, not
   `no-blob`.

4. **This phase changes no number in the score.** The output stops *consisting
   of* the patch count, but the count itself and the ranking are untouched.

   This is the decision a reviewer is most likely to argue with, so the
   reasoning in full: a weight would have to be invented. The honest content of
   this signal is "this package's divergence is unmeasured", not "this
   package's divergence is large" — we know the series is opaque, and we know
   nothing whatever about how much is inside it. anacron carried 870 changed
   lines when clean and 2,588 when backdoored, and scored 1 both times; a
   weight of 5, or 50, would have been equally arbitrary on both. Phases 3 to 5
   produce an actual magnitude, and weighting is the natural thing to do *then*,
   against a measured number. Shipping a guessed weight now would also be the
   first time this project presented a heuristic as a measurement, which its
   success criteria forbid in terms ("does not cry wolf"). Recorded as an open
   question for phase 5.

5. **No schema version bump.** `divergulent/cli.py:113` rejects a whole bundle
   when either `SCHEMA_VERSION` or `CACHE_SCHEMA_VERSION` differs, so bumping
   for one optional key would push every older client onto live querying — a
   large, self-inflicted load on sources.debian.org for a cosmetic gain. The
   reader already uses `.get` (`bundle_backed.py:48`), so an absent key is a
   miss by construction; decision 3 makes that miss mean `unknown`.

6. **The predicate matches `debian-changes` as a basename prefix, and phase 1's
   "upper bound" hedge is retired with evidence.** Phase 1 deferred the prefix
   boundary to this phase. Measured offline over the 61,574-row corpus: **27
   distinct `debian-changes*` basenames** — `debian-changes` (124 rows),
   `debian-changes.patch` (7), and 25 version-suffixed
   `debian-changes-<version>` at one row each, one of those also
   `.patch`-suffixed; 156 matching rows over 154 packages. Every one
   is dpkg-generated in shape; there is no hand-written false positive such as
   `debian-changes-to-upstream-foo.patch`. A tighter anchored regex would
   reject nothing that `startswith` accepts, since a version suffix and
   arbitrary text are indistinguishable after the hyphen. So `startswith` on
   the basename stays, now measured rather than assumed, and step 2e updates
   the findings document to say so.

7. **Shape is only reported for `PATCHED` packages.** A native or clean package
   has no series to collapse; it is recorded `no-blob`, which is true and
   uninteresting, and the renderers stay silent about it. `UNKNOWN` state gives
   `unknown` shape.

8. **The text views stay quiet by default.** JSON always carries `shape`. The
   text tables mark a row only for the two **positive** findings,
   `single-blob` and `carries-blob`, so the exception is what catches the eye
   across 18,854 patched packages. (Amended during 2d: this decision first said
   "when the shape is not `no-blob`", which would have marked `unknown` too.
   Since no published bundle carries the field yet, every entry currently reads
   `unknown`, so that rule marked all 37,591 packages -- noise that teaches a
   reader to ignore the signal, and a breach of done-criterion 7.) The word
   chosen is *opaque*; nothing in the rendering may imply intent, and
   `malicious` appears nowhere.

## Step plan

Steps run **sequentially** — 2a through 2d all touch the shared worktree and
each runs the test suite, and 2c consumes 2a's field.

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 2a | high | opus | none | Add `PatchSeriesShape` (enum: `single-blob`, `carries-blob`, `no-blob`, `unknown`) and a `shape` field to `DivergenceSummary` in `divergulent/sources/debian_patches.py:46-52`. Populate it in `summary()` from the names `_interpret()` already returns at `:177` — **no new fetch**. The predicate is `basename.startswith('debian-changes')`; one name and it is a blob gives `single-blob`, several names with a blob among them gives `carries-blob`. The critical case: `_patch_count()` at `:196-205` documents that the API renders at most 60 names, so when `info['count'] > len(names)` and **no** blob is among the names rendered, the answer is `unknown`, never `no-blob` — a blob that *is* seen is still certain. Non-`PATCHED` states follow decision 7. Read decisions 2, 3, 6 and 7 of `docs/plans/PLAN-patch-increments-phase-02-opacity.md` first. Commit subject: "Detect a collapsed patch series." |
| 2b | high | opus | none | Test the predicate offline in `divergulent/tests/`, following the existing fixture idiom. Cover all four values; the single-blob case; the carriers case; **both** truncation cases (over-cap with no blob seen → `unknown`, over-cap with a blob seen → `carries-blob`); and the 27 real basename shapes from decision 6, which are `debian-changes`, `debian-changes.patch`, and version-suffixed forms such as `debian-changes-1:3.42-1` and `debian-changes-1.3.9-6.1.patch` — note the epoch colon and the double suffix, both real. No network. Then mutation-check it: on a **copy** outside the checkout, break the predicate three ways (drop the truncation guard so an over-cap negative returns `no-blob`; change `single-blob` to apply when several names are present; drop the basename split so a path like `debian/patches/debian-changes` is matched differently) and confirm a named test fails for each. Restore from the copy, never `git checkout`. Each mutant under `timeout`. Report the mutation script's path. Commit subject: "Test collapsed-series detection." |
| 2c | high | opus | none | Publish the shape. Builder: add `'shape': summary.shape.value` to the per-entry dict at `divergulent/cli.py:715-722`. Reader: read it in `divergulent/sources/bundle_backed.py:33-49`, where an absent key **must** yield `PatchSeriesShape.UNKNOWN`, not `no-blob` (decision 3) — an old bundle has not told us there is no blob, it has not been asked. **Do not touch `SCHEMA_VERSION` or `CACHE_SCHEMA_VERSION`** (decision 5): `divergulent/cli.py:113` rejects the entire bundle on a mismatch. Test both directions, including a fixture bundle with no `shape` key asserting `unknown`. Commit subject: "Publish the collapsed-series shape." |
| 2d | medium | sonnet | none | Render it. `divergence`: JSON rows at `divergulent/cli.py:553-560` always carry `shape`; the text table marks a row only when shape is not `no-blob` (decision 8). `score`: JSON at `:680`, text row at `:687`, same rule. `show`: text at `_render_show` `divergulent/cli.py:1184` near the patch line at `:1194`, JSON at `_show_command` `:1249`. Use the word *opaque*; nothing may imply intent, and the string `malicious` must appear nowhere. Add CLI tests asserting the quiet default (a `no-blob` package's text row gains nothing) and the marked exception. Commit subject: "Show when a patch series is opaque." |
| 2e | medium | sonnet | none | Retire phase 1's "upper bound" hedge with the measurement in decision 6. Update `docs/plans/PLAN-patch-increments-phase-01-findings.md` where it records the blob predicate's precision as unmeasured, and `tools/blob-shape/README.md` if it repeats the caveat. Re-derive the 27 basenames yourself from `../divergulent-reviews/corpus/patches.jsonl` (61,574 rows, local and gitignored) rather than trusting this plan's figures, and **reconcile the row/package gap**: the basename scan finds more matching rows than the census has packages, so determine whether some package carries several `debian-changes*` entries or whether a package appears at several versions, and state which, naming the package. Do not change `measure.py` or the committed results JSON. Commit subject: "Measure the blob predicate's precision." |
| 2f | medium | sonnet | none | Document the axis. `docs/what-is-divergulent.md` already has a section on why being up to date is not being safe, added in phase 1; add the opacity axis near the two-axes discussion, explaining that a collapsed series makes the divergence count an artefact rather than a measurement, and that divergulent reports it as opaque rather than guessing its size (decision 4). Update `docs/usage.md` for the new output field. **`ARCHITECTURE.md` must be updated** — the bundle's per-entry shape changes, which is exactly what that file is for. Touch `AGENTS.md` only if a convention changed; adding a field is not a convention. Commit subject: "Document the opacity axis." |

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| An over-cap negative is published as `no-blob`, so a carrier reads as clean — the exact class of error this session made four times yesterday. | Decision 3 makes it `unknown`; 2b mutation-tests the truncation guard specifically, and the management session reproduces that mutant before committing. |
| The bundle field is read as `false` by an old client rather than absent, silently mislabelling 37,591 packages. | 2c tests a fixture bundle with no `shape` key and asserts `unknown`. The management session reads that test, not the report of it. |
| A schema bump slips in and pushes every client to live querying. | Decision 5; the definition of done greps both constants for an unchanged value, and `git diff` over `divergulent/bundle.py` must be empty. |
| The rendering implies the package is malicious, or carries the word. | Decision 8; the definition of done greps the diff for `malicious` and the management session reads the chosen wording rather than approving it from a summary. |
| The signal is added but nothing in the default ranked view shows it, repeating the mechanism error the survey caught. | The definition of done runs `divergence` and `score` against this host and requires anacron's row to be visibly marked, from the bundle, with no network. |
| Phase 1's known-miss framing is weakened while 2e edits the findings document. | 2e may only add the precision measurement; the definition of done requires the known-miss paragraphs to be unchanged (`git diff` scoped to those lines). |

## Definition of done

Every item is falsifiable and is run, not ticked. Phase 1 breached its own
`AGENTS.md` criterion because a review commit legitimately changed a file the
criterion froze; the items below say which files are **expected** to change.

1. `DivergenceSummary` carries a four-valued `shape`, and
   `python3 -c` over the live anacron entry reports `single-blob`.
2. The predicate returns `unknown`, not `no-blob`, for a package with
   `count > len(names)` and no blob among the names rendered. Asserted by a
   named test, and that test fails when the guard is removed on a copy.
3. `tox -epy3` passes, with the new test count recorded in the execution notes.
4. `grep -n "SCHEMA_VERSION" divergulent/bundle.py` shows both constants still
   `1`. (Amended during 2d: this also required the whole file to be unchanged,
   which conflated "the schema did not move" with "the file was not touched".
   That file's own docstring documented the per-entry keys, so leaving it alone
   would have left a false statement about the very field this phase adds. The
   docstring now names `shape` and says an absent key means unknown; no code
   and neither constant changed.)
5. A bundle fixture without a `shape` key yields `UNKNOWN` for every entry,
   asserted by a named test.
6. `divergulent divergence` and `divergulent score` run **with no network
   access** against a bundle that carries the field, and anacron's row is
   marked opaque in both. Recorded with the command and its output.
   (Amended during 2d. This first said "against the published bundle", which
   cannot pass and never could: the published bundle was built before the field
   existed, so anacron reads `unknown` there and is *correctly* left unmarked
   until a bundle is rebuilt and republished. The criterion is meant to prove
   the signal reaches the default ranked view, which a locally written bundle
   proves without a republish; the republish is an operational step outside
   this phase.)
7. A `no-blob` package's text row is byte-identical to its output before this
   phase, so the default view did not get noisier. Checked by diffing the
   output of the two builds for one such package.
8. `git diff develop -- '*.py'` contains no occurrence of `malicious`, and
   `divergulent/tests/test_review_web.py` is unmodified. (Amended during 2d:
   this first covered the whole diff, which is self-defeating -- the planning
   prose discusses the confirmed-malicious fixture, so the document stating the
   rule broke it. Ten occurrences, all in plan files, none in code. What the
   criterion protects is code and user-visible output.)
9. `docs/what-is-divergulent.md` and `docs/usage.md` describe the axis;
   `ARCHITECTURE.md` records the new bundle entry key. **These three are
   expected to change.** `AGENTS.md` is expected **not** to change; if a step
   finds a convention it must record, that is a departure and goes in the
   execution notes with the reason, rather than a silent breach.
10. `docs/plans/PLAN-patch-increments-phase-01-findings.md` no longer calls the
    predicate's precision unmeasured, and its known-miss paragraphs are
    unchanged.
11. The gap between matching rows and census packages is explained in
    writing, naming the package responsible. (Amended during 2e: the planning
    figure of 155 rows was itself a miscount; a careful recount gives 156 rows
    over 154 packages, and 25 version-suffixed names rather than 24.)
12. `pre-commit run --all-files` reports no failures.
13. No step added a network call: `git diff develop` introduces no new URL and
    no new `HttpClient` call site.

## Execution notes

Filled in as the phase runs: steps taken out of order, decisions that changed,
CI links and results, and the date with its timezone.

- Review departure, 2026-12-26 (+1100): `AGENTS.md` changed despite done-criterion 9,
  to keep its summary() sentence true now that the shape comes from the same response.

- Planned 2026-12-26 (+1100). Phase 1 closed out in the preceding commit;
  its `AGENTS.md` breach was waived in writing and its undispositioned review
  items recorded as Future work rather than silently dropped.

- Back brief answered 2026-12-26 (+1100), before any step ran. All three
  gates were agreed as planned: no score weight in this phase, no schema
  version bump, and *opaque* as the rendered word. This session was also
  authorised to push the branch and open the pull request at the end of the
  phase.

- Step 2a left `show` reporting `unknown` for every package, because
  `_show_command` constructs its own `DivergenceSummary` positionally
  (`divergulent/cli.py:1231`) and `PackagePatches` carries no series count.
  This is 2d's to fix and is recorded here because the gap is invisible from
  2a's own diff: the field is populated correctly everywhere `summary()` is
  the source. 2d called `series_shape()` with no count, which reads a
  full-looking list as partial and so returns `unknown` at or above the render
  cap. The review found that insufficient: a series rendered short of its count
  **below** the cap still read as clean. Commit `2e0ce44` replaced it with
  `summary()`, which sees the API's own count and hits the cached series
  response, so `show` now answers from the same source as every other caller.

- Step 2d amended decision 8 and done-criterion 6 at source, both corrected
  above. The common cause is worth stating once: the field is new, so no
  bundle in existence carries it, and anything written as though a populated
  bundle were already in hand is wrong until one is rebuilt. Decision 8 would
  have marked every row; criterion 6 could not have passed at all.

- The marker goes on the last cell of a text row rather than in a column of
  its own, and that is forced rather than chosen: `_table` pads every column
  to its widest cell, so a new column or a wider cell anywhere else repads
  every row and breaks the quiet default. Only the right-stripped last cell
  can grow alone. Verified by rendering a table with and without a marked row:
  the header and every unmarked row are byte-identical.

- 2d also carried the shape into the two `--classify` views, which the step
  table did not ask for. Kept: those JSON views would otherwise have been the
  only ones missing it. They pass the rendered length as the count, which is
  sound because the apt path extracts the full series rather than a capped API
  response (`divergulent/sources/apt_patches.py:393`), so truncation cannot
  arise there.

- Step 2e inverted phase 1's caveat rather than merely retiring it. Precision
  is exact by name, as the step expected; but looking for the complement found
  thirteen names that contain `debian-changes` without beginning with it, three
  of them the only patch in their series. The counts are therefore lower bounds
  on the blob population, not the upper bounds phase 1 assumed. The findings
  document now names the three and the limit, and the master plan carries the
  body-level check as future work. The predicate is unchanged: a substring
  match would trade a measured undercount of three for an unmeasured
  false-positive rate.

- Implemented 2026-12-26 (+1100), all six steps in order, each one sub-agent at
  the row's model and effort, reviewed and committed from the management
  session. `tox -epy3` went from 1,389 passing on `develop` to **1,433 passing,
  1 skipped, 0 failed** at the push, and to **1,440 passing** by the merge after
  three review rounds added tests; the skip predates this phase. `pre-commit run
  --all-files` reports no failures on all seven hooks.

- Two figures in decision 6 were miscounted when this plan was written and were
  corrected before step 2e ran: 156 matching rows, not 155, and 25
  version-suffixed names, not 24. The row/package gap they were meant to pose
  as a question has a single cause, `libaudiomask`, which carries three
  version-suffixed entries in one series at one version.

## Back brief

Before executing any step, back brief the operator on:

1. **Decision 4 — no score weight.** This is the phase's most arguable call. If
   the operator wants a weight now rather than after phase 3 measures a
   magnitude, the step plan changes materially and `score.py` comes into scope,
   so this is agreed before 2a starts, not after 2d.
2. **Decision 5 — no schema bump.** The alternative is a bump plus a
   coordinated bundle republish. Cheap to agree now, expensive to undo once
   published.
3. **The rendered wording.** Decision 8 chooses *opaque*. Changing it after 2d
   means rewriting the tests and the docs in 2f, so it is worth a sentence up
   front.
