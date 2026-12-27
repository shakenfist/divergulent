# Phase 4 — Increment review

Planning effort: **high**. The phase writes to the decision ledger, whose two
structural promises constrain what may be written and in what form; it touches
what the published classification bundle exports; and it decides where a new
kind of object lives in a schema that was not designed for it. The template
puts ledger-adjacent correctness and subtle category questions at high effort.

## Scope

**In.** Make the *increment* — the upstream source a single upload changed —
the thing a reviewer reads, instead of the whole collapsed blob:

- correct the orig-tarball naming defect phase 3 shipped, which costs 33 of
  the store's reconstructions, and re-measure the pairs it lost;
- emit the increment as text: a unified diff between two reconstructed trees,
  `debian/` excluded, bounded in size, suitable as input to
  `fingerprint.normalise`;
- join each increment to the blob fingerprint of its *to*-side upload, and
  record it in the ledger as an `increment` **observation** on that
  fingerprint;
- surface it where a reviewer meets the blob: when a fingerprint carries an
  increment observation, report the increment's size alongside the blob's and
  make the increment diff the thing offered for reading;
- document what an increment observation means, what bounds it, and what it
  does not claim.

**Out.**

- **Verdict reuse across uploads as a deduplication play.** This phase was
  scoped against the belief that every upload re-queues the whole blob. It
  does not: the queue and the ledger key on the fingerprint, so an upload that
  leaves the blob's normalised text unchanged reuses its verdict already, and
  permanently. Measured cross-package dedup is 1.02×, so an increment hash
  will almost never meet a verdict settled elsewhere. See *What the survey
  found*; the master plan's phase-4 row and two of its open questions are
  corrected at source in this phase's first commit.
- **Composing a verdict.** Nothing here derives a new blob verdict from an old
  blob verdict plus an increment verdict. No code composes verdicts today, and
  inventing that is a decision about category semantics, not about review
  surface area.
- **Any change to `NORMALISATION_VERSION`** (`classify/measure.py:48`, still
  1). The client hashes patch bodies with v1 to join the published bundle
  (`sources/debian_patches.py:104`), and the bundle carries no normalisation
  version, so a change is not detectable by an older client. Additive only.
- **Publishing increments to clients.** No new bundle key, no ledger schema
  bump, no `CATEGORY_ENUM_VERSION` change.
