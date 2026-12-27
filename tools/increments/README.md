# Increments

Recovers, for each opaque source package, how much upstream source every one of
its uploads changed, by rebuilding consecutive uploads from
snapshot.debian.org and comparing the trees, and puts what it recovered in
front of a reviewer. Both tools are curation-side: no scoring, nothing a client
fetches. `crawl.py` measures and writes nothing but its own results;
`record.py` writes observations to the classification ledger, which no client
reads. How to read the results, and why they look as they do, is in
[the increment store](../../docs/increment-store.md).

## crawl.py

Needs `PYTHONPATH=.` from the repository root, for `divergulent.reconstruct`
and the snapshot adapter, and `dpkg-dev` and `diffutils` on the host.

The worklist is the committed
[blob-shape census](../blob-shape/results-trixie-corpus.json): the packages
carrying a single `debian-changes` blob plus those carrying one among several
patches, 154 together. The census's own corpus build date is recorded with the
results, because which packages are on that list ages faster than how many are.

### Usage

```bash
PYTHONPATH=. python3 tools/increments/crawl.py \
    --work-dir /path/outside/the/checkout/increments
```

| Flag | Default | What it does |
|------|---------|--------------|
| `--work-dir` | required | the file store, the results and the run log; refused inside the checkout |
| `--worklist` | the committed census | a blob-shape census report naming the packages |
| `--budget-hours` | 12 | hours to spread the requests over |
| `--limit` | all | crawl only the first N packages in name order |
| `--max-bytes-total` | 2 GiB | refuse to fetch past this many bytes in one run |
| `--max-extract-bytes` | 256 MiB | refuse an upload declaring more content than this, counted as the sum of its files' declared download sizes (the same number also caps what is fetched); one file may not exceed the 64 MiB a single HTTP response carries, and an upload declaring one is refused outright rather than left as a download to retry |
| `--cache-dir` | the project default | where the index responses are cached |
| `--quiet` | off | suppress progress output |

### Pace

Every package's version list is enumerated before anything is downloaded, at
the project's default rate. That gives the number of uploads, and so the
requests still to come -- a file index, a `.dsc` and the packaging files each,
with one upstream tarball shared by the uploads built from it. The budget
divided by that is the interval between requests, never faster than 1 s and
never slower than 10 s, applied as a `snapshot.debian.org` entry in the HTTP
client's per-host intervals. It is printed before the first download.

The budget paces the requests, not the run: unpacking and comparing happen
between them and add to the elapsed time.

A small `--limit` run is therefore slower per package than the full crawl, not
faster: a few hundred uploads divided into twelve hours lands on the 10 s
ceiling, so a ten-package trial spends hours. Give a trial a budget its size
deserves -- `--budget-hours 0.5` -- rather than the default.

### Output

`increments.jsonl` under the work directory, append-only, one row appended per attempt at a
`(source_package, from_version, to_version)`; the last row for a key is the answer:

| Field | Meaning |
|-------|---------|
| `state` | `delta`, `orig-changed`, `error`, or `no-pairs` for a package with fewer than two uploads |
| `added`, `removed`, `changed`, `binary_files` | the measurement, for a `delta` row; `changed` is added plus removed |
| `from_origs`, `to_origs` | each upload's upstream tarballs and their checksums, for an `orig-changed` row; the algorithm is the strongest the two uploads have in common, so a pair reaching back before the archive recorded more than an MD5 is compared, and reported, on MD5s |
| `error` | why the pair could not be measured, for an `error` row |

Every field is present in every row, null where it does not apply. A pair that
could not be measured is a row with an error, never a missing row: the client
cannot tell a 404 from a throttle, so a gap would be indistinguishable from an
upload that changed nothing.

A restart reads the file and skips what it holds, redoing only rows whose error
begins `fetch-failed` or `local-failed` -- the archive may have been throttling,
and a fault on this host may have passed. Fetched
files live under `files/<package>/by-hash/`, hard-linked into
`files/<package>/<version>/` so each upload's components sit in one directory
for `dpkg-source`; a file already stored is never fetched again.

