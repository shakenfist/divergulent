# Patch increments: recovering per-upload change from a collapsed carried patch

## Why

divergulent's divergence axis counts the patches a source package carries. For
most of the archive that count is a fair proxy for "how much distro-only code
is here". For packages that set `single-debian-patch`, it is not: the whole
delta from upstream, however large and however old, is collapsed into one
`debian/patches/debian-changes`. The count is 1. By that measure such a package
reads as one of the *tidiest* in the archive.

The anacron backdoor (CVE-2026-159651, disclosed 2026-12-24) is what that blind
spot looks like when it is exploited. A malicious contributor's patch added
1,688 lines of upstream source — including a root code-execution backdoor — and
the package's carried-patch count did not move, because the change arrived as
*growth inside an existing patch* rather than as a new one.

This plan makes the per-upload change visible again. Successive versions of a
collapsed blob differ; diffing them recovers the increment the blob hides, and
with it a unit of analysis that is reviewable, fingerprintable, and comparable
against the package's own history.

The honest framing up front: **this narrows the haystack, it does not find the
needle.** Nothing in this plan flags a change as malicious. It makes an
anomalous upload conspicuous and its diff readable, and leaves the judgement to
the tiers that already exist.

## Grounding evidence (the anacron incident)

Measured 2026-12-25 against the captured source packages, one day after
disclosure. The capture, method and raw data are in the private
`divergulent-incidents` repository under
`incidents/2026-12-anacron-backdoor/`; the analysis is in that capture's
`analysis/divergulent-findings.md`.

### What the blob view showed

Running this project's own classifiers over `debian/patches/debian-changes` for
four versions spanning the incident:

| Version | Patches | Changed lines | Reviewability | Dangerous constructs |
|---------|---------|---------------|---------------|----------------------|
| 2.3-45 (clean) | 1 | 870 | large | 0 |
| 2.3-46 (backdoored) | 1 | 2,588 | large | 0 |
| 2.3-53 (backdoored) | 1 | 2,602 | large | 0 |
| 2.3-53.1 (reverted) | 1 | 1,193 | large | 0 |

Every version reads the same: one patch, `large`, no flags. Nothing
distinguishes the malicious upload.

Two of those columns are worth dwelling on, because they bound what this plan
can claim:

- **`scan_dangerous_constructs` returns zero flags on the real backdoor**, and
  the pattern table is not at fault. The change adds no exec primitive at all
  — grepping its added lines for the call shapes
  `xfork|execl\(|execve\(|popen\(|setuid\(|system\(` returns nothing (a bare
  `fork` or `system` matches added man-page and README prose, which is not code). It assigns `jr->command = data` and reuses anacron's own
  pre-existing, legitimate mail-`exec` path. There is no new dangerous
  construct to match. Widening the table would not have helped.
- **Staleness could never have helped.** Repology reports anacron `2.3` as
  `newest` in all 42 repositories carrying it. Upstream died in 2000 and Debian
  is the de-facto upstream. The version number was never going to move.

### What the increment view shows

Reconstructing each version's source tree (extract `anacron_2.3.orig.tar.gz`,
apply that version's `debian-changes`) and diffing consecutive trees. This
measures upstream-source change per upload and excludes `debian/` packaging
entirely, which is why several uploads read zero — they changed only packaging.

| Upload | Added | Removed | Changed |
|--------|-------|---------|---------|
| 2.3-45 → **2.3-46** | 1,502 | 186 | **1,688** |
| 2.3-46 → 2.3-47 | 5 | 2 | 7 |
| 2.3-47 → 2.3-48 | 0 | 0 | 0 |
| 2.3-48 → 2.3-49 | 0 | 0 | 0 |
| 2.3-49 → 2.3-50 | 0 | 0 | 0 |
| 2.3-50 → 2.3-51 | 25 | 15 | 40 |
| 2.3-51 → 2.3-52 | 1 | 1 | 2 |
| 2.3-52 → 2.3-53 | 0 | 0 | 0 |
| 2.3-53 → 2.3-53.1 | 183 | 1,221 | 1,404 |

