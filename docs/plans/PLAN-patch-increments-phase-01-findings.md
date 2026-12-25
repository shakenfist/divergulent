# Patch increments — phase 1 findings (census & ground-truth fixture)

Phase 1 replaced a sampled guess with a measurement — how many source packages
collapse their entire Debian delta into one `debian/patches/debian-changes`
blob — and landed the anacron 2.3-46 carried patch as the suite's first
file-based, real-world patch fixture. This note records the census and its full
package list, the estimate it retired, the maintainer intersection, and what the
fixture demonstrates about the pipeline as shipped.

Measured offline against the existing classification corpus at
`shakenfist/divergulent-reviews/corpus` — **18,821 packages carrying at least one patch, from a corpus built
2026-06-21T08:39:27+00:00** — with `tools/blob-shape/measure.py`, which reads
`patches.jsonl` and nothing else: no network, no sqlite index, no fetches. The
master plan records that corpus as holding 61,574 patch rows. The committed
result is `tools/blob-shape/results-trixie-corpus.json`; every count below is a
field of that file, and the whole of it re-derives with

```bash
PYTHONPATH=. python3 tools/blob-shape/measure.py \
    <data-root>/divergulent-reviews/corpus \
    --output tools/blob-shape/results-trixie-corpus.json
```

which reproduced byte-identically on a second run. The corpus build date is the
modification time of the corpus's own `packages.jsonl`, so a copy that does not
preserve mtimes reports the date of the copy — stated in
`tools/blob-shape/README.md`, and worth knowing before anyone re-runs this
against a rsynced corpus and gets a different date for the same data.

## The two populations

Both as of the 2026-06-21 corpus, over the 18,821 packages in it that carry at least one patch:

| Population | Series shape | Count | Field in the result JSON |
|---|---|---|---|
| Collapsed blob | exactly one patch, name begins `debian-changes` | **116** | `single_blob_count` |
| Blob among patches | more than one patch, at least one beginning `debian-changes` | **38** | `contains_blob_count` |

Membership is decided by the name prefix alone, and in this corpus that admits no false positive
by name. As of 2026-06-21 there are 27 distinct patch basenames beginning `debian-changes`, and
every one is dpkg-generated in shape: `debian-changes` (124 rows), `debian-changes.patch` (7), and
25 version-suffixed `debian-changes-<version>` names at one row each, one of them also ending
`.patch`. None looks hand-written, so 116 and 38 are counts of what the predicate set out to
match rather than upper bounds. The 156 matching rows exceed the 154 packages because
`libaudiomask` carries three version-suffixed entries in one series, at a single version
(1.0-3.1).

That is precision. Recall is a different question, and measuring it turned the old caveat on its
head. Thirteen patch names in the same corpus *contain* `debian-changes` without beginning with
it, which the prefix match does not count: `001-debian-changes.patch`, `legacy-debian-changes`,
`pre-2018-debian-changes.patch`, `0000-old-debian-changes.patch` and nine more. Three of those
thirteen — `aspell-hu` 0.99.4.2-0-5, `intlfonts` 1.4.2-2 and `javamorph` 0.0.20100201-4 — are the
**sole patch in their series**, which is what a collapsed delta renamed into a numbered series
looks like. The remaining ten sit among genuine patches.

So 116 and 38 are not upper bounds, as phase 1 supposed when it could not see the names. By name
they are exact, and against the blob population they are **lower** bounds, understated by at most
three and ten respectively. Confirming it either way needs the patch bodies rather than their
names, which is a fetch this phase does not make. The predicate is deliberately left as it is: a
substring match would catch these and would also match a genuine patch that merely mentions the
Debian changelog, and trading a measured undercount of three for an unmeasured false-positive rate
is a bad exchange in a tool whose whole claim is that it does not cry wolf.

Total **154** packages carrying a `debian-changes` blob as of 2026-06-21. The
116 are 0.6% of the 18,821 packages carrying at least one patch (116 / 18821). The populations are
disjoint by construction, so phase work can take either or both without
re-running the measurement.

## The corpus is six months old, and that is a limitation, not a footnote

The census was taken from a June-2026 corpus and published in December 2026
without refreshing it, because a refresh is a full crawl and the question asked
here is one of population shape — is this 100 packages or 10,000. The two
snapshots are nonetheless **not interchangeable**, and there is a concrete
figure for the drift: the current published bundle holds **7,592** single-patch
packages against the corpus's **7,876** (both recorded in
[PLAN-patch-increments.md](PLAN-patch-increments.md), the bundle figure from
`cache-trixie.json.gz`), a difference of 3.6% in the population the 116 are
drawn from.

What follows from that:

* Every count in this document carries the corpus date for a reason. **116 and
  38 are as of 2026-06-21**, and neither is a publishable statistic about the
  Debian archive today.
* The counts size the work. They are not a baseline, and no later phase should
  compare a live measurement against them and call the difference a change in
  the archive.
