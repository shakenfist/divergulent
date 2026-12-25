# Usage

The complete command reference for divergulent. For what the tool is
and why it exists, see [what-is-divergulent.md](what-is-divergulent.md).

## Inventory

List the installed packages mapped to their source packages:

```bash
divergulent inventory          # aligned table
divergulent inventory --json   # machine-readable
```

## Staleness

Report packages that are behind upstream (the staleness axis, via
[Repology](https://repology.org/)):

```bash
divergulent staleness          # packages behind upstream, worst first
divergulent staleness --all    # also show current and unknown
divergulent staleness --json   # machine-readable
```

Staleness is heuristic: it relies on Repology resolving your Debian
source package to an upstream project, and reports `unknown` (never
"behind") when it cannot. Each source is looked up individually and
cached locally (~24h), and Repology is queried politely (≤1
request/second).

Looking sources up one at a time is deliberate. A sweep of Repology's
whole `debian_unstable` project set (`/api/v1/projects/`) was tried
instead and reverted: measured in June 2026 on a cold CI sample run
(34m23s, confirmed by direct probes), each bulk page is ~3.5 MB and
takes ~7.8 s, so the ~170 pages took ~22 min and ~600 MB to answer the
~570 sources one machine had installed, against ~9.5 min and ~3 MB for
per-package lookups at the 1 request/second floor. Page latency, not the
rate limit, bounds a sweep, and it only pays when its result is shared
by many machines — which is why the published cache is built that way
centrally, and why `divergulent cache pull` is the fast path for a cold
run.

## Divergence

Report how many patches each package carries (the divergence axis, via
[sources.debian.org](https://sources.debian.org/)):

```bash
divergulent divergence            # packages carrying patches, most first
divergulent divergence --all      # also show clean / native / unknown
divergulent divergence --limit 50 # cap how many source packages are queried
divergulent divergence --workers 4 # fewer concurrent requests (default 8)
divergulent divergence --json     # machine-readable
```

The whole-machine view reports a patch *count* per package, using one
request per source so a full run stays fast and polite.
sources.debian.org has no documented rate limit, so requests run
concurrently — `--workers` (default 8) bounds how many are in flight at
once and is the politeness control; `--workers 1` is fully serial. The
count is deliberately not split into an estimated Debian-only share from
patch filenames (`deb-*`, `debian-*`), although `dep3.classify` uses
that heuristic once it has the patch: an estimate in the default view
would disagree with the per-patch breakdown below, which reads each
patch's DEP-3 metadata first, and the overview would then cry wolf. For
the per-patch [DEP-3](https://dep-team.pages.debian.net/deps/dep3/)
classification (forwarded-upstream vs Debian-only vs unknown), either
drill into one package with `divergulent show <package>` (see below), or
classify the whole machine with `--classify`:

```bash
divergulent divergence --classify   # Debian-only/forwarded/unknown per package
divergulent score --classify        # ranked, weighting Debian-only patches
```

`--classify` fetches each source package's packaging (the `.debian.tar.*`,
not the upstream source) from your configured apt mirror — so it needs
`deb-src` indices enabled (`apt-get update` after adding them). Without
them it prints a notice and falls back to patch counts. The mirror is
used rather than sources.debian.org because the mirror network is built
for bulk downloads and one `.debian.tar.*` carries every patch of a
package, whereas classifying through sources.debian.org means one request
per patch body against a single web service — thousands of requests on
a real machine.

### Opaque patch series

A package which sets Debian's `single-debian-patch` option has its delta
from upstream generated into a patch named `debian-changes`, so its
patch count [says little about how much it has
changed](what-is-divergulent.md#when-a-patch-count-is-not-a-measurement).
`divergence`, `score` and `show` report this, with or without
`--classify`. JSON output always carries a `shape` field with one of
four values:

| `shape` | Meaning | Marked `opaque` in text |
|---|---|---|
| `single-blob` | the series is one generated patch | yes |
| `carries-blob` | a generated patch sits among other patches | yes |
| `no-blob` | no generated patch in the series, or no series at all | no |
| `unknown` | it could not be established either way | no |

In the text tables the word `opaque` follows the last column of a marked
row, and other rows carry no mark. **An unmarked row is therefore not
necessarily `no-blob`**: use `--json` to tell it apart from `unknown`.
A package is `unknown` when its patches could not be resolved, when the
answer came from a bundle that does not record the shape, or when the
series is too long to see whole (sources.debian.org lists at most 60
entries) and no generated patch is among those listed.

Detection is by patch name: the file name has to begin with
`debian-changes`. A generated patch that has been given some other name
is not recognised, so `no-blob` is not a guarantee.

## Score

Combine both axes into one ranked, whole-machine answer:

```bash
divergulent score                 # ranked drift report + whole-machine summary
divergulent score --all           # include unranked packages, with their states
divergulent score --limit 50      # cap how many source packages are queried
divergulent score --json          # machine-readable
```

`score` is the heaviest command (it queries both axes for every source
package), so it shares one rate-limited HTTP client, reuses the caches
the other commands populate, and supports `--limit` and `--workers`.
Repology stays at ≤1 request/second whatever the worker count, and the
sources.debian.org fetches overlap under that wait, so a cold `score` is
bounded by the Repology half. The score only
*ranks*; both axes are always shown. A score of zero does not mean
clean: it means clean *or* unassessed, since a package Repology cannot
resolve and one with no carried patches both score nothing. That is why
the summary ends with a coverage line counting what could not be
assessed on each axis, and why `--all` shows the zero-scored packages
with their states rather than hiding them as uninteresting. Note that being behind pure
upstream is expected on a stable Debian release and is weighted lightly
— carried patches are the stronger signal. (Use `show` for the per-patch
Debian-only/forwarded classification of any package.)

An [opaque patch series](#opaque-patch-series) is reported by `score`
but does not change the number: the package scores on its patch count as
any other does.

The long whole-machine commands (`staleness`, `divergence`, `score`)
show live progress on a terminal (and periodic lines in logs); pass
`--quiet` to suppress it. The first run is slower while it builds a
~24h-cached snapshot of upstream versions; later runs reuse it and are
near-instant.

## Using a precomputed cache bundle

If you have a precomputed cache **bundle** (the gzipped artifact the
builder produces — see [status.md](status.md)), point any of these
commands at it to resolve covered packages instantly from disk instead
of querying the network, falling back to live lookups only for what the
bundle does not cover:

```bash
divergulent score --bundle cache-trixie.json.gz       # both axes from the bundle
divergulent staleness --bundle cache-trixie.json.gz
divergulent divergence --bundle cache-trixie.json.gz
```

The bundle is read locally (your package list never leaves the machine)
and is used only if its schema is recognised and it describes the Debian
release you are running; otherwise the command prints a notice and runs
fully live. A package present in the bundle but installed at a different
version, or absent entirely, falls back to a live lookup — so results
never regress, and `unknown` still means genuinely unresolved.

A bundle built before the [patch series shape](#opaque-patch-series) was
recorded is still accepted, but every package answered from it has a
`shape` of `unknown`, so no row is marked `opaque`. `show` does not read
divergence from the bundle, so it is not affected.

Rather than pass `--bundle` every time, download the bundle once and let
the commands find it automatically:

```bash
divergulent cache pull                       # download + store this release's bundle
divergulent cache pull --cache-url URL       # ... from a specific URL or mirror
divergulent cache pull --keep-existing       # ... tolerating a failed refresh
divergulent score                            # now uses the stored bundle, no flag needed
```

`cache pull` (no arguments) downloads the bundle the project publishes for
your release, checks it is recognised, **verifies it**, and stores it
under the cache directory; later runs use it automatically (an explicit
`--bundle` still overrides). The bundle is rebuilt and re-published
daily (with a weekly full rebuild) to a stable URL, so `cache pull`
refreshes it on demand; pass `--cache-url` to use a mirror or a
hand-hosted bundle. Divergence from a stored bundle is always used (a
fixed version's patches never change); **staleness** is used only while
the bundle is fresh (within a week) — past that, staleness is queried
live so newly-behind packages are not missed, while divergence still
comes from the bundle.

**What you are downloading.** For Debian 13 the bundle is about 0.73 MB
gzipped (755,908 bytes when last measured, 2026-09-03), holding roughly
41,000 staleness entries and 37,600 divergence entries. `cache pull`
prints both counts, and they are **not** meant to agree: staleness is
swept from Repology's `debian_unstable` repository, which is a superset
of the release, while divergence has exactly one entry per source
package enumerated from the release's own `deb-src` indices. A staleness
count well above the divergence count is correct rather than
duplication.

That size is why there is one bundle rather than a set of shards. Under
a megabyte, downloading the whole thing and matching locally costs less
than the machinery to fetch only the parts you need — and it is what
makes the privacy property free, since a client that downloads
everything reveals nothing about what it has installed. Sharding becomes
worth discussing if the archive ever pushes the bundle past a few
megabytes.

**A bundle count can exceed what `show` lists, legitimately.** If you
compare the two you may find, for example, a bundle saying `bash` has 20
patches (bash 5.2.37-2, in the bundle built 2026-09-03) while `divergulent show bash` lists 19. Both are right: the
patches API renders at most 60 entries and sometimes drops one it cannot
display, so the count comes from the API's own `count` field — the real
`debian/patches/series` length — while `show` can only describe the
entries the API actually rendered. This is not drift, and it does not
need investigating.

### Surviving a failed refresh

By default a bundle that cannot be downloaded is an error, which in a
pipeline running under `set -e` stops the whole run — even when a
perfectly good bundle is already stored. Pass `--keep-existing` to make
that case survivable: if the download fails but a usable bundle is
already stored, it is kept, a warning is printed, and the command
succeeds. With nothing stored the command still fails, so the flag can
never quietly hide a cache that was never fetched at all.

The fallback deliberately covers *download* failures only. A bundle that
downloads but fails its signature or spot-check is a trust problem rather
than a publishing outage, and stays fatal however this flag is set. The
same flag works for `cache pull-classification`.

**There is no upper bound on how old the kept bundle may be.** If
publishing stays broken — or if something on the network path simply
blocks the download, which needs no forgery — an unattended pipeline
keeps succeeding on a frozen bundle indefinitely, and the only trace is
a stderr line that names the bundle's build date. Two things bound the
damage for the divergence cache: its divergence data is immutable for a
given package version, and its staleness data is only trusted for a
week (past that, staleness is queried live regardless of the flag). The
classification bundle has no equivalent expiry, so kept verdicts stay
authoritative for as long as the outage lasts. Read the `built` date in
the warning, and prefer `--keep-existing` for pipelines you actually
watch over ones you never look at.

One shape of publishing outage is not covered. A release can be left
with the bundle present but its signature asset missing, and then the
download succeeds — so the fallback never comes into play, and
`--require-signature` fails the run as it should. `--keep-existing` and
`--require-signature` together therefore still fail when the signature
alone is missing. That is the correct answer for a flag whose whole
point is that verification stays fatal, but it is worth knowing before
relying on the pair unattended.

### Bundle verification

A downloaded bundle is untrusted, so two independent checks run before it
is stored:

- **Signature** — the bundle is signed in CI with Sigstore. Install the
  optional verifier (`pip install divergulent[verify]`) and `cache pull`
  checks the signature against the publishing workflow's identity,
  refusing a bundle that fails. Without the extra the check is skipped
  with a notice (use `--require-signature` to make a missing/failed
  signature fatal).
- **Spot-check** — always on, needs no extra: a random sample of the
  bundle's entries is compared against the live origin, and a bundle whose
  data demonstrably disagrees is refused (a transient live failure never
  causes a false refusal). Tune with `--spot-check N` (0 disables).

`--insecure` skips both. Re-check a stored bundle anytime with
`divergulent cache verify`.

## Show

Drill into a single installed package:

```bash
divergulent show bash          # per-patch detail with Debian bug links
divergulent show bash --json   # machine-readable
```

`show` lists each carried patch with its classification, description,
and any bug references the patch declares (Debian references are linked
to bugs.debian.org). A patch that declares no bug shows "none declared"
— it means the patch does not reference one, not that none exists.

An [opaque patch series](#opaque-patch-series) is noted on the `patches`
line, and `--json` carries it as `divergence.shape`. For example,
`divergulent show anacron` on Debian 13 printed:

```
anacron 2.3-43
  staleness: current -> newest 2.3
  drift score: 1
  patches: 1 total (1 Debian-only, 0 forwarded, 0 unknown), opaque

  debian-changes  [debian-only]
      collected Debian patches for anacron package
      bug: none declared
```

## Patch classification (an optional second bundle)

Beyond the DEP-3 forwarded/Debian-only class, there is a richer,
curated **classification** of what each patch actually *is* — its
category (security, feature, bugfix, packaging, documentation, test…),
plus security-risk, install-base *reach*, and reviewability axes. That
curation is expensive (deterministic rules, a verified LLM tier, and
human review), so like the divergence cache it is done **once, centrally**
and published as a small signed bundle keyed by patch fingerprint. Pull
it and `show` annotates each patch with its category and *why*:

```bash
divergulent cache pull-classification   # download + verify + store this release's bundle
divergulent cache pull-classification --keep-existing   # ... tolerating a failed refresh
divergulent show bash                    # patches now carry: class, axes, and the deciding rule
```

The client runs **no** classifier and **no** LLM — it hashes the patch
body it already fetched and looks the verdict up in the bundle (hashing a
diff is not classifying it). Without the bundle, `show` behaves exactly
as before. The bundle is signed and verified the same way as the
divergence cache; it *grows* as review settles more of the residue, so
re-pulling simply enriches what you see.