`runs.jsonl` records one row per invocation: the worklist and its corpus build
date, the interval, the counts and the bytes fetched.

## record.py

Turns the crawl's measurements into something a reviewer meets: for each pair
of uploads that changed upstream source, one `increment` observation on the
fingerprint of the to-side upload's blob, carrying the counts in its `detail`
and the diff as its `evidence`. Needs `PYTHONPATH=.`, and `dpkg-dev` and
`diffutils`, for the same reason the crawl does -- the trees are rebuilt from
the stored `.dsc` files each time rather than kept.

### Usage

```bash
PYTHONPATH=. python3 tools/increments/record.py --data /path/to/data-root
```

| Flag | Default | What it does |
|------|---------|--------------|
| `--data` | discovered | the curation data root, resolved as the curation commands resolve it |
| `--store` | `<data-root>/increments/increments.jsonl` | the crawl results to read; the upload files are expected beside it, under `files/` |
| `--ledger` | `<data-root>/corpus/ledger.sqlite` | the ledger to append to; it must already be built |
| `--workspace` | `<store dir>/record-unpack` | where the trees are unpacked and deleted again |
| `--max-lines` | 5000 | cut an increment diff past this many lines |
| `--limit` | all | consider only the first N pairs in key order |
| `--dry-run` | off | measure and report without appending anything |
| `--quiet` | off | suppress progress output |

### What is recorded, and what is not

A pair earns an observation only when the crawl measured it as a `delta` of
more than zero lines **and** the two uploads' blobs have different
fingerprints. Everything else is passed over under its own counted reason,
printed in the summary with a few example packages:

| Reason | What it means |
|--------|---------------|
| `orig-changed` | the pair was built from different upstream tarballs, so the trees are not comparable |
| `error` | the crawl could not measure the pair |
| `no-pairs` | the package has fewer than two uploads |
| `unknown-state` | the row is in a state this tool does not know, which is a store written by a newer crawl |
| `unchanged` | the upload changed no line of upstream source, which is also how an upload that changed only a binary file reads, since the reason is decided on the line counts alone (no such pair is in the store) |
| `missing-upload` | the stored `.dsc` is absent, or the upload directory holds more than one |
| `unpack-failed` | `dpkg-source` would not rebuild the upload |
| `no-blob` | an upload carries no `debian-changes` patch, so there is no fingerprint to key on |
| `several-blobs` | an upload carries more than one, so no single fingerprint is the upload's |
| `same-blob` | both uploads' blobs normalise to one fingerprint, so no blob changed to review |
| `empty-increment` | the rebuilt trees differ in no text |
| `increment-failed` | the trees could not be compared |
| `already-recorded` | this increment is already live in the ledger |
| `recorded-differently` | this pair's increment is already live with another line ceiling, counts or diff, which is how every recorded pair reads after a change of `--max-lines` |
| `conflicting` | the fingerprint already carries another pair's live increment |

The counts sum to the pairs not recorded, and the tool exits non-zero if they
do not: a pair quietly dropped would be indistinguishable from an upload that
genuinely changed nothing, which is the one answer this must never fake.

`no-blob` is the large surprise in the store. The worklist is a census of
packages carrying a blob *now*, and an upload from before the package moved to
`3.0 (quilt)` carries no `debian/patches` at all, so a good share of the
archive's history has nothing to key an observation on.

### Re-running

Appending is idempotent: a pair whose observation is already live under this
rule identity is skipped, and nothing is ever superseded. A second run over the
same store appends no row, so an interrupted run is resumed by running it
again. Each observation is committed as it is appended, which is what makes
that true of a run killed halfway. A second run with a different `--max-lines`
appends nothing either, and does not re-cut the diffs already recorded.