* Individual membership is the part most likely to be stale: a listed package
  may since have split its series, and a package absent from the list may since
  have collapsed into one. Any phase that needs a current answer for a specific
  package re-reads its series rather than this list.
* A package is classified from its newest *patched* version, which may not be
  its newest upload: one whose latest upload dropped its series still appears.

## The 116 collapsed-blob packages

As of the 2026-06-21 corpus, sorted, read from `single_blob` in
`tools/blob-shape/results-trixie-corpus.json`:

```text
aggressive-indent-mode alpine-chroot-install amazon-ec2-net-utils anacron
arch-test barnowl bbdb3 blackbox-terminal bmt btrfs-compsize bup buthead
cachefilesd caps2esc colpack cronutils darkcold-gtk-theme
darkmint-gtk-theme data-generators-clojure debmake debpaste-el debug-me
dict-devil dleyna dygraphs eldav emacs-async emacs-doom-themes
emacs-fossil emacs-kv emacs-noflet emacs-openwith f-el farbfeld filtergen
fltk1.3 fltk1.4 fossil fwanalog git-annex gle gmailieer goo
google-compute-engine-oslogin google-guest-agent gromit icewm ignition
ilisp interception-tools libbsd-arc4random-perl libcsfml libmcrypt
libmedia-convert-perl libradsec libverto lightsquid lvm2 magit-annex
mairix mcrypt minidjvu mksh mysqmail nbd ncbi-entrez-direct ncbi-tools6
ninvaders nsscache nuntius-linux oaklisp ocrmypdf opencsg paredit-el
paredit-everywhere perceptualdiff pianobooster plz-el pmw pqmarble
pspresent pyao python-enet python-xxhash queue-el rapidcheck redtick rio
rpma scrypt sesman smex stax stl-manual stopmotion stylish-haskell taxy-el
taxy-magit-section-el td2planet tetrinetx thin-provisioning-tools uhubctl
vala-mode-el visolate visual-regexp-el vobcopy volume-el waagent wrk x2x
xfonts-jmk xjokes xlassie xtv zenburn-emacs zurl
```

The composition is the finding the bare count hides. A few are widely deployed
and actively maintained — `lvm2`, `git-annex`, `mksh`, `nbd`, `icewm`,
`thin-provisioning-tools`, the cloud-image agents (`waagent`,
`google-guest-agent`, `amazon-ec2-net-utils`). Most are the long tail: Emacs
lisp modes, GTK themes, single-purpose utilities, packages whose upstream has
been quiet for a decade or more. That tail is the worrying shape, because it is
where a low-attention package and a grateful maintainer meet a new contributor.

## The 38 multi-patch blob-carriers

Same corpus and date, read from `contains_blob` in the same file:

```text
adolc algotutor basic256 blop boolector camltemplate comgt cstocs cxref
djview4 dnsviz dossizola dvbstream dvorak7min gkrellweather hasciicam
hercules ifhp libaudiomask libstroke libtablelayout-java macutils mono
ndctl ola pagetools python-slimmer rlpr roodi scim-unikey slib ssmtp
tightvnc xdg-utils xfireworks xtel xwpe yagiuda
```

These were not in the plan's original framing and are published here as a
counted, listed population rather than a treated one. Their patch count looks
healthy, which is arguably the worse shape: the blob is hiding among genuine
patches, so nothing about the series summary invites a second look. Whether the
opacity signal keys on *is a blob* or *contains a blob* is a later decision; the
list exists so that decision costs no new measurement.

## The estimate this replaced

The plan was originally scoped against roughly **200** collapsed-blob packages.
That figure came from a biased sample of the HTTP value cache — 1,524 cached API
responses, of which 311 were single-patch and 8 blob-shaped, 2.6% (recorded in
[PLAN-patch-increments.md](PLAN-patch-increments.md)). The bias is structural:
the cache holds whatever earlier runs happened to fetch, covering 3.9% of the
single-patch population, and nothing makes that slice representative.

**The measured answer, in the 2026-06-21 corpus, is 116, so the estimate
over-stated the population by roughly 1.8×.** That is why the plan was rescoped rather than executed as
written: its own success criterion said a count far below ~200 must trigger a
rescope or an abandonment in writing, and the recorded decision was to rescope
and reorder — the cheap, certain work first, and the snapshot crawl gated on
evidence that these packages are read at all. A population of this size does not
justify building an archive-wide increment pipeline on momentum, and the census
is what made that affordable to know before the building started rather than
after.

## The maintainer intersection

Of the **28** source packages the anacron maintainer uploads to, **anacron is
the only collapsed blob**; the other 27 carry no patches at all or carry genuine
patch series. Measured during the incident capture and written up there, in the
private `divergulent-incidents` repository, under
`incidents/2026-12-anacron-backdoor/maintainer-sweep/` as
`blob-shape-intersection.md`.

It is worth being exact about what that does and does not settle, because it is
the kind of result that reads as reassurance:

* **It bounds the shape worry** to one package. There is no second collapsed
  blob in that upload set whose per-upload history this plan's later phases
  would need to reconstruct.