Excluding the malicious and remedial uploads, anacron's upstream source changes
by a **median of 0 and a maximum of 40** lines per upload *within the window
above*. The backdoor upload changed 1,688, a ~42× outlier against that window.

**Phase 5 measured the full history and found this overstated.** Across all 48
of anacron's deltas the package also has uploads of 338, 332 and 105 lines, so
the backdoor is about **5×** its own record rather than 42×. The median of 0
holds. This is the difference between an obvious outlier and a merely large
upload, and it is the strongest single argument against the threshold rule that
phase 5 went on to decline.

The signal is therefore not absolute patch size, which says anacron is
permanently large and says it every single upload. It is **upstream-source
change per upload, scored against the package's own distribution.**

### How much of the archive this concerns

From the published trixie cache bundle (`cache-trixie.json.gz`, 37,591 source
packages):

- 18,854 packages carry at least one patch.
- 7,592 carry **exactly one** — 40.3% of everything patched.

A single patch is not the same as a collapsed blob; most single-patch packages
carry one genuine patch. **The census is measured, not estimated — and it cost
no fetches.** `divergulent/classify/corpus.py:279-281` already records
`patch_name` per `(source_package, version)`, so the question is one offline
query over the existing classification corpus
(`divergulent-reviews`' local `corpus/patches.jsonl`, 18,821 packages, 61,574
patch rows — `corpus/*.jsonl` is gitignored, so it is a curation-side
working file and not a committed artefact):

- **116 packages** carry exactly one patch whose name begins `debian-changes`.
  0.6% of patched packages; 1.5% of the 7,876 single-patch packages the corpus
  holds. Reproduced independently from `fingerprints.sqlite`.
- A further **38** packages are multi-patch but carry a `debian-changes` entry
  *alongside* real patches — a blob hiding among genuine patches, which is
  arguably the worse shape because the count looks healthy. Total population
  **154**.

An earlier estimate of ~200, from a biased sample of 1,524 cached API responses
(311 single-patch, 8 blob-shaped, 2.6%), over-stated it by ~1.8×. That sample is
recorded here only because reproducing it exactly confirmed where the number came
from; the HTTP value cache covers 3.9% of the single-patch population and is not
a census input.

The shape matters more than the number. This is a long-tail phenomenon, and the
tail is the worrying population — old, low-attention packages maintained in git,
which is exactly where a drive-by contributor meets a grateful maintainer. The
names make the point: anacron, oaklisp, tetrinetx, x2x, cachefilesd, filtergen,
vala-mode-el, emacs-async.

**116 is well below the ~200 this plan was scoped against, which triggered the
rescope its own success criteria demanded** (operator decision, 2026-12-25:
rescope and reorder rather than abandon). The consequence is the phase order
below: the cheap, certain wins come first, and the anomaly phase is gated on
whether the 154 are actually being read. The crawl itself is not gated — it
is a precondition of the gate, which tests evidence phases 1—4 produce. A population this small does not
justify building an archive-wide increment pipeline on momentum.

One intersection worth recording, because it bounds a related worry: of the 28
packages the anacron maintainer holds upload rights on or has uploaded to,
**anacron is the only collapsed blob**. The other 27 carry no patches at all or
carry genuine patch series. Written up in the capture at
`maintainer-sweep/blob-shape-intersection.md`.

## Design decisions

### Reconstruct and diff trees, never diff the patch files

Text-diffing two versions of `debian-changes` directly is noisy: a change in an
early hunk shifts the `@@` offsets of every later hunk, so a two-line edit can
present as hundreds of changed lines. The reconstruct-and-diff approach is
immune to this because it compares source trees, not diff text.

Where reconstruction is impossible, `fingerprint.normalise` already strips hunk
line numbers and file-header paths and is the fallback — but it is a fallback,
not the design.

### Look at content volume, not commit metadata

It is tempting to reach for a cheaper signal than reconstructing trees: flag the
commit itself, by its outside author, or by the mismatch between author and
committer. The anacron history says that would not work. Committing an outside
contributor's patch under the maintainer's own GPG signature is this
maintainer's *normal* workflow — across all 55 refs of the salsa repository he
did it three times: for an outside contributor's patch (2025-04-20), for the
backdoor (2025-12-15), and for a second outside contributor's patch
(2026-11-26), all signed with the same keyring-verified key. The backdoor
commit is indistinguishable in *form* from legitimate practice.

