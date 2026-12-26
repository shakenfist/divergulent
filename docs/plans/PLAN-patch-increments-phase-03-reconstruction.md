# Phase 3 — Increment reconstruction

Planning effort: **high**. The phase adds a source adapter for a new external
host, shells out to Debian's own packaging tooling, and extracts untrusted
archives — the template puts external-format research and subtle correctness
at high effort, and this phase's output is the input every later phase scores
against.

## Scope

**In.** Recover, for a collapsed-blob source package, how much *upstream
source* each upload changed:

- a `snapshot.debian.org` source adapter: enumerate a source package's
  uploads, and fetch the `.dsc`, the `.debian.tar.*` and the orig tarball for
  each, through `HttpClient`;
- reconstruction of the source tree at an upload, by handing the `.dsc` to
  `dpkg-source -x`;
- the per-upload delta: consecutive reconstructed trees diffed with `debian/`
  excluded, reported as added, removed and changed line counts;
- detection of a moved orig tarball, reported rather than papered over;
- byte-exact offline fixtures for all ten captured anacron uploads, and a test
  that reproduces this plan's published table from them with no network;
- a resumable `tools/` crawl over the 154 opaque packages, spending a time
  budget rather than a fixed rate;
- running that crawl, and recording what it found.

**Out.**

- **Fingerprinting an increment, or reusing a verdict across uploads.** That is
  phase 4, and the open question of whether an increment deserves its own
  fingerprint namespace is phase 4's to answer.
- **Any threshold, any anomaly, any score.** That is phase 5, and phase 5 is
  gated. This phase produces numbers; it does not say which are surprising.
  No constant in this phase names a bound a delta is compared against.
- **Any ledger write.** No observation, no category, no verdict. The ledger's
  observations are keyed by fingerprint alone (see *What the survey found*),
  which is one of the reasons the output goes elsewhere.
- **Anything a client fetches.** No bundle field, no schema change, no new
  runtime request. Reconstruction is curation-side, as the master plan's
  *Curation-side only* decision says.
- **Widening the gate.** The crawl covers the shapes phase 2 shipped and
  nothing else; packages whose carried patch is merely large stay in Future
  work.
- **Issue #179** (`show` and `score` disagree above the 60-patch render cap).
  Recorded during this phase's planning, deliberately not fixed in it: it is a
  rendering bug on the divergence axis and shares no code with reconstruction.

## What the survey found

A sub-agent verified the master plan's phase-3 premises against `develop` at
`0ac468b`, and the management session re-read every load-bearing one. The
phase's mechanism survives intact — unlike phase 2's, which the survey
overturned — but **five of the master plan's statements about it are wrong or
incomplete, and two of those change what the phase must build**.

### Corrected at source in this phase's planning commit

