# Blob-shape measurement

Counts the source packages whose Debian changes arrive as a `debian-changes`
blob: one patch file holding changes that were not split into a quilt series,
under a name that says nothing about what it does. This is a measurement tool,
not shipped classifier code. No ledger writes, no scoring, no network.

## measure.py

Standard library only. Unlike
[the generated-marking tool](../generated-marking/README.md), it reads
`patches.jsonl` rather than the sqlite index, on purpose, so it runs against a
corpus whose index has not been built.

It groups patch names by source package and reports two disjoint populations:

* `single_blob` -- exactly one patch, whose name starts with `debian-changes`;
* `contains_blob` -- more than one patch, at least one of whose names starts
  with `debian-changes`.

If a package appears at more than one version, only the highest version by
plain string sort is counted. This is a simplification: it is not Debian
version ordering, so check for multiple versions before trusting a count from a
corpus that has them.

The corpus build date is the modification time of `packages.jsonl`, in UTC. A
copy of a corpus which does not preserve modification times will report the
date of the copy instead.

### Usage

```bash
python3 tools/blob-shape/measure.py \
    /path/to/reviews/corpus --output /tmp/blob-shape.json
```

Use `--limit N` for a smoke run over the first N packages in name order.

Output: the counts to stdout and, with `--output`, the full report as sorted,
deterministic JSON: `corpus_build_date`, `total_packages`, `packages_examined`
and each population as a sorted package list with its count.

`total_packages` is always the corpus's own size; `packages_examined` is how
many were classified, which differs only under `--limit`. They are separate
fields so that a smoke run's output cannot be mistaken for a measurement of
the whole corpus.