The two legitimate contributors are deliberately not named here. They have no
connection to the backdoor, and naming them in an incident document invites
precisely the inference the surrounding paragraph exists to refute. The
addresses are in the private capture, where the attribution work needs them.

(That verification is the parallel attribution work's, recorded in the capture's
`analysis/persona-attribution.md`: the key is bound to the maintainer via
keyring.debian.org, and it signed 84 commits from 2022-08-25 to 2026-12-24 with
no discontinuity around the backdoor, which retires the key-theft hypothesis.)

So there is no structural signal in the commit's shape — only in what the change
contains and how much of it there is. That is the argument for measuring
increments rather than metadata, and it is why no phase of this plan scores a
patch on who wrote it.

### The unit is the upload, and the plan says so

An increment is the difference between two *uploads*, not two commits. For
anacron they coincide: one commit, one upload. A maintainer who squashes several
commits into one upload still hands us a blob, just a smaller one. This plan
narrows the window; it does not eliminate it, and no phase should claim
otherwise.

### Observation, never verdict

An anomalous increment is recorded as an observation in the existing ledger,
alongside reviewability, reach, generated-content and the injection tripwire. It
never assigns a category, and no increment observation settles `security`.

Two precisions the survey forced here. `security` *is* settled today, by the
externally-corroborated CVE cross-reference — the documented narrow exception at
`docs/deterministic-rules.md:39-41`, implemented as `_record_external_cve` at
`divergulent/classify/record.py:141` and called at `:563-564` — so calling it unguessable is wrong as
written; what is unguessable is intent from structure. And `malicious` is not a
category at all: the enum is
`('packaging', 'documentation', 'bugfix', 'security', 'feature', 'unknown')`
(`divergulent/classify/triage.py:84`), plus `test` for the human tier. The two
design promises of the rule engine hold here unchanged.

### Curation-side only

Reconstruction needs every intermediate upload’s `.debian.tar.xz`, the orig
tarball it applies to and the `.dsc` that binds them, which means
snapshot.debian.org. That is slow, and it is not something a client run can do.
This belongs with the published-cache builder, computed once centrally, exactly
as staleness and divergence already are. Nothing in this plan changes what a
client *fetches* at runtime. Phase 2's survey corrected the stronger claim that
used to stand here: the bundle carries patch counts, not names, so phase 2 adds
an optional per-entry field rather than merely rendering what is already
published.

### Gate the crawl on shape, not on size

Fetching every version of every package is not affordable and is not needed.
The crawl is gated on the collapsed-blob shape, which is visible in the shipped
source package even though `debian/source/local-options` is not. Phase 2
shipped that predicate and it covers both opaque shapes, not just a series of
exactly one entry: `_OPAQUE_SHAPES` (`divergulent/cli.py:342`) treats
`single-blob` and `carries-blob` alike, so the crawl covers all 154 packages. Packages whose carried
patch is merely large are a candidate extension, deferred to Future work until
the blob population is done.

## Prerequisites

- The published cache bundle, for the package census (phase 1). Complete.
- The append-only ledger with observation support (patch-classification phase 3),
  for recording increment observations. Complete.
- `divergulent.http.HttpClient`, for every fetch this plan makes. Complete, and
  mandatory: the throttling incident recorded in the anacron capture's
  `maintainer-sweep/README.md` happened because a sweep bypassed it and read
  empty HTTP bodies as negative findings.

No new *Python* dependency: `python-debian` already parses a `.dsc` and
`tarfile`/`lzma` are stdlib. Reconstruction does need `dpkg-source`, from the
system `dpkg-dev` package, which the apt path already assumes and the CI
runner already has. snapshot.debian.org is a new *host* for the client
to be polite to. There is no shared per-host interval table: the intervals are
two inline dict literals, at `divergulent/cli.py:71` and
`divergulent/cli.py:825`. An unlisted host already gets
`min_interval = 1.0` s (`divergulent/http.py:35`), so snapshot is throttled to
1 req/s with no change at all. An entry is needed only to choose a different
rate, and the phase that adds one must say which and why.

