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
  — grepping its added lines for `execl|execve|system|popen|fork|setuid`
  returns nothing. It assigns `jr->command = data` and reuses anacron's own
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
by a **median of 0 and a maximum of 40** lines per upload. The backdoor upload
changed 1,688 — a ~42× outlier against the package's own history.

The signal is therefore not absolute patch size, which says anacron is
permanently large and says it every single upload. It is **upstream-source
change per upload, scored against the package's own distribution.**

### How much of the archive this concerns

From the published trixie cache bundle (`cache-trixie.json.gz`, 37,591 source
packages):

- 18,854 packages carry at least one patch.
- 7,592 carry **exactly one** — 40.3% of everything patched.

A single patch is not the same as a collapsed blob; most single-patch packages
carry one genuine patch. To separate them, 1,524 cached `patches` API responses
were sampled: of the 311 with exactly one patch, **8 had that one patch named
`debian-changes`** — 2.6%.

Scaled to trixie that is of the order of **200 packages**, not thousands.
That estimate is soft: the sample is whatever past runs happened to touch, which
skews toward one machine's installed set rather than the archive. Phase 1 exists
to replace it with a real census.

The shape matters more than the number. This is a long-tail phenomenon, and the
tail is the worrying population — old, low-attention packages maintained in git,
which is exactly where a drive-by contributor meets a grateful maintainer. The
sampled names make the point: anacron, oaklisp, tetrinetx, x2x, cachefilesd,
filtergen, vala-mode-el, emacs-async.

A ~200-package population is small enough that the per-upload crawl this plan
needs is affordable without any clever engineering, which is the main reason to
scope the work narrowly rather than build an archive-wide increment pipeline.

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
did it three times, for `cgoesc2@wgu.edu` (2025-04-20), the backdoor
(2025-12-15), and `Capitain_Jack@yahoo.com` (2026-11-26), all signed with the
same keyring-verified key. The backdoor commit is indistinguishable in *form*
from legitimate practice.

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
never assigns a category and never settles `security` or `malicious`, which
remain ungessable by construction (see `docs/deterministic-rules.md`). The two
design promises of the rule engine hold here unchanged.

### Curation-side only

Reconstruction needs every intermediate `.debian.tar.xz`, which means
snapshot.debian.org. That is slow, and it is not something a client run can do.
This belongs with the published-cache builder, computed once centrally, exactly
as staleness and divergence already are. Nothing in this plan changes what a
client does at runtime beyond rendering what the bundle already carries.

### Gate the crawl on shape, not on size

Fetching every version of every package is not affordable and is not needed.
The crawl is gated on the collapsed-blob shape — `series` containing exactly one
entry beginning `debian-changes` — which is visible in the shipped source
package even though `debian/source/local-options` is not. Packages whose carried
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

No new external dependency. snapshot.debian.org is a new *host* for the client
to be polite to, and needs an entry in the per-host interval table.

## Phases

| Phase | Focus |
|-------|-------|
| 1. **Ground-truth fixture & census** | Land the anacron patch as the corpus's first confirmed-malicious fixture, and replace the ~200 estimate with a real archive-wide census of collapsed-blob packages. |
| 2. **Increment reconstruction** | Fetch per-upload `.debian.tar.xz` from snapshot, reconstruct trees, compute per-upload upstream-source deltas. Offline-testable against recorded fixtures. |
| 3. **Baseline & anomaly observation** | Per-package change-rate distribution; record an observation when an upload departs from it. Calibrate the threshold against the census so it does not cry wolf. |
| 4. **Increment fingerprinting & verdict reuse** | Fingerprint increments so settled verdicts carry forward instead of the whole blob being re-queued on every upload. |
| 5. **Push audit** | Run `PUSH-AUDIT.md` over the accumulated diff of phases 1–4. |

Phase 1 is first because the other three cannot be validated without it. An
anomaly detector with no known true positive cannot be calibrated, and the
corpus's malicious base rate is currently zero — which is also a standing gap
for the LLM tier, independent of this plan.

Phase 4 carries the benefit most likely to justify the work on cost grounds
alone. Today every anacron upload produces a new fingerprint for the whole blob,
so the pipeline re-reviews ~2,500 lines to learn about a two-line change, and
does so forever. It is listed last because it depends on phase 2's increments
being trustworthy, not because it matters least.

## Execution

| Phase | Plan | Outcome | Status | Merged |
|-------|------|---------|--------|--------|
| 1. Ground-truth fixture & census | | | Not started | |
| 2. Increment reconstruction | | | Not started | |
| 3. Baseline & anomaly observation | | | Not started | |
| 4. Increment fingerprinting & verdict reuse | | | Not started | |
| 5. Push audit | - | | Not started | |

