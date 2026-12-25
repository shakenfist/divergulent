#!/usr/bin/env python3
"""Count the packages in a patch corpus whose Debian changes are a ``debian-changes`` blob.

A patch named ``debian-changes*`` is one quilt series entry holding a source package's whole Debian
delta, as ``single-debian-patch`` produces, under a name that says nothing about what it does.
This walks ``<corpus_dir>/patches.jsonl``, groups the patch names by source package, and
reports two disjoint populations:

* ``single_blob`` -- the package carries exactly one patch and it is a ``debian-changes`` blob;
* ``contains_blob`` -- the package carries more than one patch and at least one is a blob.

The report also carries the corpus's own build date, taken from the mtime of
``<corpus_dir>/packages.jsonl``. The corpus is only read, never written, and there is no network
access.

Run from the repository root with ``PYTHONPATH=.`` so that versions are ordered by
``divergulent.debversion``, not by string comparison.

Usage:

    PYTHONPATH=. python3 tools/blob-shape/measure.py <corpus_dir> [--output results.json] [--limit N]
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from collections import defaultdict

from divergulent import debversion

_BLOB_PREFIX = 'debian-changes'


def read_patch_names(corpus_dir: str) -> tuple[dict[str, list[str]], int]:
    """``({source_package: [patch_name, ...]}, packages_with_multiple_versions)`` from ``patches.jsonl``.

    A package present at more than one version is classified from its highest version *that carries
    patches* in Debian ordering (a package whose newest upload dropped its series is classified from the last patched
    one); the second value counts those packages. Repeated rows for one patch (a resumed crawl re-emits them) count
    once, so a duplicate cannot move a package between populations.
    """
    path = os.path.join(corpus_dir, 'patches.jsonl')
    versions: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    with open(path, encoding='utf-8') as handle:
        for number, line in enumerate(handle, start=1):
            try:
                row = json.loads(line)
                package, version, patch_name = row['source_package'], row['version'], row['patch_name']
                debversion.parse(version)
                if not isinstance(patch_name, str):
                    raise TypeError('patch_name is not a string')
                if patch_name not in versions[package][version]:
                    versions[package][version].append(patch_name)
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError('%s:%d: unusable row (%s: %s)' % (path, number, type(exc).__name__, exc)) from exc
    selected = {
        package: by_version[max(by_version, key=debversion.parse)] for package, by_version in versions.items()}
    multiple = sum(1 for by_version in versions.values() if len(by_version) > 1)
    return selected, multiple


def corpus_build_date(corpus_dir: str) -> str:
    """The mtime of ``packages.jsonl`` as an ISO 8601 UTC timestamp."""
    mtime = os.path.getmtime(os.path.join(corpus_dir, 'packages.jsonl'))
    return datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc).isoformat(timespec='seconds')


def build_report(corpus_dir: str, limit: int | None = None) -> dict:
    """Classify every package in ``corpus_dir`` and return the report as a plain dict.

    ``patched_packages`` is the number of packages carrying at least one patch -- the population
    ``patches.jsonl`` describes, not every package the corpus visited.

    ``limit`` restricts the walk to the first N packages in name order.
    """
    patch_names, packages_with_multiple_versions = read_patch_names(corpus_dir)
    packages = sorted(patch_names)
    patched_packages = len(packages)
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
        'patched_packages': patched_packages,
        'packages_with_multiple_versions': packages_with_multiple_versions,
        'packages_examined': len(packages),
        'single_blob_count': len(single_blob),
        'single_blob': single_blob,
        'contains_blob_count': len(contains_blob),
        'contains_blob': contains_blob,
    }


def print_summary(report: dict) -> None:
    """A counts-only human summary of ``report`` to stdout."""
    print('corpus built %s, %d packages carrying patches' % (report['corpus_build_date'], report['patched_packages']))
    if report['packages_examined'] != report['patched_packages']:
        print('  examined      %d (limited)' % report['packages_examined'])
    print('  single_blob   %d' % report['single_blob_count'])
    print('  contains_blob %d' % report['contains_blob_count'])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('corpus_dir', help='corpus directory (patches.jsonl + packages.jsonl)')
    parser.add_argument('--output', default=None, help='write the full JSON report to this path')
    parser.add_argument('--limit', type=int, default=None, help='classify only the first N packages (smoke runs)')
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        print('error: --limit must be at least 1', file=sys.stderr)
        return 2

    for name in ('patches.jsonl', 'packages.jsonl'):
        path = os.path.join(args.corpus_dir, name)
        if not os.path.isfile(path):
            print('error: %s not found; expected a corpus directory holding patches.jsonl and packages.jsonl' % path,
                  file=sys.stderr)
            return 2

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