## Phases

Reordered 2026-12-25 after the census came in at 116 (see above). The principle
is **certainty first**: the two phases that are cheap, and whose value does not
depend on anyone's later behaviour, land before the crawl that does.

| Phase | Focus |
|-------|-------|
| 1. **Census write-up & ground-truth fixture** | Publish the measured census as a findings doc, and land the anacron patch as the corpus's first real-world confirmed-malicious fixture. |
| 2. **Opacity signal** | Stop collapsed-blob packages scoring as *tidy*. A predicate over the patch names the source adapter already holds, published as a bundle field and surfaced on the divergence axis. No new fetching. |
| 3. **Increment reconstruction** | Fetch each upload's `.dsc`, `.debian.tar.xz` and orig tarball from snapshot, reconstruct trees with `dpkg-source`, compute per-upload upstream-source deltas. Offline-testable against recorded fixtures. |
| 4. **Increment review** | Make the increment the thing a reviewer reads, instead of the whole collapsed blob. Recorded as a ledger observation on the upload's blob fingerprint. |
| 5. **Increment reachability** | Record the increments into the real ledger and make one findable by package, not only by a blob fingerprint the corpus does not hold. Show the package's own distribution as context where its blob is reviewed. **The anomaly detector is declined** — see below. |
| 6. **Push audit** | Run `PUSH-AUDIT.md` over the accumulated diff of phases 1–5. |

**Why this order.** Phase 2 is the honest fix and is nearly free: these 116
packages currently score as low-divergence on patch count when the right word
for them is *opaque*. It needs none of the increment machinery, so if this plan
stalls after phase 2 the archive is still better described than it is today.
Phase 4 carries the benefit most likely to justify the work on review-effort
grounds — today, any upload that changes the blob at all sends the whole blob
back to be read, to adjudicate a change whose median size is two lines. It is
not a cost-of-queueing benefit: the queue and the ledger key on the
fingerprint, so an upload leaving the blob's normalised text unchanged already
reuses its verdict, permanently. Phase 4's survey measured this and corrected
the premise this paragraph was first written against.

**Phase 5 is explicitly gated**, and this is the lesson the census taught. Its
value is entirely contingent on a human or model actually reading a flagged
increment; a detector nobody reads is a cost, not a control. Before phase 5
starts, phases 1–4 must have produced evidence that these packages are being
reviewed at all. If they are not, phase 5 is declined in writing and the plan
closes at phase 4 — a smaller finished plan being worth more than a larger
abandoned one.

**The gate was tested on 2026-12-28 and its evidence split.** The machine
tiers are alive — 61,430 live heuristic and 28,555 live LLM decisions, both
with rows written that day, and 63 of the 156 census blob fingerprints carry a
live LLM verdict. Human review is not: 424 human decisions in all, **none
since 2026-10-05**, the monthly series running 169 in September and 8 in
October before stopping. Since the gate's own wording is "a human *or model*",
it is met by the model tier and failed by the human one.

Two findings then decided the shape of the phase. The real ledger held **no
increment observations at all**, so phase 4's machinery had never fed a
reviewer. And `corpus/fingerprints.sqlite` holds **exactly one version per
package** across all 18,821 — it describes trixie — while an increment is
keyed on the to-side blob of a *historical* upload pair. The two key spaces
meet at one point per package, so only 57 of phase 4's 393 increments have a
fingerprint the ledger holds. The detector's output would have been
unreachable before anyone decided whether to read it.

So the detector is declined and the phase re-aimed at reachability, which is
neither of the two outcomes this paragraph anticipated. What the declination
rests on is in phase 5's plan: a defensible rule flags 269 of 1,243 non-zero
uploads across 63 packages, only 23 of those flags reach a fingerprint the
ledger knows, the corpus carries no label beyond anacron so no false-positive
rate is measurable, and the malicious anacron upload is about 5× its own
package's record rather than the 42× this document first claimed.

Phase 1 is first because the others cannot be validated without it. An anomaly
detector with no known true positive cannot be calibrated, and the corpus's
malicious base rate is zero — which is also a standing gap for the LLM tier,
independent of this plan.

## Execution

