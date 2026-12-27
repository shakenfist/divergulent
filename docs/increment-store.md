# The increment store

Some source packages carry their whole Debian delta as one collapsed patch
([an opaque patch series](usage.md#opaque-patch-series)), so the patch cannot
say which upload changed what. The increment store recovers that: for each pair
of uploads that are neighbours in version order, it records how many lines of
upstream source differ between them.

It is curation-side measurement. A client never fetches or computes it, the
crawl writes nothing to the classification ledger, and it does not judge
whether a number is large. A separate tool records some of these pairs in the
ledger, with the diff itself, for reviewers:
[the increment observation](increment-observation.md).

## How a number is produced

[snapshot.debian.org](https://snapshot.debian.org) keeps every source upload
Debian has published. For each upload of a package, the crawl fetches its
`.dsc` and the files the `.dsc` binds together, rebuilds the source tree with
`dpkg-source -x`, and compares that tree with the previous upload's using
`diff`. The host therefore needs `dpkg-dev` and `diffutils`.

The crawl is a tool in a source checkout, not part of the installed CLI. How to
run it, its flags and its request pacing are in
[tools/increments/README.md](https://github.com/shakenfist/divergulent/blob/develop/tools/increments/README.md).
The archive is run by volunteers, so the crawl spreads its downloads over a
time budget instead of fetching as fast as it is allowed to.

Uploads whose version cannot be parsed are left out, so a pair either side of one measures two uploads rather than one.
Uploads are paired in Debian version order. That is not necessarily the order
they were published in, nor their ancestry: a security update or backport sorts
between uploads it may not descend from, so read its pairs with that in mind.

The archives are untrusted, and may hold working malicious code. Nothing
unpacked is built or run, symbolic links are not followed when comparing, and
an upload declaring more content than the extraction limit is refused before it
is unpacked. That limit is checked against the sum of the upload's declared
download sizes, so it also caps what is fetched for one upload.

Each downloaded file must match the SHA-1 that snapshot.debian.org lists it by,
which is the only index hash the archive publishes. The trust assumption is
snapshot.debian.org over TLS: the `.dsc` maintainer signature is not verified,
and the `.dsc`'s own SHA-256 fields, checked by `dpkg-source`, are what protect
the tarballs.

## What a row means

`increments.jsonl`, in the crawl's work directory, holds one JSON object per
line, keyed by `(source_package, from_version, to_version)`. The file is only
ever appended to, so a retried pair appears more than once: **the last row for
a key is the answer.**

| `state` | Meaning |
|---------|---------|
| `delta` | the pair was measured: `added`, `removed`, `changed` (their sum) and `binary_files` |
| `orig-changed` | the two uploads do not list the same upstream tarballs; `from_origs` and `to_origs` give names and checksums, and there is no count |
| `error` | the pair could not be measured; `error` says why |
| `no-pairs` | the archive holds fewer than two usable versions of the package; both version fields are null |

Every field is present in every row, and is null where it does not apply.

`binary_files` counts files that differ but have no lines to count, so an
upload that replaced only such a file does not read as having changed nothing.
An empty line counts on neither side. A line holding only whitespace does
count. A renamed file counts as one removed and one added, and a change of
permissions alone is not counted.

## Why `debian/` is excluded

The question is what an upload did to upstream's source. `debian/` is the
distribution's own directory: its changelog, its build rules and, for a
`3.0 (quilt)` package, the patch files themselves. Counting it would give a
packaging-only upload a large number, and would count a patched change twice,
once as the patch text and once as its effect on the source it applies to.
`.pc/`, the unpacker's own working state, is left out too. Both are excluded at
the top of the tree only; a `debian` directory further down belongs to
upstream.

## Why a moved orig produces no number

The "orig" is the upstream tarball an upload is built on. When two uploads are
built on different origs, a diff between their trees mostly measures what
upstream released, with the distribution's change somewhere inside it. No count
from that diff would be comparable with the others, so the pair is recorded as
`orig-changed` and neither tree is unpacked.

An orig is identified by its file name and a checksum the `.dsc` gives for it.
A `.dsc` records checksums in several fields, and which of them are present
depends on when the upload was made rather than on its source format: the
archive began recording `Checksums-Sha256` at a point in time, and uploads from
before it carry only the `Files` field, which holds MD5s. Every field is read,
and a pair is compared on the strongest algorithm both of its uploads record. An
MD5 used this way tells one tarball from another; it does not vouch for either.

Taking instead the strongest field each upload happens to offer is a trap twice
over. Two uploads from before the change then appear to list no orig at all and
compare as equal, so two different upstream releases are diffed as though one
followed from the other. And a pair straddling the change compares an MD5
against a SHA-256, so a tarball that never moved reads as a move -- which
discards exactly the revision-only pairs the store exists to measure.

For the same reason these two cases are kept apart:

- A `.dsc` that lists files but no orig is a native package. Two of those have
  no upstream tarball to differ, and are compared.
- A `.dsc` whose checksums cannot be read at all is an `error` row. Nothing is
  known about its origs, which must never be taken to mean they are the same.
- A pair whose two uploads record no algorithm in common is an `error` row, for
  the same reason: the comparison fails rather than guessing.

## Why a failure is a row and not a gap

A missing row could mean that the pair has not been reached, that it could not
be measured, or that someone dropped it. An explicit `error` row keeps the
store an account of everything attempted, and keeps a failure from being read
as an upload that changed nothing.

The HTTP client reports a missing file, throttling, a server error and a
timeout identically. A row's error begins `fetch-failed`, `refused`,
`reconstruct-failed`, `local-failed` or `no-dsc`. A restarted crawl retries
`fetch-failed` rows and `local-failed` rows (a fault on the crawling host, such
as a full disk, not in the archive), and believes all the others. So
`fetch-failed` does not show that retrying will help: throttling and a 404 look
alike. A file too large to fetch is not left to that. The client refuses any
response over 64 MiB, so an upload declaring a larger file is caught on its
declared size before anything is fetched and recorded as `refused`, which is
terminal -- that is why `refused` is a prefix of its own rather than another
way for a download to fail.

A package whose version list could not be fetched gets an `error` row with both
versions null. If a later run lists it, its pairs get rows of their own and the
old row stays behind, superseded by nothing.