- **The 64 MiB and 256 MiB limits** (issue #184). Two packages, `mono` and
  `ncbi-tools6`, lose 135 pairs between them to those two bounds. The fix is a
  streaming fetch, which is self-contained and not this phase's subject.
- **Anomaly thresholds and baselines.** Phase 5, and still gated.

## What the survey found

Phase 4's section in the master plan was written before phases 1–3 executed
and its central premise is false. Each claim was verified against the tree;
the false ones are corrected in the master plan and `docs/plans/index.md` as
part of this phase's first commit, so this is a record of what was wrong and
not a list of corrections still to make.

| Claim | Where | Verdict | What is true |
|---|---|---|---|
| "the whole blob being re-queued on every upload" | `PLAN-patch-increments.md:262` | **False** | `verdict.queue()` (`classify/verdict.py:230-252`) returns fingerprints, and the `decision` table is keyed `fingerprint TEXT NOT NULL` with no version column (`classify/ledger.py:306-323`). An unchanged normalised blob keeps its verdict. |
| "does so forever" | `:270-272` | **False** | The fingerprint match *is* the permanent short-circuit. There is no TTL. What is absent is carry-forward for a *near*-unchanged blob. |
| `normalise` strips hunk numbers and header paths | `:152` | True | `classify/fingerprint.py:131-144`. It also drops the pre-diff header; path stripping is the default, so an identical hunk in different files merges. |
| `(normalisation version, hash)` is the fingerprint key | `:372-375` | **Half true** | The ledger keys on a bare fingerprint. The normalisation version lives only in the rebuildable index's `meta` table (`classify/measure.py:351-374`). `docs/deterministic-rules.md:58` overstates it. |
| `fingerprints.sqlite` is a separate store from the curation-side file | `:111` | **One file** | It is the derived patch→fingerprint index, deleted and rebuilt from `patches.jsonl`. It holds no verdicts. |
| PLAN-patch-classification is Complete with two design promises | `:455-458` | True, but **retired** | The file is not in the tree; read it with `git show 9f81851:docs/plans/PLAN-patch-classification.md`. Its index row is `docs/plans/index.md:35`. |
| `corpus.py:241-243` records `patch_name` | `:102` | **Stale lines** | The fact holds, now at `classify/corpus.py:279-281`. |

**The real cost, measured.** When a blob changes at all, its fingerprint
changes and the *entire* blob is reviewed again, with no credit for the part
already settled. The store's distribution is the argument for caring: of 2,366
measured pairs the median upstream change is 2 lines and the 75th percentile
53, against collapsed blobs that routinely run thousands of lines. anacron's
own backdoor upload is the unusual case at 1,688 lines of a 2,588-line blob.

**How much reuse already happens.** The survey fingerprinted
`debian/patches/debian-changes*` from the crawl's stored tarballs for the
1,217 consecutive pairs where both uploads have one: 685 (56%) already share a
blob fingerprint and so already reuse a verdict. Only 12 pairs re-queue with
no upstream change at all. This is a historical reconstruction in version
order rather than observed re-crawls, and the live index holds one version per
package (dated 2026-06-21), so re-queue-on-upload has never actually been
observed there.

**What phase 3 left to consume.** The store at
`divergulent-reviews/increments/increments.jsonl` holds 4,086 appended rows
resolving to 3,950 distinct `(source_package, from_version, to_version)` keys,
last row winning: 2,366 `delta`, 1,380 `orig-changed`, 203 `error`, 1
`no-pairs`, with 1,107 of the deltas exactly zero. Nothing in the package
reads it; only the crawl's own resume does (`tools/increments/crawl.py:175`).

**A defect phase 3 shipped.** `SnapshotSource.upload_files` takes
`locations[0]` as a file's name (`divergulent/sources/snapshot.py:257`), on a
docstring that says the locations "all describe the same bytes, so the first
is read for the name" — but also says "the file's name is what `dpkg-source`
needs". When snapshot publishes one hash under two names those statements
conflict, and the name chosen is not the one the `.dsc` declares. Measured:
`ilisp` stores `ilisp_5.12.0+cvs.2004.12.26.tar.gz` while its `.dsc` declares
`ilisp_5.12.0+cvs.2004.12.26.orig.tar.gz`, and `dpkg-source` fails with
`cannot fstat file`. Cost: 30 of `ilisp`'s 35 pairs, plus 3 more in `debmake`
and `icewm` from unrelated patch errors. It degrades to an error row rather
than a false zero, which is why phase 3's checks did not catch it.

**Issue #184 is wrong in two ways**, found while checking that phase 3's
deferred work was recorded. It says the 98 `refused` rows are "the entire
upload history of two packages"; the store shows `mono` with 78 `delta` and 53
`orig-changed` rows and `ncbi-tools6` with 16 and 22. It also names only the
64 MiB fetch bound, while a second limit — the 256 MiB unpack bound — accounts
for 37 further rows in those same two packages. Corrected as part of this
phase's first commit.

## Decisions

1. **An increment is an observation, not a decision.** The ledger's first
   structural promise, at `classify/record.py:9-14`, is that "a category
   verdict is a decision; a dangerous-construct flag is an observation." An
   increment
   describes the patch; it does not adjudicate it. It is therefore an
   `observation` row, and a package carrying one stays whatever category its
   blob was decided to be.

2. **It is keyed on the to-side upload's blob fingerprint, and that needs no
   schema change.** The `observation` table holds `fingerprint, kind, detail,
   evidence, observed_by, rule_version, observed_at, superseded_at` and has no
   package or version column. That looks fatal and is not: a blob whose text
   changed has a *different* fingerprint from the upload before it, so within a
   pair the fingerprint says which upload is meant. Where two consecutive
   uploads share a blob fingerprint there was no blob change to review, and the
   increment is not recorded — which is the same answer the queue already gives.

   **Corrected by 4c: this is not an identity across a whole history.** A
   revert restores an earlier blob exactly, so one fingerprint can be the
   to-side of two uploads carrying different increments. Measured at two of 395
   candidates — `nbd 1:3.26.1-4` reverting to `1:3.26.1-2`'s blob byte for
   byte, and `ocrmypdf 6.2.4-1` to `6.2.2-2`'s — both reproduced by the
   management session. The answer is to fail closed: a fingerprint already
   carrying a different live increment is reported and left alone, never
   superseded. Guessing which increment the key meant would make the ledger
   wrong about one of them, and a package/version column on `observation` is a
   schema change this phase ruled out.

   **What a reviewer actually sees, corrected by 4e.** Because the recorder
   refuses the second increment, only one row is ever live, so the reader's
   ambiguity note does not fire on the revert case — that path is there for a
   ledger holding several rows from some other source, not for this one. The
   reviewer of a reverted blob sees the increment recorded *first*, which may
   belong to the other upload, and the package and version pair on its size
   line is what says which. Earlier phrasing here and in the management
   session's reports said the ambiguity was rendered, which overstated it.

3. **The observation kind is `increment`.** The only kind in use today is
   `dangerous-construct` (`classify/rules.py:345`); the `heuristic` / `llm` /
   `human` vocabulary belongs to decisions, not observations, so there is no
   collision.

4. **`detail` carries the counts, `evidence` carries the diff.** `detail` is
   the human-readable summary — added, removed, changed, and the version pair.
   `evidence` holds the unified diff. The bundle exporter "drops all raw
   evidence" (`classify/classification_bundle.py:112-120`), so this choice is
   what keeps increments out of the published artefact without a schema
   change. A reviewer reading the ledger still gets the diff.

5. **Recording is idempotent, per the ledger's second promise.** An increment
   observation is reproducible from `(fingerprint, observed_by,
   rule_version)`, and the recorder must skip one that already exists live, as
   `record.py` does for dangerous-construct flags. A second run appends
   nothing.

6. **The increment diff is bounded, and the bound is recorded in the row.** A
   618,510-line increment exists in the store. Evidence that large has no
   review value and would bloat the ledger, so the diff is truncated at a
   stated line count and the row says it was truncated. A truncated increment
   is still worth having: its counts are exact even when its text is not
   complete, because the counts come from phase 3's measurement and not from
   the emitted text.

7. **The orig-name fix belongs to the crawl, not to the adapter's heuristics.**
   `upload_files` should report the names a hash is published under rather
   than choosing one, and the crawl — which has already fetched and parsed the
   `.dsc`, and so knows the declared name — should place the file under the
   name that `.dsc` declares. Guessing in the adapter would be a heuristic
   where an authority is available. `read_dsc_checksums` already returns a
   name-keyed mapping, so the authority is in hand.

8. **Phase 3's store is re-used, not re-crawled.** Only the pairs the naming
   defect lost are re-measured: `ilisp`'s 30 and, if its cause proves the
   same, the 3 in `debmake` and `icewm`. That is roughly 105 requests. The
   full 3,950-pair crawl is not repeated; it cost 11 h 53 m and 2.95 GB of
   snapshot.debian.org's bandwidth, and nothing in this phase changes what it
   measured.

9. **Increment text is produced by re-unpacking, not by storing trees.** The
   fetched archives are kept (2.9 GB); the unpacked trees are not, and should
   not be. A step that needs the text re-runs `dpkg-source -x` over the stored
   `.dsc`. This keeps the store's size flat and means the text is always
   derivable from recorded bytes.

10. **No increment is emitted for an `orig-changed` pair.** Phase 3 reports
    those rather than papering over them, and the reason stands: the two trees
    are not comparable without separating upstream change from distro change.
    1,380 of 3,950 pairs are in this state and they get no increment
    observation, which the documentation must say plainly.

11. **Nothing in the client changes.** No bundle key, no schema version, no
    change to what `score` or `show` report. The increment is a curation-side
    review aid. If it later earns a place in the published bundle that is a
    decision with a schema bump behind it, and a different phase.

12. **The reviewer-facing surface is reporting, not routing.** This phase makes
    the increment visible and readable where the blob is met; it does not
    change queue priority, reviewability banding, or which tier a fingerprint
    is sent to. Those are scoring changes, and changing them in the same phase
    that introduces the data would make the effect unattributable.

## Step plan

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 4a | medium | sonnet | none | Fix the orig-naming defect. `divergulent/sources/snapshot.py:230-265`: `upload_files` currently takes `locations[0]` for a hash's name and size. Change `UploadFile` to carry every name the hash is published under (keep `name` as the first, for callers that want one, and add the full tuple), and rewrite the docstring, which currently both says the first location may be read for the name and says the name is what `dpkg-source` needs — those conflict, and the conflict is the bug. Then in `tools/increments/crawl.py`, where files are placed into `files/<pkg>/<version>/`, choose the name the upload's `.dsc` declares: `snapshot.read_dsc_checksums` already returns a `{file name: {algorithm: digest}}` mapping, so the declared names are in hand once the `.dsc` is fetched, and the `.dsc` is fetched first because the crawl special-cases `is_dsc`. Fall back to snapshot's first name when the `.dsc` declares nothing matching. Add a test using the real `ilisp` case: one hash published as both `ilisp_5.12.0+cvs.2004.12.26.tar.gz` and `ilisp_5.12.0+cvs.2004.12.26.orig.tar.gz`, with the `.dsc` declaring the latter, asserting the placed path is the declared name. Do not go to the network. |
| 4b | high | opus | none | Emit the increment as text. `divergulent/reconstruct.py` computes counts by running `diff` with custom line formats (`_changed_lines`, around `:443`) and discards content; `TreeDelta` (`:110`) holds only `added`, `removed`, `binary_files`. Add a function that returns the *unified* diff of the same two trees under the same rules: `_EXCLUDED_FROM_TREE` (`debian`, `.pc`) excluded, binary files reported as names rather than bodies, truncated at a line ceiling that the caller passes and the return value reports as a flag. Do not change `TreeDelta` or any existing signature — this is an addition, and the counts stay the authority for size (decision 6). The output must be acceptable input to `classify.fingerprint.normalise`, so read `divergulent/classify/fingerprint.py:120-162` first and match what it expects to strip: hunk line numbers and file-header paths. Handle a file that is text on one side and binary on the other, a file with no trailing newline, and undecodable bytes — name each case in a test. Follow phase 3's whitespace rule: a whitespace-only line counts as changed, an empty line does not. |
| 4c | high | opus | none | Record increments into the ledger. Write a curation-side tool under `tools/increments/` that reads the store (`divergulent-reviews/increments/increments.jsonl`, schema at `tools/increments/crawl.py:201`, last row wins per `(source_package, from_version, to_version)`), and for each `delta` row with a non-zero change: re-unpack the to-side upload from its stored `.dsc` with `reconstruct.reconstruct`, take `debian/patches/debian-changes*` from it, fingerprint it with the existing v1 normalisation (`classify/measure.py`, `NORMALISATION_VERSION = 1` — do not alter it), produce the increment text with 4b's function, and append an `observation` to the ledger with `kind='increment'`, `detail` carrying the counts and the version pair, and `evidence` carrying the diff. Read `divergulent/classify/record.py:1-30` for the two structural promises and `divergulent/classify/ledger.py` for the observation API; recording must be idempotent on `(fingerprint, observed_by, rule_version)` exactly as the dangerous-construct path is. Skip `orig-changed`, `error` and zero-delta rows, and skip a pair whose two uploads share a blob fingerprint (decision 2). Report counts of each skip reason — a skip that produces the same output as a legitimate empty answer is a wrong answer, so make each reason distinguishable. The tool writes to the curation-side ledger and must not be importable as part of the client package's runtime path. |
| 4d | high | opus | none | Surface the increment where the blob is met. Find the reviewer-facing paths that report a fingerprint's size and content — `divergulent/classify/reviewability.py` for banding, and the triage surface in `divergulent/classify/triage_driver.py` (note `:321-323`, where a fingerprint with no index row is silently skipped, and `:480-485`, where oversized items route to a human) — and add, for a fingerprint carrying an `increment` observation, a report of the increment's size beside the blob's and a way to read the increment diff rather than the whole blob. **Do not change banding, queue priority or tier routing** (decision 12): this step reports, it does not route. Check whether any existing output is a published artefact before adding to it; `classification_bundle.py:112-130` exports every current verdict and drops raw evidence, and nothing here may change what a client receives. Add tests that assert the increment is shown when present and that the blob remains available, and one that asserts a fingerprint with no increment observation reports exactly what it does today. |
| 4e | medium | sonnet | none | Document the increment observation. Extend `docs/increment-store.md`, which phase 3 wrote, and add whatever `docs/` page the increment observation itself belongs on: what an increment is, that it is an observation and never a decision, that it is keyed on the to-side blob fingerprint and why that is unambiguous, that `orig-changed` pairs get none and why (1,380 of 3,950 pairs), that the diff is truncated past a line ceiling while the counts stay exact, and that nothing reaches a client. Correct `docs/deterministic-rules.md:58`, which overstates the fingerprint key as carrying a normalisation version when the ledger stores a bare fingerprint. Update `ARCHITECTURE.md` only if the component inventory actually changed, and `AGENTS.md` only if a convention did; a deep dive belongs in `docs/` with a pointer, per this repository's doc discipline. |

Steps run in sequence: 4b consumes 4a's corrected placement only incidentally,
but 4c consumes 4b's function directly, 4d consumes 4c's observations, and all
of them run `tox` and `pre-commit` in one shared worktree, which two
concurrent steps would trip over.

## Risks and mitigations

- **An increment observation is recorded against the wrong upload.** Decision 2
  rested on a blob fingerprint distinguishing one upload from another; if two
  uploads of one package share a blob fingerprint *and* have a non-zero
  upstream delta, the observation would be ambiguous. The survey measured 109
  pairs whose two uploads share one, all in multi-patch series. *Mitigation:*
  4c skips a pair whose uploads share a blob fingerprint, and reports the
  count; the management session checks that count against the survey's 109
  before committing. **This risk came true in a form the entry did not
  anticipate** — not two uploads of a pair sharing a fingerprint, which the
  skip covers, but a *revert* giving an upload the fingerprint of a
  non-adjacent earlier one, measured at two of 395 candidates. 4c fails closed
  on that too: the second increment is reported and refused rather than written
  beside the first. Measured at 106 same-blob skips against the predicted 109.

- **The ledger grows without bound.** 2,366 delta rows each carrying a diff as
  evidence, one of them 618,510 lines. *Mitigation:* decision 6's truncation,
  with the ceiling stated in the plan and the row flagging that it fired. The
  management session measures the ledger's size before and after 4c and
  reports both.

- **A client sees something new.** The strongest constraint in the phase.
  *Mitigation:* done-criterion 6 greps the diff for any change to the bundle
  exporter, the schema versions and `NORMALISATION_VERSION`, and the
  management session re-reads `classification_bundle.py`'s entry construction
  rather than trusting the grep.

- **4d changes scoring while claiming only to report.** Reporting and routing
  are adjacent in `triage_driver.py`. *Mitigation:* done-criterion 7 requires
  a test asserting that a fingerprint with no increment observation reports
  byte-identically to today, and the management session reads 4d's diff for
  any touched comparison or sort key.

- **Re-crawling `ilisp` hits the network for nothing** if the naming defect is
  not the whole cause of its 30 failures. *Mitigation:* 4a's test reproduces
  the failure offline from the two names first; the re-crawl runs only after
  that test passes, and is gated on Mikal's agreement in the back brief.

- **The increment text does not normalise.** `normalise` was written for patch
  bodies, not for tree diffs, and 4b's output might not survive it.
  *Mitigation:* 4b's own tests assert the round trip, and the management
  session reproduces one by hand against a real stored upload before 4c runs.

## Definition of done

1. `divergulent/sources/snapshot.py` no longer chooses a file name from
   `locations[0]`; `grep -n 'locations\[0\]' divergulent/sources/snapshot.py`
   returns nothing, and its docstring no longer contains both of the
   conflicting sentences quoted in *What the survey found*.
2. A test reproduces the `ilisp` two-name case offline and fails if the
   declared name is not the one placed. Verified by mutation: reverting the
   placement to snapshot's first name makes that test fail.
3. `ilisp`'s rows in the store read `delta` or `orig-changed` rather than
   `reconstruct-failed`, for at least 25 of the 30 pairs the defect lost.
   Checked by querying the store after the re-crawl.
4. `reconstruct.py` exposes a unified-diff function whose output
   `classify.fingerprint.normalise` accepts, demonstrated by a test that
   normalises a real stored upload's increment and gets a stable hash twice.
5. `TreeDelta`'s fields are unchanged, and no existing function in
   `reconstruct.py` changed signature. Checked with
   `git diff $(git merge-base develop HEAD)..HEAD -- divergulent/reconstruct.py`,
   against the merge base for the reason criterion 6 gives.
6. No client-visible change: the branch touches none of
   `classify/classification_bundle.py`, `classify/export.py` or the
   `LEDGER_SCHEMA_VERSION`, `CATEGORY_ENUM_VERSION` and
   `NORMALISATION_VERSION` constants. Any hit is justified in the execution
   notes or reverted. Ask this against the **merge base**, with
   `git diff --name-only $(git merge-base develop HEAD)..HEAD`, and not
   `develop..HEAD`: `develop` moves under a long-running branch, and the
   two-dot form then reports another branch's merged work as though this one
   had reverted it. It did so during this phase, naming four files the branch
   never touched.
7. A test asserts that a fingerprint carrying no `increment` observation
   produces the same reviewer-facing output as before the phase.
8. Recording is idempotent: running 4c's tool twice over the same store
   appends no second observation. Demonstrated by row counts before and after
   the second run.
9. Every skip reason in 4c is separately counted and reported, and the counts
   sum to the number of store rows not recorded.
10. The pairs skipped for sharing a blob fingerprint number within 10% of the
    survey's measured 109, or the difference is explained in the execution
    notes.
11. `docs/deterministic-rules.md:58` no longer claims the fingerprint key
    carries a normalisation version.
12. No fact about what an increment is, is stated differently on two pages:
    `docs/increment-store.md` and the new documentation agree on whether it is
    an observation, what it is keyed on, and that `orig-changed` pairs get
    none.
13. `pre-commit run --all-files` passes all hooks, and the test suite's
    pass/skip/fail counts are recorded in the execution notes — a criterion
    phase 3 set and did not meet.
14. The master plan's phase-4 row, its two phase-4 open questions, and the
    `index.md` row state what the survey found rather than the false premise,
    and issue #184 names both limits and no longer claims two whole package
    histories.

## Execution notes

Begun 2026-12-27 (AEDT).

**The back brief's four answers.** The `ilisp` re-crawl runs, but only once
4a's offline test reproduces the failure, so the network is spent on a fix
already proven. The truncation ceiling is **5,000 lines**, chosen to match
`REVIEWABILITY_OVERSIZED_LINES` in `divergulent/classify/reviewability.py`,
where the codebase already declares a diff past human review — a number the
tree can be checked against rather than one invented here. The increment
observation gets its own documentation page, with `docs/increment-store.md`
linking to it, because the store is curation-side crawl output while the
observation is ledger content with different readers. This session may push
and open the pull request.

**4a swept three more instances of its own defect.** The step's brief asked
only that the *placement* name stop being taken from the archive's first
location. Reviewing it showed `is_dsc`, `is_debian_tarball` and `is_orig` all
judging `name` alone, which is the same root cause one level down: with
`ilisp`'s tarball listed under its plain name first, `UploadFiles.origs` would
report the upload as having no orig at all. Only `is_dsc` has a production
caller and it degrades safely, so nothing observed was broken — but a
half-swept class is what the next review round finds. The properties now judge
across every name. Added by the management session, not the step's agent.

**The `ilisp` re-crawl cost the archive nothing.** Run 2026-12-27 after 4a, as
one package against the existing work directory rather than a fresh one, so
the by-hash store already held every file and the versions and srcfiles
responses were still inside their 24-hour and 30-day cache lifetimes. The run
reports **0 bytes fetched**: 35 pairs, 34 measured, 1 moved orig, 0 errors,
against 4 measured and 30 errors before. All 30 lost pairs came back, where
the plan's criterion asked for 25. The store's `reconstruct-failed` population
fell from 70 to 40 and its errors from 203 to 173; the pair count is unchanged
at 3,950. `ilisp`'s own distribution is 20 zero-change pairs of 34, with a
maximum of 13,580 lines.

Repairing the store needed the rows deleted, not merely re-crawled:
`reconstruct-failed` is not in `TRANSIENT_ERROR_PREFIXES`, so `read_done`
counts such a row as settled and a resume skips the pair. The 35 `ilisp` rows
were removed from `increments.jsonl` after a backup, which is the same repair
phase 3 used for its 53 mixed-digest rows.

**`debmake` and `icewm` do not share the defect**, which was checked rather
than assumed before re-crawling only `ilisp`. Their three `reconstruct-failed`
rows are genuine `dpkg-source` patch errors — `expected ^--- in line 2 of
diff`, and a failing `patch` invocation — and are unaffected by which name a
file is placed under. `icewm` separately carries four `fetch-failed: no file
list` rows, which a resume would retry because that prefix is transient.

**4c found the phase's yield is 393 observations, not 1,272.** Of 3,950 pairs,
1,272 are measured deltas with a non-zero change, and they divide as: 393
recorded, **764 with no blob on one side**, 106 sharing a blob fingerprint, 7
carrying several blobs, 2 conflicting. The reasons sum to 3,950 exactly against
the store, and the tool exits non-zero if they ever fail to. The 764 is the
figure worth carrying forward: the census identified these 154 packages as
collapsed-blob at *one* version in a June 2026 corpus snapshot, and their older
uploads predate the collapse. An increment can only be keyed where the blob
exists on both sides, so the reviewable population is smaller than the measured
one by a factor of three. About 79% of the blobless uploads are `Format: 1.0`,
which keeps the delta in a `.diff.gz`; the rest are native packages or
`3.0 (quilt)` uploads carrying no `debian-changes` patch.

**A correction to this note, made by 4e.** It first said `ilisp` was
`Format: 1.0` throughout. It is not: 13 of its 36 stored uploads are `1.0` and
23 are `3.0 (quilt)`, with a `debian-changes` blob from
`5.12.0+cvs.2004.12.26-9` on. The management session generalised "throughout"
from one `.diff.gz` seen in a single upload directory, and the claim reached
both this note and 4c's commit message. The measured format split is above;
`ilisp` is an example of a package that *changed* format mid-history, which is
the more useful thing about it.

The 106 same-blob skips sit 2.8% under the survey's measured 109, inside
criterion 10's 10%.

**Decision 2 was corrected at source rather than defended.** 4c found two pairs
whose to-side blob fingerprint already belonged to an earlier upload, and the
management session reproduced both: `nbd 1:3.26.1-4` restores `1:3.26.1-2`'s
blob byte for byte, 5,869 bytes to the same digest, with `-3` in between
changing it. The same shape in `ocrmypdf 6.2.4-1` against `6.2.2-2`. The
fingerprint therefore distinguishes the uploads of a pair but is not an
identity across a history. The code fails closed — a fingerprint already
carrying a different live increment is reported and left standing, never
superseded — and the claim is now stated that way in `classify/increment.py`,
in decision 2, and in the master plan's settled open question.

**Evidence volume, measured before anything was written for real.** 393
observations carry 8,742,996 bytes, the largest being 249,752 for `djview4
4.8-1..4.8-2` where the 5,000-line ceiling binds. All share one `observed_at`,
so `classify/export.py` would shard them into a single ISO week — the bucket
that observation traffic already forced down from a month. 8.3 MiB in one
shard is the cost, and it is the reason the ceiling exists.

**The real ledger was never opened.** `divergulent-reviews/corpus/ledger.sqlite`
is 450 MB of shared curation state, and another session was working in that
tree while this step ran — an adjudication server out of
`divergulent-wt-truncation-header`, with three corpus databases written minutes
earlier. 4c's step therefore ran only against throwaway ledgers in the session
scratchpad, and criterion 8's two-run idempotence check was demonstrated there:
393 rows before and after the second run, 0 superseded, 393 distinct
fingerprints. That satisfies what the criterion tests, which is idempotence,
without writing to state this phase does not own.

**4d was split, and the source-size ratchet is why.** The plan's row assumed the
increment could simply be shown where a reviewer meets the blob. It cannot
without a decision: `tools/source-size-ratchet.py` exits 1 when a file grows
past its baseline, and `tools/source-size-baseline` pinned
`divergulent/classify/review.py` at exactly 1755 lines and `review_web.py` at
exactly 1510, so neither could gain a line. Open issue #188 is about those two
files. The read side needed no answer and ran first; the integration waited.
Michael's decision was to raise the baselines and integrate, so `review.py` is
now baselined at 1790 and `review_web.py` at 1530 — the true counts, with the
ratchet exiting 0 against them.

The two baselined *test* files were left alone: every new test went into
`divergulent/tests/test_increment.py`, borrowing the front-ends' existing
fixtures rather than growing `test_review.py` or `test_review_web.py`. Decision
12 held — `triage_driver.py`, `reviewability.py`, `classification_bundle.py`,
`export.py` and all three version constants are untouched, and a shared-CSS
selector added for the web increment block was reverted so that a page carrying
no increment is byte-identical rather than merely similar.

**A version bump would make every recorded fingerprint read as ambiguous.** The
recorder keys its idempotence check on `rule_version` and nothing supersedes;
the reader deliberately ignores `rule_version`, because an increment measured
under an older rule is still the increment that was measured. Raising
`INCREMENT_VERSION` would therefore append a second row beside a live first one
and the reader would report the pair as ambiguous. Recorded rather than fixed:
no second rule version exists to test a migration against, and the right
behaviour is a question for whoever changes what an increment means.

**Verification at the end of the phase.** `tox`'s suite: **1,897 passed, 1
skipped, 0 failed**, from 1,702 at the start — the one skip is the pre-existing
`test_triage.AnthropicCallTestCase.test_caches_the_system_rubric_and_parses_usage`.
`pre-commit run --all-files`: all seven hooks, exit 0, checked by exit status
and not by reading its last lines. **29 mutants, 29 killed, every one re-run by
the management session** rather than taken from a step's report: 2 for 4a, 7 for
4b, 8 for 4c, 5 for 4d's read side, 7 for its integration. Each was killed by
the test that claims the guard it broke, and the restored tree was compared
against a pristine copy afterwards.

**A strictness change kept deliberately.** 4a now validates every location of
a hash rather than only the first, so a malformed later location fails the
upload where it was previously ignored. This was not asked for. It is kept
because the name a malformed location would have carried may be the declared
one, and failing with `malformed file info` is more honest than falling back
to a name `dpkg-source` cannot find and reporting `cannot fstat`. The first
crawl saw no malformed location in 4,102 uploads, so the stricter check is
inert against what the archive actually serves.

## Back brief

Before executing any step, back brief the operator on your understanding of
this plan. Three points need an answer first:

1. **The `ilisp` re-crawl.** Step 4a's fix is verified offline, but
   done-criterion 3 needs roughly 105 live requests to snapshot.debian.org to
   re-measure the pairs the defect lost. That is a live external host and
   needs an explicit yes.
2. **The truncation ceiling** for increment evidence (decision 6). The plan
   does not name a number. The store's distribution — p50 2 lines, p75 53, p90
   1,001, p99 15,267, max 618,510 — suggests a ceiling in the low thousands
   keeps every increment a human would read, but it is a judgement about what
   the ledger should be willing to hold.
3. **Where the increment documentation lives** (step 4e): extending
   `docs/increment-store.md`, or a new page beside it with the store page
   pointing at it.