| Phase | Plan | Outcome | Status | Merged |
|-------|------|---------|--------|--------|
| 1. Census write-up & ground-truth fixture | [PLAN-patch-increments-phase-01-census-fixture.md](PLAN-patch-increments-phase-01-census-fixture.md) | 116 single-blob and 38 carrier packages published as lists, not just counts; the anacron carried patch landed as the corpus's first confirmed-malicious fixture, with the zero-flag scanner miss asserted as a known gap. Closed out with one waived done-criterion and four review items carried to Future work. | Complete | 9c8fe7e |
| 2. Opacity signal | [PLAN-patch-increments-phase-02-opacity.md](PLAN-patch-increments-phase-02-opacity.md) | A four-valued `PatchSeriesShape` over the patch names the source adapter already held, published as an optional bundle key and rendered as *opaque* on the divergence axis, with a truncated series reported as unknown rather than clean. No new fetching and no change to the numeric score. Three review rounds followed; one found that `show` recomputed the shape without the API's count and so could report a short-rendered series as clean. | Complete | 0ac468b |
| 3. Increment reconstruction | [PLAN-patch-increments-phase-03-reconstruction.md](PLAN-patch-increments-phase-03-reconstruction.md) | A snapshot.debian.org adapter, tree reconstruction through `dpkg-source -x`, and a budgeted resumable crawl, which ran for 11 h 53 m over 153 packages and 4,102 uploads for 2.95 GB. 3,950 pairs measured: 2,396 deltas of which 1,124 are exactly zero, 1,380 moved origs, 173 errors — as re-measured after phase 4a's re-crawl, which the original figures of 2,366 / 1,107 / 203 predate. Two fail-open digest bugs were found by running it and fixed before it landed. The 64 MiB response cap became issue #184. | Complete | f6bb809 |
| 4. Increment review | [PLAN-patch-increments-phase-04-increment-review.md](PLAN-patch-increments-phase-04-increment-review.md) | The increment recorded as a ledger observation on the to-side blob and rendered in both review front-ends, with a page with no increment left byte-identical. 393 observations over 3,950 pairs, 8.3 MiB of evidence. The phase disproved its own decision 2: a revert restores an earlier blob exactly, so a fingerprint is not an identity across a history, and the recorder fails closed on it. Phase 3's `locations[0]` defect was found and fixed, recovering 30 of `ilisp`'s 35 pairs for 0 bytes fetched. | Complete | aa93d70 |
| 5. Increment reachability | [PLAN-patch-increments-phase-05-increment-reach.md](PLAN-patch-increments-phase-05-increment-reach.md) | | In progress | |
| 6. Push audit | - | | Not started | |

## Success criteria

* The archive-wide count of collapsed-blob packages is known and recorded, not
  estimated. **Met, 2026-12-25: 116 single-patch blobs plus 38 multi-patch
  blob-carriers.** The criterion's own trigger — far below ~200 → rescope or
  abandon in writing — fired, and the recorded decision is to rescope and
  reorder (see Phases).
* Collapsed-blob packages no longer score as low-divergence on patch count
  alone. A reader of `score`/`divergence` can tell an opaque package from a
  genuinely tidy one.
* The 154-package population is published as a list, not just a count, so the
  later phases have a work set and a reviewer has a reading list.
* The anacron carried patch is in the test corpus as a confirmed-malicious
  fixture, with its provenance and the CVE recorded, and the suite asserts what
  the pipeline currently does with it — including, truthfully, that the
  dangerous-construct scan returns zero flags.
* Increment reconstruction is deterministic and offline-testable: recorded
  fixtures, no live fetch in the test suite.
* Reconstruction failure degrades to *unknown*, never to "no change". A package
  whose orig tarball moved between uploads, or whose patch will not apply, is
  reported as unmeasurable and is not silently scored as quiet.
* ~~The anomaly observation fires on anacron 2.3-46 and does not fire on the
  seven benign uploads around it. The eighth upload in that window is the
  remedial 2.3-53.1, which changed 1,404 lines and which the baseline above
  excludes for the same reason it excludes the malicious one. A size-only
  threshold fires on it, so it is measured and reported separately rather than
  counted as a false positive.~~ Withdrawn: phase 5 declined the detector, and
  the corpus holds no anacron 2.3-46 to fire on.
