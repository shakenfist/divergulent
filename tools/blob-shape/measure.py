#!/usr/bin/env python3
"""Count the packages in a patch corpus whose Debian changes are a ``debian-changes`` blob.

A patch named ``debian-changes*`` is what a source package carries when its Debian changes were
not split into a quilt series, so one file holds them all and its name says nothing about what it
does. This walks ``<corpus_dir>/patches.jsonl``, groups the patch names by source package, and
reports two disjoint populations:

* ``single_blob`` -- the package carries exactly one patch and it is a ``debian-changes`` blob;
* ``contains_blob`` -- the package carries more than one patch and at least one is a blob.

The report also carries the corpus's own build date, taken from the mtime of
``<corpus_dir>/packages.jsonl``. The corpus is only read, never written, and there is no network
access.

Usage:

    python3 tools/blob-shape/measure.py <corpus_dir> [--output results.json] [--limit N]
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from collections import defaultdict

_BLOB_PREFIX = 'debian-changes'


def read_patch_names(corpus_dir: str) -> dict[str, list[str]]:
    """``{source_package: [patch_name, ...]}`` from ``patches.jsonl``.

    If a package is present at more than one version, only the highest by plain string sort is
    kept. That is not Debian version ordering.
    """
    versions: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    with open(os.path.join(corpus_dir, 'patches.jsonl'), encoding='utf-8') as handle:
        for line in handle:
            row = json.loads(line)
            versions[row['source_package']][row['version']].append(row['patch_name'])
    return {package: by_version[max(by_version)] for package, by_version in versions.items()}


def corpus_build_date(corpus_dir: str) -> str:
    """The mtime of ``packages.jsonl`` as an ISO 8601 UTC timestamp."""
    mtime = os.path.getmtime(os.path.join(corpus_dir, 'packages.jsonl'))
    return datetime.datetime.fromtimestamp(mtime, tz=datetime.UTC).isoformat(timespec='seconds')


def build_report(corpus_dir: str, limit: int | None = None) -> dict:
    """Classify every package in ``corpus_dir`` and return the report as a plain dict.

    ``limit`` restricts the walk to the first N packages in name order.
    """
    patch_names = read_patch_names(corpus_dir)
    packages = sorted(patch_names)
    total_packages = len(packages)
    if limit is not None:
        packages = packages[:limit]

    single_blob = []
    contains_blob = []
    for package in packages:
        names = patch_names[package]
        if not any(name.startswith(_BLOB_PREFIX) for name in names):
            continue
        if len(names) == 1:
            single_blob.append(package)
        else:
            contains_blob.append(package)

    return {
        'corpus_build_date': corpus_build_date(corpus_dir),
        'total_packages': total_packages,
        'packages_examined': len(packages),
        'single_blob_count': len(single_blob),
        'single_blob': single_blob,
        'contains_blob_count': len(contains_blob),
        'contains_blob': contains_blob,
    }


def print_summary(report: dict) -> None:
    """A counts-only human summary of ``report`` to stdout."""
    print('corpus built %s, %d packages' % (report['corpus_build_date'], report['total_packages']))
    if report['packages_examined'] != report['total_packages']:
        print('  examined      %d (limited)' % report['packages_examined'])
    print('  single_blob   %d' % report['single_blob_count'])
    print('  contains_blob %d' % report['contains_blob_count'])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('corpus_dir', help='corpus directory (patches.jsonl + packages.jsonl)')
    parser.add_argument('--output', default=None, help='write the full JSON report to this path')
    parser.add_argument('--limit', type=int, default=None, help='classify only the first N packages (smoke runs)')
    args = parser.parse_args(argv)

    report = build_report(args.corpus_dir, limit=args.limit)
    print_summary(report)

    if args.output:
        with open(args.output, 'w', encoding='utf-8') as handle:
            json.dump(report, handle, sort_keys=True, indent=2)
            handle.write('\n')
        print('\nwrote results to %s' % args.output)

    return 0


if __name__ == '__main__':
    sys.exit(main())
