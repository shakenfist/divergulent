# The increment observation

A source package that carries its whole Debian delta as one collapsed patch
([an opaque patch series](usage.md#opaque-patch-series)) puts every upload's
work into one blob, and the blob is what gets reviewed. The **increment** is
the upstream source that a single upload changed: the difference between two
reconstructed source trees, with `debian/` excluded. Recorded on the blob, it
lets a reviewer read one upload's work beside the whole.

[The increment store](increment-store.md) describes how the trees are rebuilt,
how uploads are paired and why `debian/` is left out. The pairs are neighbours
in version order, which is not necessarily ancestry. This page is about what
reaches the classification ledger.

## An observation, never a decision

An increment describes a patch and does not adjudicate it. The ledger records
a category verdict as a decision and anything merely noticed about a patch as
an observation, and an increment is the second kind: a fingerprint carrying one
stays whatever category its blob was decided to be. It changes no queue
priority, size band or triage routing.

`tools/increments/record.py` writes the rows, and
[its README](https://github.com/shakenfist/divergulent/blob/develop/tools/increments/README.md)
covers how to run it. Each observation has kind `increment` and holds:

- `detail`: the source package, the two versions, the lines added, removed and
  changed, the number of binary files that differ, the line ceiling, and
  whether the diff was cut at it;
- `evidence`: the unified diff.

The review tools (the terminal and web front-ends) show each increment's size
and diff alongside the blob, which is still shown in full. A fingerprint with
no increment displays as it would without this feature.

## What it is keyed on

The observation is keyed on the fingerprint of the blob belonging to the
later upload of the pair (the *to* side). The observation table has no package
or version column. Within a pair the fingerprint is enough: an increment is
recorded only when the blob's normalised text changed, so the two uploads have
different fingerprints.

**Across a whole history the fingerprint is not an identity.** A revert
restores an earlier blob exactly, so one fingerprint is then the to side of two
uploads with two different increments. This happened twice among 395
candidates: `nbd 1:3.26.1-4` restores the blob of `1:3.26.1-2` byte for byte,
and `ocrmypdf 6.2.4-1` restores that of `6.2.2-2`. The same applies to any two
blobs, in any packages, that normalise alike.

The recorder fails closed. A fingerprint that already carries a different live
increment is left alone and the second one is reported in the run's summary,
not written. A reviewer of that blob therefore sees only the increment recorded
first, which may belong to the other upload; the package and versions on its
size line say which one it is. If the ledger does hold more than one live
increment for a fingerprint, the review tools show all of them and say that it
cannot tell which upload each belongs to.

## Which pairs get no increment

Of the 3,950 pairs in the measured store:

| Pairs | Outcome |
|------:|---------|
| 393 | recorded |
| 1,380 | the two uploads are built on different upstream tarballs |
| 1,124 | no line of upstream source changed |
| 764 | one upload or both has no blob |
| 106 | both uploads' blobs have the same fingerprint |
| 7 | an upload carries several blobs, so there is no single key |
| 2 | the fingerprint already carries a different increment |
| 173 | the pair could not be measured |
| 1 | the package has no pair of uploads to compare |

A pair built on different upstream tarballs has no count and no diff, because
comparing the trees would mostly measure what upstream released. A change to
binary files alone changes no lines, so it gets no observation either.

The 764 need explaining, since these packages were chosen for carrying a blob.
The list of 154 packages comes from a census of one version of each, in a June
2026 corpus snapshot. Other uploads of the same package need not look like
that one, and an increment can only be keyed where the blob exists on both
sides. Most uploads lacking a blob here are format `1.0`, which keeps the delta
in a `.diff.gz` that usually has no `debian/patches/` at all. `ilisp`, for one,
is format `1.0` up to `5.12.0+cvs.2004.12.26-8` and carries a `debian-changes`
blob only from the next upload on. The rest are native packages and
`3.0 (quilt)` uploads without a `debian-changes` patch.

## The diff is bounded, the counts are not

The diff in `evidence` is cut at 5,000 lines, the size past which
divergulent already treats a patch as too large to review
(`REVIEWABILITY_OVERSIZED_LINES`). The counts in `detail` stay exact, because
they are measured from the two trees and not read back out of the diff. They
leave out empty lines, so they need not equal the number of `+` and `-` lines
in the diff. The 393 recorded observations carry 8.3 MiB of evidence, the
largest 249,752 bytes.

Binary files have no body in the diff. The function that produces it,
`tree_increment`, returns their *names* in `TreeIncrement.binary_files`; the
`detail` of an observation holds only their *count*, and the names are not
stored.

## Nothing reaches a client

Increments are curation-side. No client command computes or reads one, and the
published classification bundle gains no key and no schema change: the bundle
exporter drops raw evidence and takes nothing from increment observations. They
are part of the ledger, and so of the ledger's own
[text export](patch-classification.md), which carries evidence inline. Rows are
sharded by the week they were observed, so all 393 land in one week's shard and
add at least their 8.3 MiB to it, against a largest shard near 20 MB and
GitHub's push warning at 50 MB. Recording many more in one week needs that sum
done first.

## Do not just raise the rule version

`INCREMENT_VERSION`, in `divergulent/classify/increment.py`, is recorded on
every observation as its rule version. Raising it on its own breaks the rows
already there:

- the recorder looks only for live rows under the *current* version, so a
  re-run does not see the old ones;
- nothing supersedes an increment, so the new row is appended beside the old
  one, which stays live;
- the reader ignores the rule version on purpose, so that an older measurement
  is still shown.

Every re-recorded fingerprint would then read as ambiguous. Whoever changes
what an increment means has to supersede the old rows as part of that change.