* ~~The false-positive rate is measured against the census population before
  the observation is promoted, and stated. A threshold that flags a routine
  upload is not shipped.~~ Withdrawn, and unmeasurable on this corpus: there
  are no labels beyond anacron, so only a flag rate exists.
* Nothing in the client's runtime behaviour requires snapshot.debian.org.
* All fetching goes through `HttpClient`. There is no shared per-host interval
  table (see *Prerequisites*): snapshot.debian.org already receives the 1 req/s
  default, and an entry is added to one of the inline dicts only to choose a
  different rate. No sweep reads an empty body as a negative.
* The code passes `pre-commit run --all-files`.
* `docs/` describes the new axis; `ARCHITECTURE.md` and `AGENTS.md` are updated
  only if the shape of the system or a convention actually changed.

## Out of scope / honest boundaries

- **This does not detect malice.** It makes an upload conspicuous and its diff
  readable. The anacron increment is 1,688 lines; someone still has to read them
  and notice `jr->command = data`.
- **It does not recover commits.** Upload granularity only. A squashing
  maintainer defeats it partially, by design.
- **It does not help where the orig tarball moves between uploads.** Consecutive
  trees are then not comparable without separating upstream change from distro
  change, which is a different problem. anacron is the easy case — one frozen
  2000 tarball reused by every upload. Phase 3 must detect and report this case,
  not paper over it — it reconstructs the trees, so it is the first phase
  able to notice.
- **It says nothing about whether the LLM tier would have caught anacron.** The
  patch would have reached that tier — band `large`, new fingerprint — and the
  risk gate would likely rank a 2,588-line C change to a root cron daemon
  highly. Whether a model reading it notices the mailer redirect is untested.
  Phase 1 makes it testable; it does not answer it.

## Open questions

- ~~**Is ~200 right?**~~ **Settled: no, it is 116** (plus 38 multi-patch
  blob-carriers), measured offline against the existing corpus. The sample
  over-stated by ~1.8×. This drove the rescope recorded under Phases.
- ~~**Should the 38 multi-patch blob-carriers be treated the same as the 116?**~~
  **Settled: yes.** Phase 2 keyed the signal on "series contains a blob" and
  renders both shapes as opaque (`_OPAQUE_SHAPES`, `divergulent/cli.py:342`),
  while still reporting which of the two a package is. A healthy-looking count
  with a blob hiding among genuine patches is the worse shape, not a lesser
  one, so phase 3 crawls all 154.
- ~~**What is the right anomaly threshold, and is it per-package or global?**~~ **Settled: declined.** Phase 5 declined the detector in writing; the text below is kept as the question it was.

  anacron's baseline is median 0 / max 40, which makes 1,688 obvious. A package
  that routinely churns 500 lines per upload needs a different bar, and a
  package with only two uploads has no distribution to speak of. Phase 5's
  calibration has to answer this against the census, not against anacron alone.
- ~~**Does an increment deserve its own fingerprint namespace?**~~ **Settled:
  it needs no namespace, because it is not a decision.** Phase 4's survey found
  the ledger keys on a bare fingerprint with no version column
  (`divergulent/classify/ledger.py:306-323`), so the premise of the question —
  that increments and carried patches would share `(normalisation version,
  hash)` — did not describe the schema. An increment is recorded as an
  `observation`, which `divergulent/classify/record.py:9-14` already separates
  from a verdict, so verdict precedence is not reachable from it. It is keyed
  on the to-side upload's blob fingerprint, which distinguishes the uploads of
  a pair precisely because the blob changed between them — though not every
  upload of a whole history, since a revert restores an earlier blob exactly.
  Phase 4 measured that at two of 395 candidates and fails closed on it.
- **How many uploads back is worth crawling?** The full history of a 25-year
  package is many versions. A window (the current release's uploads, or the last
  N) may be enough to establish a baseline, and is much cheaper.
- **Does this generalise usefully beyond collapsed blobs?** Per-upload source
  deltas are well defined for every package. They might be a better unit of
  analysis generally, with blob packages merely where the gain is largest. Worth
  knowing, but not worth widening scope for. Phase 1 has now reported and did not
  answer it: the census counts series shapes, not per-upload deltas.