1. **`.debian.tar.xz` alone cannot reconstruct anything.** The phase row
   (`PLAN-patch-increments.md:254`) and the *Curation-side only* decision
   (`:208`) name only the debian tarball. Reconstruction needs the orig
   tarball as well, and the `.dsc` that binds them — the plan's own evidence
   section already says so at `:67` ("extract `anacron_2.3.orig.tar.gz`, apply
   that version's `debian-changes`"). The two statements are corrected to
   match the evidence.

2. **The master plan says the snapshot crawl is gated; it is not.**
   `:132` reads "the snapshot crawl is gated on whether the 154 are actually
   being read". The formal gate at `:266-273` names **phase 5**, and requires
   phases 1–4 to have run first in order to produce the evidence the gate
   tests. Phase 3 is therefore a precondition of the gate rather than subject
   to it. `:132` is corrected to name the anomaly phase.

3. **The crawl's gate predicate is stated too narrowly.** *Gate the crawl on
   shape, not on size* (`:220`) says `series` containing "exactly one entry
   beginning `debian-changes`". The predicate phase 2 shipped is broader:
   `_OPAQUE_SHAPES` (`divergulent/cli.py:342`) treats `SINGLE_BLOB` and
   `CARRIES_BLOB` alike, so all 154 packages are in scope, not the 116. This
   also answers the open question at `:356-360` ("Should the 38 multi-patch
   blob-carriers be treated the same as the 116?") — phase 2 answered it
   *yes*, and the question is struck out with that answer recorded.

4. **The host-interval references have drifted.** `:237-238` cites
   `divergulent/cli.py:70` and `:785-786`; they are now `:71` and `:825`.
   Both still list only `sources.debian.org`, so the conclusion drawn from
   them held — an unlisted host gets `min_interval = 1.0` s
   (`divergulent/http.py:35`), verified.

5. **"No new external dependency" was unproven, and is now specific.**
   `:235` asserts it without saying what reconstruction needs. It needs no new
   *Python* package, but it does need `dpkg-dev` — `dpkg-source` is a system
   tool. That is recorded rather than left as a claim; see decision 1.

6. One line reference moved: the `security` exception's call site is
   `divergulent/classify/record.py:563-564`, not `:562-564`.

### The two findings that change what the phase builds

**The output has nowhere to go as the master plan describes it.** The plan
says an increment is "recorded as an observation in the existing ledger"
(`:190-205`). The ledger does support observations
(`divergulent/classify/ledger.py:484`, `append_observation`), but they are
keyed by **fingerprint alone** — the fields are `fingerprint`, `kind`,
`detail`, `evidence`, `observed_by`, `rule_version`, `observed_at`,
`superseded_at`, with no package and no version column. An increment is a
property of a *(package, version-pair)*, which that schema cannot express.
Separately, CI's cache build (`.github/workflows/build-cache.yml`) has no
ledger at all; only the classification build reads its committed export. So
"the builder computes it" and "the ledger records it" do not meet. Decision 9
resolves this.

**`HttpClient` has no retry and cannot tell a 404 from throttling.** `_fetch`
(`divergulent/http.py:113-124`) returns `None` for a 404, a 429, a 503 and a
timeout alike, and catches `URLError`, `TimeoutError` and `OSError` — not
`http.client.HTTPException`, so a truncated read propagates as an exception
rather than a failure. Over a 24,500-request run, treating all of these as
"this upload is unavailable" would silently drop real history. Decision 3's
budget and decision 9's honest accounting both exist because of this.

### Confirmed as stated

- `fingerprint.normalise` strips hunk line numbers and file-header paths and
  is a usable fallback — `divergulent/classify/fingerprint.py:162`. One
  qualification: it returns canonical *text*, not a delta, and strips file
  paths by default, so it cannot exclude `debian/` on its own. Nothing uses it
  for increments today.
- The category enum, `divergulent/classify/triage.py:84`. `malicious` is still
  not among them.
- The `security` exception, `docs/deterministic-rules.md:39-41` and
  `divergulent/classify/record.py:141`.
- An unlisted host is throttled to 1 req/s, `divergulent/http.py:35`.
- `HttpClient.get_bytes` (`:77`) is uncached by design, throttled, and capped
  at `MAX_RESPONSE_BYTES = 64 * 1024 * 1024` (`:28`).
- Nothing in the tree fetches from snapshot.debian.org, reconstructs a source
  tree, or applies a patch series. The host appears only in plans and fixture
  provenance. The closest existing shape is
  `divergulent/sources/apt_patches.py`, whose `_download_source` (`:212`)
  fetches a `.dsc` and a debian tarball and *deliberately skips the orig*, and
  whose `_extract_patches` (`:251`) reads the series in memory.

### Measured while planning

- **snapshot reports 52 versions for anacron**, not the ten the capture holds
  (`snapshot/anacron-all-versions.json`, `result` is a 52-element list of
  `{version}`). The capture took the last ten deliberately. This is the figure
  that sets the crawl's cost, and an earlier estimate in this session that
  assumed ten uploads per package was wrong by a factor of five.
- The capture already holds, for each of the ten anacron uploads, the `.dsc`,
  the `.debian.tar.xz`, the orig tarball and a `srcfiles.json` — 3.3 MB in
  total, the debian tarballs 27–41 KB each and the orig 24 KB. **Phase 3 can
  be built and proven without a single new snapshot request.**
- `dpkg-dev 1.22.22` and `patch 2.8-2+deb13u1` are installed on this host;
  `quilt` is not.
- `MANIFEST.in:12` prunes `divergulent/tests/fixtures/patches` only, naming
  the backdoor body explicitly as the reason. A new fixture directory is not
  covered by it.
- Curation-side artifacts are already gitignored (`.gitignore:41`), which is
  the precedent decision 9 follows.

## Decisions

**1. Reconstruct with `dpkg-source -x`, not a hand-rolled applier.** It is
what Debian itself does: it handles `3.0 (quilt)`, native and `1.0` sources
without the phase having to know the difference, applies the series in the
order `debian/patches/series` gives including its options, and validates the
`.dsc`'s checksums before unpacking. A hand-rolled `tarfile` + `patch(1)`
applier would have to re-implement all of that and would get the `-p` levels
wrong, which `apt_patches._extract_patches` already discards today. Shelling
out has precedent in the same package: `_source_uris`
(`divergulent/sources/apt_patches.py:40-71`) runs `apt-get`, through an
injectable `run` seam the tests substitute. Mirror that seam.

The cost is honest: `dpkg-source` needs the `.dsc`, which is one extra request
per upload, roughly 8,000 of the ~24,500 (decision 3). A reviewer could argue
for extracting the orig and applying the series directly to save them. The
answer is that the `.dsc` also carries the maintainer's own `Checksums-Sha256`
for the orig, which is both the integrity check on an untrusted download and
the mechanism for decision 6 — so it buys two things the cheaper path would
have to find elsewhere.

**2. Every outbound request goes through `HttpClient`.** `AGENTS.md:28-37`
requires it and `get_bytes` exists for exactly this shape of payload. The
`_KeepAliveFetcher` precedent (`divergulent/sources/apt_patches.py:74-96`)
does **not** license a second bypass: it exists because the corpus crawl pulls
~37,000 files from one plain-HTTP mirror and was hammering a home DNS server,
and its own docstring says it falls back to `urllib` for anything that is not
a plain-HTTP target — snapshot.debian.org is HTTPS, so the keep-alive path
would never engage. The remaining raw-`urllib` fetchers (`popcon.py`,
`bts.py`, `security_tracker.py`) are issue #93, not a pattern to copy.

**3. The crawl spends a time budget, not a fixed rate.** `--budget-hours`,
default **12**, set by operator decision during planning. The tool enumerates
every package's version list first, which tells it the exact number of files
*N* it is about to fetch, then sets the snapshot host interval to
`budget_seconds / N`, floored at **1.0 s** so it is never faster than the
project default and ceilinged at **10 s** so a short worklist does not crawl
absurdly slowly. The interval it computed is printed before the first
download.

The arithmetic to beat: ~154 enumeration requests, ~8,000 `srcfiles`
requests, ~16,000 `.dsc` and debian-tarball downloads and a few hundred origs
— about **24,500 requests**, which over 12 hours is 1.76 s apart.

This is the first phase to add a per-host interval entry other than
`sources.debian.org`, and the master plan (`:237-241`) requires the phase that
adds one to say which and why. It is `snapshot.debian.org`, and the why is
that 24,500 requests at the 1 s default would finish in under seven hours of
sustained load on a volunteer-run archive host, which is faster than this
project has any need to be.

`HttpClient._throttle` (`divergulent/http.py:128`) reserves each host's next
slot atomically and sleeps to it outside the lock, so worker concurrency does
not defeat the interval. The crawl may therefore use workers without the
budget becoming a lie — but see risk 1.

**4. Fetched files are stored on disk and never fetched twice.** Snapshot's
content is immutable, so a cached file is correct forever.
`HttpClient.get_bytes` does not use the value cache, so the crawl owns its
store: `<work-dir>/<package>/<version>/<filename>`, written atomically. A
resumed crawl re-reads the store and fetches nothing it already has — which
over a 12-hour run that may be interrupted is the difference between resuming
and starting again. `--work-dir` is **required**, with no default inside the
checkout, and the tool refuses to exceed `--max-bytes-total` (default 2 GiB),
reporting the running total. The estimate is ~300 MB of debian tarballs plus
origs.

**5. Decompression and extraction are bounded before they begin.** Issue #93
is the precedent and the warning: three fetchers call `gzip.decompress` on a
third-party payload with no ceiling, and that issue is open. Phase 3 must not
add a fourth. `dpkg-source -x` bounds nothing, so the ceiling is applied
before it is called — sum the declared member sizes of each archive and refuse
the upload if the total exceeds `--max-extract-bytes` (default 256 MiB), and
unpack into a fresh empty directory per upload that is removed afterwards.
Note that `pyproject.toml` requires Python `>=3.11`, where `tarfile`
extraction filters are not the default, which is a second reason the archives
are handed to `dpkg-source` rather than extracted by hand.

**6. A moved orig is detected from the `.dsc` and reported, never diffed
across.** `deb822.Dsc` is already a dependency and already used
(`divergulent/sources/apt_patches.py:231`). Two consecutive uploads whose orig
checksum differs are not comparable — separating upstream change from distro
change there is a different problem, as the master plan says at `:87-91` —
so the pair is recorded as `orig-changed` carrying both checksums, and no line
count is invented for it. This discharges the plan's explicit requirement that
phase 3 "detect and report this case, not paper over it".

**7. The delta is line counts over the upstream tree, `debian/` excluded, and
`changed = added + removed`.** That is what the published table measures, and
reproducing it is the proof (decision and done-criterion both). Not files, not
hunks, not bytes.

Two parts of the rule the plan left unstated and step 3c had to establish,
both pinned by tests and recorded here because the table cannot be reproduced
without them: an **empty** line counts on neither side, but a line of only
whitespace counts on both, which is what `diff` reports and what the original
`diff -ruN` measurement counted; and `.pc/`, the unpacker's own state
directory, is excluded alongside `debian/` — both at the top of the tree only,
so an upstream `contrib/debian/` still counts.

**8. One orig per distinct checksum per package.** anacron's single frozen
2000 tarball is reused by all ten captured uploads, so fetching it per upload
would waste a third of the budget. Decision 6 already reads the checksums, so
this is free.

**9. The output is a standalone append-only store, gitignored, not a ledger
observation.** `increments.jsonl` plus content-addressed delta blobs under the
work directory, mirroring `divergulent/classify/corpus.py` — which is this
repository's proven crawl shape: `packages.jsonl` as what its docstring calls
the *honest accounting*, one row per unit of work, the row written last,
restart skipping terminal rows (`_read_done`, `:151`) and retrying transient
ones (`_TRANSIENT_ERROR_PREFIXES`, `:52`). Unlike `corpus.py`, retry is across
runs rather than within one: a failed fetch becomes a `fetch-failed` row at
once and the next invocation retries it, which costs nothing because cached
indexes are re-read for free. An increment row is keyed `(package, from_version, to_version)` and
carries the counts, the `orig-changed` marker where it applies, and an error
string where the pair could not be computed. A failure is a recorded row, not
a gap — which matters because decision 2's client cannot tell a 404 from a
throttle.

It is gitignored, following `.gitignore:41`'s treatment of the corpus and the
ledgers. What lands in the repository is the summary: counts in this plan's
execution notes, and a findings document if the distribution is worth
publishing.

**10. No new Python dependency, and the system dependencies are named.**
`python-debian` parses the `.dsc`, `tarfile`/`lzma` are stdlib, and
`dpkg-source` comes from `dpkg-dev`, which the CI runner already has as a
Debian 13 image and which the apt path already assumes. Step 3c added a second
system tool, `diff` from `diffutils`, which is Essential in Debian and so
present wherever `dpkg-source` is; Python's own `difflib` does not produce a
minimal edit script and disagreed with the recorded measurement. `AGENTS.md`'s
minimal-dependency rule is about Python packages and is not breached.

**11. Nothing a client fetches changes.** No bundle field, no schema bump,
no new runtime request. `divergulent/bundle.py` and
`divergulent/sources/bundle_backed.py` are untouched.

**12. The crawl covers all 154 opaque packages.** Both shapes, per decision 3
of *What the survey found*.

**Corrected during 3e's briefing:** the worklist does *not* come from the
published bundle's `shape` key. Phase 2 added that key to the builder, and no
bundle has been built since, so every published bundle still reads `unknown`
for every package — the same gap phase 2 reported. The worklist is phase 1's
committed census instead: `tools/blob-shape/results-trixie-corpus.json`, whose
`single_blob` (116 names) and `contains_blob` (38 names) arrays are exactly the
154. That file is committed evidence and needs no fetch, but it carries a
`corpus_build_date` of 2026-06-21 and phase 1's findings warn that individual
membership is the part most likely to have gone stale, so the crawl records
which worklist it used and that date alongside its results.

## Step plan

Steps run **sequentially**. Every one of 3a–3e touches the shared worktree and
runs the test suite, and each consumes its predecessor: 3b's tests need 3a's
fixtures, 3c reconstructs what 3b fetches, 3d proves 3c against 3a, and 3e
crawls with 3b and 3c. 3f is the management session's, not a sub-agent's.

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 3a | medium | sonnet | none | Land the offline fixtures. Copy, byte-exact, from `/srv/kasm_profiles/mikal/vscode/src/private/divergulent-incidents/incidents/2026-12-anacron-backdoor/snapshot/src/`: the ten `anacron_*.debian.tar.xz`, the ten `.dsc`, and **one** copy of `anacron_2.3.orig.tar.gz` (identical in all ten directories — verify by `sha256sum` before deduplicating, and say so). Put them under `divergulent/tests/fixtures/uploads/anacron/`, with a `.provenance.json` per file following the convention in `divergulent/tests/fixtures/patches/` (`sha256`, `size_bytes`, origin) and a `README.md` explaining that `2.3-46` contains the backdoor source and is inert public text. **Extend `MANIFEST.in` to prune the new directory** — `:12` prunes `fixtures/patches` only, naming the backdoor as the reason, and that reason now applies twice. Then add the sdist test that pull request #174's review asked for and that was carried to Future work: build an sdist and assert that neither `fixtures/patches` nor `fixtures/uploads` appears in it. Do not change any existing fixture. Commit subject: "Record the anacron upload fixtures." |
| 3b | high | opus | none | Add `divergulent/sources/snapshot.py`: a source adapter for snapshot.debian.org. Three operations: list a source package's versions (`/mr/package/<name>/`, which returns `{package, result: [{version}, ...]}` — anacron returns 52), list an upload's files (`/mr/package/<name>/<version>/srcfiles?fileinfo=1`), and fetch a file. **Every request goes through `HttpClient`** (decision 2): `get_json` for the two metadata calls with a TTL, `get_bytes` for the files, which is uncached by design (`divergulent/http.py:77`) so this adapter stores what it fetches per decision 4. Mirror `divergulent/sources/apt_patches.py`'s shape, including its injectable seams, and read `deb822.Dsc` as it does at `:231` to expose each upload's `Checksums-Sha256`. Handle the `None` that `_fetch` returns for a 404, a 429, a 503 and a timeout alike (`:113-124`) by returning a typed failure the caller can record, never by raising and never by treating an empty body as an absent file. Tests are offline against 3a's fixtures and a fake client; no network, asserted by running them under `unshare -rn`. Read decisions 2, 3, 4 and 10 of this plan first. Commit subject: "Add a snapshot.debian.org source adapter." |
| 3c | high | opus | none | Add the reconstruction and the delta, in a new module under `divergulent/` (not under `classify/`, which `ARCHITECTURE.md:108` reserves for the classification pipeline). Given an upload's `.dsc`, debian tarball and orig in a directory, run `dpkg-source -x` into a fresh empty directory through an injectable `run` seam, mirroring `apt_patches._source_uris` (`:40-71`); bound it per decision 5 by summing declared tar member sizes **before** unpacking. Then compute the delta between two reconstructed trees: line counts of added, removed and changed, with `debian/` excluded entirely and `changed = added + removed` (decision 7). Detect a moved orig from the two `.dsc` checksums and return it as a distinct result carrying both, with no line count (decision 6). Remove each unpacked tree afterwards. **No threshold, no scoring, no comparison of a delta against any bound** — that is phase 5 and it is gated; this module returns numbers and says nothing about them. Read decisions 1, 5, 6 and 7 first. Commit subject: "Reconstruct a source tree and diff two uploads." |
| 3d | high | opus | none | Prove it. Add a test that reconstructs all ten anacron uploads from 3a's fixtures and reproduces `docs/plans/PLAN-patch-increments.md:72-82` **exactly**: the nine consecutive pairs 2.3-45→46 through 2.3-53→53.1 with changed counts 1688, 7, 0, 0, 0, 40, 2, 0, 1404 and the added/removed split the table gives for each. It must run with no network — assert that by running it under `unshare -rn` — and it must skip cleanly if the fixtures are absent, as `divergulent/tests/test_anacron_fixture.py:40-55` does. If your reconstruction does not reproduce the table, **do not adjust the expected numbers to match your output**: report the discrepancy with both figures and stop, because the table is nine months of recorded evidence and the code is new. Then mutation-check the delta on a **copy** of `divergulent/` outside the checkout, never the checkout itself: break the `debian/` exclusion, break `changed = added + removed`, and break the moved-orig branch so it returns a line count; confirm a named test fails for each. Restore from the copy, not with `git checkout`. Each mutant under `timeout`. Report the mutation script's path. Commit subject: "Reproduce the anacron increment table." |
| 3e | high | opus | none | Add the crawl, as `tools/increments/crawl.py` alongside the existing one-off tools (`tools/blob-shape/measure.py`, `tools/generated-marking/measure.py`). Worklist: every package in a published bundle whose `shape` is `single-blob` or `carries-blob` — phase 2's output, read with `divergulent.bundle` (decision 12), expected 154. **Enumerate every package's version list first**, report the total file count and the interval it implies, and only then start downloading (decision 3): `--budget-hours` default 12, interval `budget_seconds / N` floored at 1.0 s and ceilinged at 10 s, applied as a `snapshot.debian.org` entry in the `host_intervals` dict passed to `HttpClient` — the two existing literals are at `divergulent/cli.py:71` and `:825` and list only `sources.debian.org`. State file and store per decisions 4 and 9, modelled on `divergulent/classify/corpus.py`: `increments.jsonl` with one terminal row per `(package, from_version, to_version)`, the row written last, `_read_done`-style restart skipping (`:151`), transient errors retried on the next invocation rather than within a run, and a failure recorded as a row rather than left as a gap. `--work-dir` required with no default inside the checkout; `--max-bytes-total` default 2 GiB, refused not truncated; `--limit` for a bounded trial, as `blob-shape/measure.py` has. Unlike `measure.py`, which surfaces a `ValueError` to the user as a traceback (`:58`, `main` calls `build_report` unguarded at `:134`, and that is a Future work item), this tool must exit with a message. Tests: a restart over a half-written state file performs **zero** new fetches; `--budget-hours 12` over a known N yields the documented interval; a one-file worklist is floored at 1.0 s, not slowed to the whole budget. Read decisions 3, 4, 9 and 12 first. Commit subject: "Crawl snapshot for per-upload increments." |
| 3f | — | — | — | **Management session, not a sub-agent.** Run the crawl, after Mikal's explicit go-ahead in the implementing session — this plan containing the step is not that go-ahead (see *Back brief*). Start it detached so it survives the turn, never under a Bash timeout, with its log in the session scratchpad; check progress by reading `increments.jsonl`, not by tailing the log. Record in the execution notes: packages, uploads, pairs, `orig-changed` pairs, failures by kind, bytes fetched, the interval used and the elapsed time. Commit subject: "Record the increment crawl's results." |
| 3g | medium | sonnet | none | Document it. `docs/` gains a page on the increment store: what a row means, why a failure is a row and not a gap, why `debian/` is excluded, and why a moved orig produces no number. `ARCHITECTURE.md` gains the new curation-side component and the new external host — the component inventory genuinely changes, which is what that file is for. `AGENTS.md` gains **only** the snapshot host-interval convention, and only if that is genuinely a convention an agent could not infer from the code; adding an adapter is not. Do not restate decisions here: no plan phase or decision citations in code or docs. Commit subject: "Document the increment store." |

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| The crawl runs faster than the budget because workers multiply the rate, or because the floor wins on a worklist smaller than expected. | `HttpClient._throttle` spaces per host across threads, which 3e must not bypass. 3e tests the computed interval for a known *N*, for the one-file floor case, and the management session reads the printed interval before 3f starts rather than trusting it. |
| An interrupted 12-hour run restarts from zero, doubling the load on a volunteer host. | Decision 4's store plus decision 9's state file; 3e's restart test asserts **zero** new fetches for rows already terminal. The management session kills and restarts the crawl once, deliberately, before letting it run to completion. |
| A malicious or malformed tarball escapes extraction — Python 3.11 has no default `tarfile` filter, and these are untrusted downloads. | Decision 5: size summed from members before unpacking, `dpkg-source` does the extraction and validates the `.dsc` checksums, each upload unpacks into a fresh empty directory that is then removed. |
| The reconstruction runs, produces plausible numbers, and they are wrong. | 3d reproduces the published table exactly, and its brief forbids adjusting the expected figures to match the output. The management session re-runs that test itself rather than accepting the report of it. |
| Phase 3 drifts into phase 5 by deciding which deltas are interesting. | Scope, decision 7, and a done-criterion that greps the phase's Python diff for threshold vocabulary. The gate at `PLAN-patch-increments.md:266-273` is the reason this matters. |
| The disk fills during the run — this machine has a reclaim skill because it has happened. | `--max-bytes-total` default 2 GiB, refused rather than truncated, with the running total reported; the store lives outside the checkout and is gitignored. |
| A 404 from snapshot is recorded as "this upload changed nothing". | Decision 9: a failure is its own row with an error string, and `HttpClient`'s inability to distinguish 404 from throttling is recorded in the plan so the reader of the results knows what the error column can and cannot mean. |
| The new fixtures ship the backdoor source in a release artifact. | 3a extends `MANIFEST.in` and adds the sdist test #174's review asked for, covering both fixture directories; a done-criterion builds an sdist and greps it. |

## Definition of done

Each item is falsifiable and the management session runs it.

1. `divergulent/sources/snapshot.py` exists and issues no request of its own:
   `grep -n 'urlopen\|HTTPConnection\|urllib.request' ` over that file returns
   nothing. **Amended during 3b** from a grep for `urllib` and `http.client`
   outright, which was too blunt: it forbade `urllib.parse.quote` and catching
   `http.client.HTTPException`, neither of which issues a request, and the
   first version of the adapter hand-rolled a percent-encoder to satisfy it.
   The criterion is about where requests are made, not which modules are
   named.
2. Reconstructing the ten captured anacron uploads from the committed
   fixtures, under `unshare -rn`, reproduces
   `PLAN-patch-increments.md:72-82` exactly — 1688, 7, 0, 0, 0, 40, 2, 0,
   1404, with each pair's added and removed figures matching too.
3. A crawl restarted over a half-written `increments.jsonl` performs zero new
   fetches for the rows already terminal, asserted by a test that counts
   calls on a fake client.
4. `--budget-hours 12` over a worklist of known size yields the interval the
   documentation states, and both bounds hold. **Amended during 3e:** this
   criterion said a one-file worklist is floored at 1.0 s. It is not — twelve
   hours over three requests is far above the ceiling, so a tiny worklist is
   *ceilinged* at 10 s, and the floor binds only past 14,400 uploads, where the
   budget can no longer cover the work. The step tested both bounds and named
   each for the one it exercises.
5. An sdist built from the branch contains neither `fixtures/patches` nor
   `fixtures/uploads`.
6. `git diff develop -- divergulent/bundle.py divergulent/sources/bundle_backed.py`
   is empty, and `SCHEMA_VERSION` and `CACHE_SCHEMA_VERSION` both still read
   `1`.
7. `git diff develop -- divergulent/classify/ledger.py` is empty: the phase
   writes no observation.
8. The phase's `*.py` diff contains no threshold vocabulary — no `anomaly`,
   no `threshold`, no `suspicious` — and no occurrence of `malicious`.
9. A pair whose orig checksum moved is recorded as `orig-changed` with both
   checksums and no line count, asserted by a test over a synthesised pair.
10. `tox -epy3` passes, with the count recorded in the execution notes
    (develop baseline: 1440 passed, 1 skipped), and
    `pre-commit run --all-files` passes all seven hooks.
11. No new file exceeds the source-size ratchet's 1,500-line limit
    unbaselined (`docs/development.md:26-33`).
12. After 3f, every row in `increments.jsonl` is terminal, and the last row
    for each `(package, from_version, to_version)` is its verdict; the
    execution notes record packages, uploads, pairs, `orig-changed` pairs,
    failures by kind, bytes and elapsed time. **Corrected after 3f:** this
    said the file holds one row per pair. It does not and cannot. The store
    is append-only, so a retried transient failure and a re-measured pair
    each append rather than overwrite -- 4,086 rows for 3,950 pairs after
    the repair pass. That is the same property that let a measurement fault
    found after a twelve-hour run be repaired in minutes, so the criterion
    was wrong rather than the store.
13. `docs/` describes the increment store; `ARCHITECTURE.md` lists the new
    component and the new external host; the six master-plan corrections in
    *What the survey found* are made at source and `PLAN-patch-increments.md`
    no longer says the crawl is gated or that `.debian.tar.xz` suffices.

## Execution notes

- Planned 2026-12-26 (AEDT) from `develop` at `0ac468b`, in worktree
  `../divergulent-wt-reconstruction` on branch
  `patch-increments-phase-03-reconstruction`.
- `release-mode check-plan patch-increments` exits 0 with no disposition line:
  the plan is not deferred and has no release disposition recorded.
- `plan-blockers status --plan patch-increments` records nothing, so phase 2
  left no progress notes to retire.
- Operator decisions taken during planning: the crawl covers every upload
  snapshot reports rather than a window, and the fetches are spread over a
  12-hour budget rather than run at the 1 s default. The second reversed
  decision 3 as first drafted, which had added no host-interval entry at all.
- Back brief answered 2026-12-26 (AEDT): the crawl may run once 3a to 3e are
  committed; the budget is 12 hours with a 1 s floor and a 10 s ceiling; the
  work directory is `../divergulent-reviews/increments`, alongside the corpus;
  and this session may push and open the pull request.

- **Two refinements to decisions 5, 6 and 8, found by reading the recorded
  `srcfiles` responses rather than by planning.** That index declares every
  file's name and size before anything is downloaded, so the size bound applies
  *before the fetch* and not only before extraction, and the SHA-1 snapshot
  already reports identifies a file well enough to store each orig once however
  many uploads share it. Both are implemented in 3b. **Corrected after 3e:**
  this note also said a moved orig is detected by that SHA-1. It is not. The
  comparison reads the checksums the two `.dsc` files record, because that is
  what names the orig an upload declares rather than what the archive happens
  to hold. The `.dsc` is fetched regardless, since `dpkg-source` needs it, so
  the comparison still costs no download of its own -- but the mechanism is
  the `.dsc`, not the index.

- **Step 3b changed `divergulent/http.py`, which is outside this phase's stated
  surface.** `_fetch` caught `URLError`, `TimeoutError` and `OSError`, so a
  truncated body -- `http.client.IncompleteRead`, which is an `HTTPException`
  and not an `OSError` -- reached the caller as an exception while every other
  failure became `None`, against the method's own documented contract. The
  adapter had pushed that guard up to its callers instead. Fixed at the root
  with a test, because a crawl of tens of thousands of files cannot have one
  failure mode arrive by a different route than the rest.

- **The published table's two-line discrepancy, run down in review.** Step 3c
  reported reproducing the table exactly. An independent reconstruction by the
  capture's own recorded method -- extract the orig, apply `debian-changes`
  with `patch`, `diff -ruN` excluding `debian/` -- gave 1,502/184 on the first
  pair and 181/1,221 on the last, two short in one direction on each. The two
  reconstructions turned out to be byte-identical, so the difference was in the
  counting: `runjob.c` removes two whitespace-only lines, which `diff` reports
  as changed lines and the original measurement counted. The rule that
  reproduces the table is therefore *empty* lines excluded, whitespace-only
  lines counted, and it falls out of the `%l` line format rather than having
  been tuned to the target. The code said "non-blank" where it meant "empty";
  corrected, and decision 7 now states the rule.
- All nine pairs were re-run from the committed fixtures in the management
  session and reproduce the table exactly. The `debian/` exclusion mutant was
  reproduced on a copy of the tree and is killed by two named tests, one of
  them the captured-pair test.

- Step 3a added `setuptools` and `setuptools_scm` to the `test` extra, which
  its row did not ask for: the sdist test imports both, and `setuptools_scm`'s
  file finder is what decides an sdist's contents. Neither is a runtime
  dependency, so decision 10 stands.

- **A bounded live trial was run before 3f, and found two defects the offline
  proof could not.** 2026-12-26, AEDT. The anacron fixtures are all
  `3.0 (quilt)` with modern checksums, so neither defect was reachable from
  them.

  The first: the orig comparison read only `Checksums-Sha256`, which uploads
  made before the archive began recording it do not carry. Two such uploads
  listed no orig at all, compared as equal, and were diffed as though
  consecutive -- `adolc 1.8.7-11 -> 1.10.1-1` was recorded as a 144,154-line
  increment across two different upstream releases. Fixed in `4db4126`.

  **That commit's message attributes the missing field to `Format: 1.0`, which
  is wrong, and this note is the correction.** Of 88 format-1.0 `.dsc` files
  fetched, 53 do carry `Checksums-Sha256`, and 15 further files carry no
  `Format:` field at all. The discriminator is the upload's age, not its source
  format. The commit was already pushed when this was established, so the
  record is corrected here rather than by rewriting a branch that is backed up
  on the remote.

  The second, found by the 3g agent while documenting the first: reading the
  strongest field each upload offers compares an MD5 against a SHA-256 for any
  pair straddling the change, so an orig that never moved reads as moved.
  Measured against 495 live rows, six were false `orig-changed` -- one per
  package, every one a revision-only bump where the orig demonstrably did not
  change, which is the pair this store most wants to measure. The comparison
  now reads every checksum field and compares on the strongest algorithm both
  uploads record, failing closed when there is none.

- **Verification for 3g and for both fixes was deferred to the management
  session**, against the usual rule that each step runs its own checks. A
  thirteen-hour crawl was running under the worktree's `.tox/py3` interpreter,
  and `tox`, `pre-commit`, `stestr` and `pip` all rewrite it. The agents were
  told not to run them; the published table, the fail-closed paths and all six
  corrected pairs were re-verified here with the system interpreter, and the
  full suite and hooks run once the crawl has finished.

- **The crawl's rows written before the second fix need repair, and the repair
  costs no network.** Fetching and measuring are separate in the store: files
  are content-addressed and kept, and the index responses are cached for 24
  hours and 30 days. So the affected rows are deleted and re-measured from what
  is already on disk. They are identifiable without guesswork -- an
  `orig-changed` row whose two sides name the same file with digests of
  different lengths.

- **The crawl ran 2026-12-26 19:16 to 2026-12-27 07:09 AEDT, 11 h 53 m,
  exit 0** -- inside the twelve-hour budget rather than past it, because
  cached index responses and already-terminal rows meant fewer requests than
  the 12,306 planned. Derived interval 3.51 s. It enumerated 4,102 uploads
  across 153 packages and fetched 2,952,713,793 bytes.

  | | |
  |---|---|
  | Pairs | 3,950 |
  | Measured | 2,366 |
  | Orig changed | 1,380 |
  | Errors | 203 |
  | No pairs | 1 |

  Errors by kind: 98 `refused`, 70 `reconstruct-failed`, 32 `fetch-failed`,
  3 `no-dsc`.

- **The repair pass cost 1 MB and no meaningful traffic**, which is the
  clearest vindication of decision 9's separate, append-only store. The 53
  rows carrying the mixed-digest signature were deleted and re-crawled; all
  53 re-measured, every file came from disk, and the index responses were
  still inside their caches. Because fetching and measuring are separate, a
  measurement bug found after a twelve-hour run costs minutes to repair
  rather than another run. The same pass retried the transient failures and
  resolved 92 of them, which is why `fetch-failed` fell from 124 to 32.

- **98 refused pairs are two packages, and the limit is in shared code.**
  `mono` and `ncbi-tools6` declare origs of 81.5 MB and 170 MB, past the
  64 MiB a single buffered response may carry, so their entire upload
  histories are unmeasurable. The crawl records each as a terminal row
  naming the file and both sizes, so the limit is explicit in the data
  rather than a silent gap. Filed as issue #184; streaming a response to
  disk is out of this phase's scope, which changed nothing about what a
  client fetches.

- **The measured distribution supports the plan's premise.** Of 2,366
  measured pairs, 1,107 -- 46.8% -- changed no upstream source line at all,
  the median is 2 lines, the 75th percentile 53, the 90th 1,001, the 99th
  15,267 and the maximum 618,510. The anacron backdoor's 1,688 lines sits
  just above the 90th percentile, which is the number phase 5 has to reckon
  with: a threshold on size alone would also catch roughly a tenth of
  ordinary uploads, so the increment is a useful signal but not a
  discriminator on its own.

## Back brief

Before any step runs, the implementing session puts these to Mikal in one
question:

1. **The live crawl needs an explicit yes in that session.** This plan
   describing 3f is not it. Twelve hours of fetching against a volunteer-run
   archive is the single most consequential action in the plan, and the
   project's own history includes a throttling incident caused by a sweep that
   bypassed `HttpClient`.
2. **Confirm the budget and its bounds** — 12 hours, floored at 1 s and
   ceilinged at 10 s between requests — once 3e has enumerated and reported
   the real file count, which may differ from the ~24,500 estimated here.
3. **Confirm the work directory**, which will hold a few hundred megabytes
   outside the checkout and is not reaped by any existing cleanup skill.
4. **Confirm the fixture placement** if 3a finds the ten debian tarballs are
   larger than the 361 KB measured in the capture, or that the orig differs
   between uploads — either would change decision 8 and the fixture's size.

The step most expensive to redo is 3c: if the reconstruction's tree comparison
is built on the wrong unit, 3d will fail and 3e will have crawled for nothing.
Its brief therefore states the unit explicitly, and 3d exists to catch it
before 3f spends the budget.