## Success criteria

* The archive-wide count of collapsed-blob packages is known and recorded, not
  estimated. If it is far below ~200, this plan is rescoped or abandoned in
  writing rather than built out on momentum.
* The anacron carried patch is in the test corpus as a confirmed-malicious
  fixture, with its provenance and the CVE recorded, and the suite asserts what
  the pipeline currently does with it — including, truthfully, that the
  dangerous-construct scan returns zero flags.
* Increment reconstruction is deterministic and offline-testable: recorded
  fixtures, no live fetch in the test suite.
* Reconstruction failure degrades to *unknown*, never to "no change". A package
  whose orig tarball moved between uploads, or whose patch will not apply, is
  reported as unmeasurable and is not silently scored as quiet.
* The anomaly observation fires on anacron 2.3-46 and does not fire on the eight
  benign uploads around it.
* The false-positive rate is measured against the census population before the
  observation is promoted, and stated. A threshold that flags a routine upload
  is not shipped.
* Nothing in the client's runtime behaviour requires snapshot.debian.org.
* All fetching goes through `HttpClient` with a snapshot.debian.org interval in
  the per-host table, and no sweep reads an empty body as a negative.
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
  2000 tarball reused by every upload. Phase 2 must detect and report this case,
  not paper over it.
- **It says nothing about whether the LLM tier would have caught anacron.** The
  patch would have reached that tier — band `large`, new fingerprint — and the
  risk gate would likely rank a 2,588-line C change to a root cron daemon
  highly. Whether a model reading it notices the mailer redirect is untested.
  Phase 1 makes it testable; it does not answer it.

## Open questions

- **Is ~200 right?** The estimate rests on a biased 1,524-package sample.
  Phase 1 settles it, and the answer decides whether phases 2–4 are worth
  building.
- **What is the right anomaly threshold, and is it per-package or global?**
  anacron's baseline is median 0 / max 40, which makes 1,688 obvious. A package
  that routinely churns 500 lines per upload needs a different bar, and a
  package with only two uploads has no distribution to speak of. Phase 3's
  calibration has to answer this against the census, not against anacron alone.
- **Does an increment deserve its own fingerprint namespace?** Reusing
  `(normalisation version, hash)` over increment text is the cheap option, but an
  increment is a different kind of object from a carried patch and conflating
  them in one table may confuse verdict precedence. Phase 4 decides.
- **How many uploads back is worth crawling?** The full history of a 25-year
  package is many versions. A window (the current release's uploads, or the last
  N) may be enough to establish a baseline, and is much cheaper.
- **Does this generalise usefully beyond collapsed blobs?** Per-upload source
  deltas are well defined for every package. They might be a better unit of
  analysis generally, with blob packages merely where the gain is largest. Worth
  knowing, but not worth widening scope for before phase 1 reports.

## Future work

- Extend from collapsed blobs to any package with a large carried patch, if
  phase 3's baseline proves useful on the blob population first.
- **Flag the collapsed-blob shape itself as a reviewability penalty.** Today
  these packages score as tidy on patch count; they are better described as
  opaque. This is a small, independent change that does not need the increment
  machinery, and could be lifted out of this plan if the census comes back small.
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

## Bugs fixed during this work

None yet. Issues to be aware of while planning:

- The open consistency issues on this repository (#160 source size ratchet,
  #163, #166 plan template, #167 security policy, #170 fork guards) are
  unrelated to this plan and should not be folded into it.

## Relationship to other plans

- **PLAN-patch-classification.md** (Complete) — this plan adds an observation to
  the ledger that plan built, and respects its two design promises. Phase 4
  changes what gets fingerprinted, which touches that plan's phase 1 work
  directly.
- **PLAN-maintenance-health.md** — a sibling signal. Both ask whether a package
  is well-tended; this one asks it of a single upload rather than of the
  package's era. Worth checking for a shared baseline/corpus-delta helper before
  phase 3 writes its own.
- **PLAN-release-1.0.md** (In progress) — unaffected. Nothing here changes the
  client's default behaviour or the bundle's schema in a way 1.0 depends on, and
  this plan should not be allowed to delay it.

## Administration

Created 2026-12-25, in response to the anacron backdoor disclosure of
2026-12-24. The forensic capture that grounds it is in the private
`divergulent-incidents` repository, commits `bf95562` and `c872f15`.

## Back brief

Before executing any step of this plan, please back brief the operator as to
your understanding of the plan and how the work you intend to do aligns with
that plan.