## Future work

- **Measure the blob predicate's recall.** Phase 2 measured its precision and
  found it exact by name, but also found thirteen patch names that contain
  `debian-changes` without beginning with it, three of them the sole patch in
  their series (`aspell-hu`, `intlfonts`, `javamorph`). Those three are what a
  collapsed delta renamed into a numbered series looks like, so the census is
  understated rather than overstated. Settling it needs the patch bodies, not
  their names: fetch those thirteen and check whether each is a whole-delta
  diff. Only then is it worth deciding whether the predicate should widen,
  which it should not do on names alone.
- Items declined across pull request #185's three review rounds, recorded here
  because they lived only in that pull request's comment thread, which is the
  one place nobody reads again. **Move `.dsc` parsing out of the snapshot
  adapter** into its own module — a module-boundary change rather than a
  defect, and better done when a second archive adapter exists to share it.
  **Restate the plan's amended done-criteria** in their amended form — declined
  because a plan is a dated artefact and the record of *why* a criterion
  changed is exactly the lesson-not-to-repeat the comment rule preserves.
  Earlier rounds' declines are also only in that thread. Neither blocks a
  later phase.
- **Stream a large response to disk** (issue #184). Two bounds stop a package
  being measured, not one: the 64 MiB buffered-response cap refuses 98 pairs,
  and the 256 MiB unpack bound fails a further 37, both in `mono` and
  `ncbi-tools6`. Neither package is wholly unmeasured — `mono` has 78 deltas
  and 53 moved origs recorded, `ncbi-tools6` 16 and 22.
- Items from pull request #174's final automated review, which arrived after
  the last commit and merged undispositioned (see phase 1's close-out notes):
  share the header/diff split rather than duplicating `record.py`'s copy; stop
  `tools/blob-shape/measure.py` surfacing a `ValueError` to the user as a
  traceback; test the sdist prune that keeps the backdoor patch body out of
  published artefacts; and either make the "1.5% of 7,876 single-patch
  packages" figure reproducible from committed evidence or state where the
  denominator comes from. None blocks a later phase.
- `show` and `score` disagree about a package's drift score once its series
  exceeds the patches API's 60-entry render cap, because `_show_command`
  counts the rendered list while every other caller reads the API's own
  `count`. Found while planning phase 3, correctly declined by phase 2 as
  pre-existing, and **filed as issue #179** rather than carried here as prose.
- Have `verify.py` spot-check the patch-series shape alongside the counts it
  already checks. Declined twice during phase 2 as a new verification surface
  rather than a defect, and recorded here because it was otherwise left in the
  pull request thread alone.
- Share a provenance loader once a second fixture needs one. Phase 1 declined
  this deliberately, on the grounds that one caller is not a pattern. Phase 3
  adds the second fixture directory, so this is now live rather than
  hypothetical.

- Extend from collapsed blobs to any package with a large carried patch, if
  phase 5's baseline proves useful on the blob population first.
- Distribution-layer propagation latency. Debian fixed anacron within hours;
  Ubuntu 26.10, Kali and Raspbian were still shipping affected versions a day
  later, and Ubuntu's install media freeze an affected binary permanently
  regardless of what the archive later does. A compromise outlives its own fix
  by however long the slowest consumer takes. No amount of patch-content
  analysis surfaces that, and it sits squarely inside this project's thesis
  about what the distribution layer hides — so it is worth a line in the docs
  even though it is not an increment problem. Evidence in the capture at
  `analysis/derivative-exposure.md`.
- Vendored-file detection: the anacron commit copied 601 lines of third-party
  code (ISC base64, glibc SHA-256) with attribution intact, and made exactly one
  substantive modification — `base64.c:50` uses a URL-safe alphabet while the
  RFC table copied into its own comment block 20 lines below still documents
  `62 = +, 63 = /`. A vendored file contradicting its own copied documentation is
  a zero-cost, high-precision check. Separable from increments; belongs with the
  deterministic rules.
- Cross-reference a patch's author against the bug it closes. The anacron persona
  filed #1120956 and then supplied its fix; "author of the patch is the submitter
  of the bug it closes, and both are new to the project" is derivable from data
  `bts.py` already fetches.
- Document anacron as the worked example for why staleness alone is not a safety
  signal — Repology calls it `newest` in all 42 repositories, on the day it
  shipped a root backdoor. This is a `docs/` change, not code, and is worth
  making regardless of this plan's fate.

Four items phase 4 decided against and recorded only in its own phase plan,
moved here so they outlive that file's eventual retirement:

- **A package and version column on `observation`.** It is the proper fix for
  the revert case phase 4 found — a fingerprint is not an identity across a
  history, so the recorder has to fail closed and refuse the second increment
  of a reverted blob. With the upload named on the row there would be nothing
  to refuse. It is a `LEDGER_SCHEMA_VERSION` change, which is why phase 4 ruled
  it out and phase 5 did not need it: the package and versions are already in
  the observation's `detail`, which is enough to read by but not to key on.
- **Credit for the settled part of a blob.** Phase 4's original premise was
  that a reviewer who has settled most of a collapsed blob should not re-read
  it when one hunk changes. The survey found the premise false as stated — the
  queue and the ledger key on the fingerprint, so an unchanged blob already
  reuses its verdict permanently — but the case where the blob *does* change
  remains, and nothing composes a verdict out of the part already judged.
- **Publishing increments to clients.** Phase 4 decision 11 kept them
  curation-side, and the bundle exporter's dropping of raw evidence is what
  enforces it. Whether a client should ever see an increment, or only a count,
  is unsettled and is a bundle-schema question.
- **Routing or prioritising by increment.** Phase 4 decision 12 made the
  reviewer-facing surface reporting rather than routing, and phase 5 declined
  the detector that would have fed a router. If increments ever drive queue
  order, that is the decision to revisit, and it needs the reachability
  problem solved first.

## Bugs fixed during this work

None yet. Issues to be aware of while planning:

- The open consistency issues on this repository (#160 source size ratchet,
  #163, #166 plan template, #167 security policy, #170 fork guards) are
  unrelated to this plan and should not be folded into it.

## Relationship to other plans

- **PLAN-patch-classification.md** (Complete, and **retired out of the tree** —
  read it with `git show 9f81851:docs/plans/PLAN-patch-classification.md`, and
  see its row at `docs/plans/index.md:35`) — this plan adds an observation to
  the ledger that plan built, and respects its two design promises. Those
  promises are live in the code, not only in the retired plan:
  `docs/deterministic-rules.md:33-45` and `divergulent/classify/rules.py:6-21`
  carry the rule-tier pair, and `divergulent/classify/record.py:6-19` carries a
  second, ledger-level pair — a flag is an observation, not a decision, and
  recording is idempotent. Phase 4 adds a new observation kind and is bound by
  that second pair.
- **PLAN-maintenance-health.md** — a sibling signal in intent: both ask whether
  a package is well-tended, this one of a single upload rather than of the
  package's era. **It is not in this tree.** The survey confirmed it is absent
  from `docs/plans/` and from `docs/plans/index.md`; it exists only on the
  `maintenance-health` branch, which is pushed (`origin/maintenance-health`
  exists) but not merged, and carries plan documents rather than helper code.
  The advice to reuse a shared baseline/corpus-delta helper from it is
  therefore unactionable until that branch lands, and phase 5 was not planned
  around it.
- **PLAN-release-1.0.md** (In progress) — unaffected. Nothing here changes the
  client's default behaviour in a way 1.0 depends on. Phase 2 does add an optional
  per-entry key to the bundle, deliberately without bumping either schema
  version, so an older client keeps accepting the bundle and reads the new field
  as unknown. That is the plan's only schema effect, and this plan should not be
  allowed to delay 1.0.

## Administration

Created 2026-12-25, in response to the anacron backdoor disclosure of
2026-12-24. The forensic capture that grounds it is in the private
`divergulent-incidents` repository, commits `bf95562` and `c872f15`.

## Back brief

Before executing any step of this plan, please back brief the operator as to
your understanding of the plan and how the work you intend to do aligns with
that plan.