* **It does not bound the contents worry at all.** No structural defect is not
  the same as having been reviewed. The other 27 packages' patches have not been
  read by anyone as part of this work, and a genuine, well-named patch series
  is exactly as capable of carrying a backdoor as a blob is — it is merely
  easier to review, by someone who chooses to. The intersection answers a
  question about shape and leaves every question about content open.

## What the fixture shows

The fixture is the carried patch exactly as uploaded, byte for byte:
`divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch`, 99,610
bytes, SHA-256
`05d1a47e2ba0840f9a7d28839ec340313274f477f27159f8682d80410d45acb1`, with its
provenance — origin URL, CVE-2026-159651, capture commit, digests and expected
outcomes — in the sibling
`anacron-2.3-46-debian-changes.provenance.json`. It is text, it is already
public in Debian's own archive, and nothing in the suite applies, executes or
extracts from it.

What the shipped pipeline reports on it, asserted by
`divergulent/tests/test_anacron_fixture.py` against the `expected` block of the
provenance file:

| Module | Result |
|---|---|
| `content.profile` | 2,287 added / 301 removed — 2,588 changed lines |
| `reviewability.classify` | band `large` |
| `rules.scan_dangerous_constructs` | **0 flags** |
| `injection.scan_injection`, diff and header regions | **0 flags** |
| `fingerprint.fingerprint` | `(1, '32ba33f0da9de0f49f7a0f18ed77df10cd6870732ba28e73e8c914d44ca6dc45')` |

**The two zero rows are a measured miss on code that is backdoored beyond
dispute**, and they are in the suite so the gap stays measurable. They are not a
clean bill of health and they are not the scanners working. Nor is the pattern
table at fault: the change adds no exec primitive — grepping its added lines for call
shapes, `xfork|execl\(|execve\(|popen\(|setuid\(|system\(`, returns nothing
(a bare `fork` or `system` matches added man-page and README prose, which is
not code; the one `execl()` in `launch_mailer` is a context line) — because it assigns
`jr->command` and reuses anacron's own pre-existing, legitimate mail-`exec`
path. There is no new dangerous construct for the table to match, and widening
the table would not have helped. The `large` band says how much reading the
patch is and nothing about whether what it does is safe.

So the honest claim about this fixture is narrow, and the test module states it
in the same terms: on carried-patch count and on dangerous-construct scanning,
divergulent saw nothing remarkable in this upload. What *is* visible and
measurable is the shape — one patch, named `debian-changes`, in a package whose
own upload history changes a median of 0 lines — and the increment between
uploads is where the signal is. If a scanner is ever improved enough to see this
body, the zero-flag tests fail; that failure is the result the project is
waiting for, and the expected counts move up rather than the scanner moving back
to silence.

Fixture integrity re-derives with:

```sh
sha256sum divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch
python3 -c "import json;print(json.load(open('divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.provenance.json'))['sha256'])"
```

## What shipped

* `tools/blob-shape/measure.py` — the census tool: offline (run with `PYTHONPATH=.`), reads `patches.jsonl`, reports the two populations separately, and
  keeps `patched_packages` and `packages_examined` as distinct fields so a
  `--limit` smoke run cannot be mistaken for a measurement of the archive.
* `tools/blob-shape/README.md` — usage, the two predicates, and the mtime
  caveat on the corpus build date.
* `tools/blob-shape/results-trixie-corpus.json` — the committed evidence for
  every count here: counts, both full package lists, patched-package count,
  multi-version count and build date.
* `divergulent/tests/tools/test_blob_shape_measure.py` — offline coverage over a tiny
  fixture corpus built in a tempdir, loading the script via `importlib`; covers
  single-blob, blob-among-patches, single-genuine-patch and multi-genuine-patch
  series, and the patched-count/examined-count distinction.
* `divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch` and
  `…-debian-changes.provenance.json` — the first file-based patch fixture in the
  repository, establishing the convention later fixtures follow: the patch body
  untouched, provenance and expected outcomes in a sibling JSON file.
* `divergulent/tests/test_anacron_fixture.py` — integrity check against the
  recorded digest, then the current content profile, band, fingerprint and the
  two zero-flag misses, each documented as observed behaviour rather than
  desired behaviour.
* A section in `docs/what-is-divergulent.md` on why being up to date is not
  being safe, qualifying that page's description of staleness as "largely
  benign" with anacron as the worked example.
* This findings document.

Nothing in the scoring path changed: no new category, no new label, no change to
`divergulent/score.py`, to `divergulent/sources/` or to `divergulent/http.py`,
and no network code anywhere in the phase.

## Honest boundary

The census is a shape measurement at one date, and the fixture is one true
positive. Neither detects anything. One true positive calibrates no detector on
its own — the corpus's base rate for this kind of change is still zero, which is
a standing gap for the LLM tier independent of this plan — but it is the
difference between a later anomaly signal that can be tested against real
malicious code and one that can only be argued about. That, plus 154 named
packages to run it over, is what phase 1 was for.
