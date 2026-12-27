#!/usr/bin/env python3
"""Crawl snapshot.debian.org for how much upstream source each upload of an opaque package changed.

A collapsed-blob source package carries its whole Debian delta as one patch, so
the patch itself says nothing about which upload changed what.
``divergulent.reconstruct`` answers that for one pair of uploads; this walks
every opaque package over every upload the archive holds, and records one row
per consecutive pair.

The worklist is the committed blob-shape census. Its two populations -- a
package carrying one patch that is a blob, and one carrying several of which at
least one is -- are together the opaque packages. The census records the date
of the corpus it was measured from, which is kept alongside the results,
because which packages are in that list ages faster than how many there are.

The archive is volunteer-run and this is tens of thousands of requests, so the
run spends a time budget rather than fetching at the project's default rate.
Every package's version list is enumerated before anything is downloaded, which
gives the number of uploads and so the number of requests still to come; the
budget divided by that is the interval between requests, bounded so the crawl
is never faster than the project default and never slower than ten seconds
apart. The budget paces the requests rather than the run: unpacking and
comparing happen between them and add to the elapsed time.

Resumability is the point of the layout, because a run of this length will be
interrupted. ``increments.jsonl`` under the work directory is the honest
accounting: one row per attempt at a ``(package, from_version, to_version)``,
appended as each pair finishes (the last row for a key is the answer), with a pair that could not be computed recorded
as a row carrying an error rather than left as a gap. A restart reads that file
and skips what it holds, retrying only rows whose error was a failed fetch --
which the client cannot tell from throttling, so a blip is never baked in.
Fetched files are stored under the hash the archive publishes them by, so a
file already on disk is never fetched again and two uploads built from the same
upstream tarball share one copy of it.

Nothing here judges a number: the rows carry counts, and what is notable about
a count is a question for something else.

Usage:

    PYTHONPATH=. python3 tools/increments/crawl.py --work-dir /path/outside/the/checkout
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import sys
import urllib.parse
from collections.abc import Callable, Container
from dataclasses import dataclass
from pathlib import Path

from divergulent import reconstruct
from divergulent.cache import Cache, default_cache_dir
from divergulent.http import HttpClient, MAX_RESPONSE_BYTES
from divergulent.progress import Progress
from divergulent.sources import snapshot
from divergulent.sources.snapshot import SnapshotFailure, SnapshotSource


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_WORKLIST = os.path.join(REPO_ROOT, 'tools', 'blob-shape', 'results-trixie-corpus.json')

RESULTS_NAME = 'increments.jsonl'
RUNS_NAME = 'runs.jsonl'
STORE_NAME = 'files'
WORKSPACE_NAME = 'unpack'

SNAPSHOT_HOST = urllib.parse.urlparse(snapshot.SNAPSHOT_BASE).netloc

DEFAULT_BUDGET_HOURS = 12.0
# The project's own default rate is the fastest this is allowed to go, and ten
# seconds apart the slowest: past that a short worklist would sit out the rest
# of the budget for no benefit to anyone.
MIN_REQUEST_INTERVAL_SECONDS = 1.0
MAX_REQUEST_INTERVAL_SECONDS = 10.0

# What one upload costs in requests: its file index, then the ``.dsc`` and the
# packaging tarball the index names. The upstream tarball is not counted per
# upload because one is shared by every upload built from it.
REQUESTS_PER_UPLOAD = 3

DEFAULT_MAX_BYTES_TOTAL = 2 * 1024 * 1024 * 1024

# Failures worth retrying. A fetch that returned nothing: the client reports a
# 404, a 429, a 503 and a timeout identically, so recording one as terminal
# would bake a throttle into the results. A local failure: a full disk says
# nothing about the pair.
TRANSIENT_ERROR_PREFIXES = ('fetch-failed', 'local-failed')

DELTA_STATE = 'delta'
ORIG_CHANGED_STATE = 'orig-changed'
ERROR_STATE = 'error'
NO_PAIRS_STATE = 'no-pairs'


class StoreLimitExceeded(Exception):
    """The next file would take the store past what the run was allowed to fetch."""


@dataclass
class CrawlStats:
    """What one invocation did, as the run record and the summary report it."""

    packages: int = 0
    uploads: int = 0
    pairs: int = 0
    pairs_skipped: int = 0
    deltas: int = 0
    orig_changed: int = 0
    errors: int = 0
    no_pairs: int = 0
    interval_seconds: float = 0.0
    bytes_fetched: int = 0
    trees_left: int = 0
    refused: str | None = None


def request_interval(upload_count: int, *, budget_seconds: float) -> float:
    """Seconds between snapshot requests, so that the crawl spends ``budget_seconds``.

    The requests still to come are known once the uploads are: an index per
    upload and the two files that index names, the upstream tarball excepted
    because uploads share it. The quotient is bounded at both ends, and for a
    worklist of a few uploads it is the upper bound that binds -- the crawl
    finishes early rather than stretching three requests across the budget.
    """
    planned = max(upload_count, 0) * REQUESTS_PER_UPLOAD
    if planned <= 0:
        return MIN_REQUEST_INTERVAL_SECONDS
    interval = budget_seconds / planned
    return min(max(interval, MIN_REQUEST_INTERVAL_SECONDS), MAX_REQUEST_INTERVAL_SECONDS)


def planned_requests(upload_count: int) -> int:
    """How many requests the download pass will make for ``upload_count`` uploads."""
    return max(upload_count, 0) * REQUESTS_PER_UPLOAD


def read_worklist(path: str) -> tuple[list[str], str]:
    """``(packages, corpus_build_date)`` from a blob-shape census report.

    Both populations are opaque, so both are read, and the result is sorted and
    deduplicated: the crawl's order should not depend on which list a package
    was found in. A report missing either population or the build date is
    refused rather than crawled from, because a worklist that is quietly half
    the archive is worse than no worklist.
    """
    with open(path, 'r', encoding='utf-8') as handle:
        report = json.load(handle)
    if not isinstance(report, dict):
        raise ValueError('%s: not a census report' % path)

    packages: list[str] = []
    for key in ('single_blob', 'contains_blob'):
        names = report.get(key)
        if not isinstance(names, list) or not all(isinstance(name, str) and _is_safe_name(name) for name in names):
            raise ValueError('%s: %s is not a list of package names' % (path, key))
        packages.extend(names)

    build_date = report.get('corpus_build_date')
    if not isinstance(build_date, str):
        raise ValueError('%s: no corpus_build_date' % path)
    return sorted(set(packages)), build_date


def is_transient(error: str | None) -> bool:
    """Whether a recorded row's error should be retried rather than believed."""
    return any((error or '').startswith(prefix) for prefix in TRANSIENT_ERROR_PREFIXES)


def read_done(results_path: str) -> set[tuple[str, str | None, str | None]]:
    """The pairs terminally recorded in ``increments.jsonl``.

    The file is append-only, so the last row for a pair wins: one that failed a
    fetch and succeeded on a later run counts as done. A final line that is not
    whole JSON is a crash during an append, and is ignored -- the pair it was
    about is simply not recorded yet, and will be done again.
    """
    last: dict[tuple[str, str | None, str | None], dict] = {}
    if not os.path.exists(results_path):
        return set()
    with open(results_path, 'r', encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get('source_package'), str):
                continue
            last[(row['source_package'], row.get('from_version'), row.get('to_version'))] = row
    return {key for key, row in last.items() if not is_transient(row.get('error'))}


def _row(package: str, from_version: str | None, to_version: str | None, state: str, **fields) -> dict:
    """One results row, with every key present whatever the outcome was."""
    row = {
        'source_package': package, 'from_version': from_version, 'to_version': to_version,
        'state': state, 'added': None, 'removed': None, 'changed': None, 'binary_files': None,
        'from_origs': None, 'to_origs': None, 'error': None}
    row.update(fields)
    return row


def _error_row(package: str, from_version: str | None, to_version: str | None, error: str) -> dict:
    return _row(package, from_version, to_version, ERROR_STATE, error=error)


def _delta_row(package: str, from_version: str, to_version: str, delta: reconstruct.TreeDelta) -> dict:
    return _row(package, from_version, to_version, DELTA_STATE, added=delta.added, removed=delta.removed,
                changed=delta.changed, binary_files=delta.binary_files)


def _orig_changed_row(package: str, from_version: str, to_version: str,
                      from_origs: tuple[tuple[str, str], ...], to_origs: tuple[tuple[str, str], ...]) -> dict:
    """A pair built from different upstream tarballs, carrying both and no count."""
    return _row(package, from_version, to_version, ORIG_CHANGED_STATE,
                from_origs=[list(entry) for entry in from_origs], to_origs=[list(entry) for entry in to_origs])


class _Results:
    """The append-only results file."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.written = 0

    def append(self, row: dict) -> None:
        with open(self.path, 'a', encoding='utf-8') as handle:
            handle.write(json.dumps(row, sort_keys=True) + '\n')
        self.written += 1


def _is_safe_name(value: str) -> bool:
    """Whether an archive-supplied name can be used as one path component."""
    return bool(value) and value not in ('.', '..') and value == os.path.basename(value) and '/' not in value


class _Store:
    """The fetched files, kept under the hash the archive publishes them by.

    Snapshot's content never changes, so a file whose bytes hash to the
    recorded value is the file for ever: an interrupted crawl re-reads the store
    and fetches nothing it already has. Each upload also needs its components in
    one directory for ``dpkg-source``, so the stored copy is linked into the
    upload's own directory under the name that upload's ``.dsc`` gives it --
    which is how both uploads of a pair come to share one copy of an upstream
    tarball.
    """

    def __init__(self, work_dir: str, *, max_bytes_total: int, max_file_bytes: int) -> None:
        self._dir = os.path.join(work_dir, STORE_NAME)
        self._max_bytes_total = max_bytes_total
        self._max_file_bytes = max_file_bytes
        self.bytes_fetched = 0

    def fetch(self, source, package: str, version: str, upload_file,
              declared: Container[str] = ()) -> str | SnapshotFailure:
        """Put one upload file in place, returning its path beside the upload's others.

        ``declared`` holds the file names the upload's ``.dsc`` lists. A file
        none of whose names is among them, as the ``.dsc`` itself is not, is
        placed under the archive's first name for it.
        """
        name = next((candidate for candidate in upload_file.names if candidate in declared), upload_file.name)
        if not _is_safe_name(package) or not _is_safe_name(name) or not _is_safe_name(version):
            return SnapshotFailure('file', name, 'unusable file name for %s' % version)

        canonical = os.path.join(self._dir, package, 'by-hash', upload_file.sha1[:2], upload_file.sha1)
        if not os.path.exists(canonical):
            if self.bytes_fetched + upload_file.size > self._max_bytes_total:
                raise StoreLimitExceeded(
                    '%s (%d bytes) would take the store past the %d byte limit; %d bytes fetched so far' % (
                        upload_file.name, upload_file.size, self._max_bytes_total, self.bytes_fetched))
            outcome = source.fetch_file(upload_file, canonical, max_bytes=self._max_file_bytes)
            if isinstance(outcome, SnapshotFailure):
                return outcome
            self.bytes_fetched += upload_file.size
        return self._place(canonical, os.path.join(self._dir, package, version, name))

    def _place(self, canonical: str, path: str) -> str:
        """Link the stored file into the upload's own directory.

        An existing path is kept only when it is the same file as the stored
        copy. A half-written one left by an interrupted fallback copy would
        otherwise be handed to ``dpkg-source`` as though it had been fetched,
        and the copy is staged under another name so it can never be seen
        half-written in the first place.
        """
        if os.path.exists(path):
            try:
                if os.path.samefile(canonical, path):
                    return path
            except OSError:
                pass
            os.unlink(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.link(canonical, path)
        except OSError:
            partial = path + '.partial'
            shutil.copyfile(canonical, partial)
            os.replace(partial, path)
        return path


def _default_delta(from_dsc: str, to_dsc: str, *, workspace: str, max_unpack_bytes: int):
    return reconstruct.upload_delta(from_dsc, to_dsc, workspace=workspace, max_unpack_bytes=max_unpack_bytes)


def _pair(package: str, from_version: str, to_version: str, *, source, store: _Store, indexes: dict,
          delta: Callable, workspace: str, max_unpack_bytes: int) -> dict:
    """The row for what ``to_version`` changed against the upload before it.

    The two ``.dsc`` files come first and are enough to answer the pair when the
    upstream tarball moved: that pair is not comparable, and saying so costs
    neither tarball a download. Only once the tarballs are known to be shared
    are the rest of both uploads' files fetched.
    """
    dscs: dict[str, str] = {}
    for version in (from_version, to_version):
        if version not in indexes:
            indexes[version] = source.upload_files(package, version)
        index = indexes[version]
        if isinstance(index, SnapshotFailure):
            return _error_row(package, from_version, to_version, 'fetch-failed: %s' % index)
        if index.dsc is None:
            return _error_row(package, from_version, to_version, 'no-dsc: %s %s lists no .dsc' % (package, version))
        if index.total_bytes > max_unpack_bytes:
            return _error_row(package, from_version, to_version,
                              'refused: %s %s declares %d bytes to download, past the %d byte ceiling'
                              % (package, version, index.total_bytes, max_unpack_bytes))
        # A file past what one response may carry can never be fetched, so the
        # upload is refused here rather than left to fail as a download that a
        # restart would try again for ever.
        oversized = next((entry for entry in index.files if entry.size > MAX_RESPONSE_BYTES), None)
        if oversized is not None:
            return _error_row(package, from_version, to_version,
                              'refused: %s %s declares %s at %d bytes, past the %d bytes one response may carry'
                              % (package, version, oversized.name, oversized.size, MAX_RESPONSE_BYTES))
        outcome = store.fetch(source, package, version, index.dsc)
        if isinstance(outcome, SnapshotFailure):
            return _error_row(package, from_version, to_version, 'fetch-failed: %s' % outcome)
        dscs[version] = outcome

    comparison = reconstruct.compare_origs(dscs[from_version], dscs[to_version])
    if isinstance(comparison, reconstruct.ReconstructionFailure):
        return _error_row(package, from_version, to_version, 'reconstruct-failed: %s' % comparison)
    if isinstance(comparison, reconstruct.OrigChanged):
        return _orig_changed_row(package, from_version, to_version,
                                 comparison.from_origs, comparison.to_origs)

    for version in (from_version, to_version):
        declared = snapshot.read_dsc_checksums(dscs[version]) or {}
        for upload_file in indexes[version].files:
            if upload_file.is_dsc:
                continue
            outcome = store.fetch(source, package, version, upload_file, declared)
            if isinstance(outcome, SnapshotFailure):
                return _error_row(package, from_version, to_version, 'fetch-failed: %s' % outcome)

    measured = delta(dscs[from_version], dscs[to_version], workspace=workspace, max_unpack_bytes=max_unpack_bytes)
    if isinstance(measured, reconstruct.ReconstructionFailure):
        return _error_row(package, from_version, to_version, 'reconstruct-failed: %s' % measured)
    if isinstance(measured, reconstruct.OrigChanged):
        return _orig_changed_row(package, from_version, to_version, measured.from_origs, measured.to_origs)
    return _delta_row(package, from_version, to_version, measured)


def _enumerate(packages: list[str], source, results: _Results, done: set,
               progress: Progress | None) -> tuple[dict[str, list[str]], int, int]:
    """``({package: versions oldest first}, no_pairs, failures)`` for the worklist.

    A package the archive would not list is recorded as a row like any other
    failure, and one it holds fewer than two source uploads of has no pair to
    measure and is recorded as that. Neither row is appended a second time on a
    resume, and a failed listing is retried because its error is transient.
    """
    plan: dict[str, list[str]] = {}
    no_pairs = failures = 0
    for package in packages:
        versions = source.versions(package)
        if isinstance(versions, SnapshotFailure):
            failures += 1
            if (package, None, None) not in done:
                results.append(_error_row(package, None, None, 'fetch-failed: %s' % versions))
        else:
            ordered = snapshot.ordered_versions(versions)
            if len(ordered) < 2:
                no_pairs += 1
                if (package, None, None) not in done:
                    results.append(_row(package, None, None, NO_PAIRS_STATE))
            else:
                plan[package] = ordered
        if progress is not None:
            progress.step(package)
    if progress is not None:
        progress.finish()
    return plan, no_pairs, failures


def crawl(packages: list[str], work_dir: str, *, make_source: Callable[[float], object],
          budget_seconds: float = DEFAULT_BUDGET_HOURS * 3600,
          max_bytes_total: int = DEFAULT_MAX_BYTES_TOTAL,
          max_unpack_bytes: int = reconstruct.MAX_UNPACK_BYTES,
          delta: Callable = _default_delta, quiet: bool = False,
          report: Callable[[str], None] = print) -> CrawlStats:
    """Crawl ``packages`` into ``work_dir``, resuming whatever is already recorded.

    ``make_source`` is given a request interval and returns the source to read
    the archive through, which is called twice: the enumeration runs at the
    project's default rate, and the downloads at the interval the enumeration's
    own result implies. ``delta`` is the measurement boundary, so a test needs
    neither the archive nor an unpacker.
    """
    os.makedirs(work_dir, exist_ok=True)
    results = _Results(os.path.join(work_dir, RESULTS_NAME))
    done = read_done(results.path)
    stats = CrawlStats()

    plan, stats.no_pairs, stats.errors = _enumerate(
        packages, make_source(MIN_REQUEST_INTERVAL_SECONDS), results, done,
        Progress(len(packages), enabled=not quiet))
    stats.packages = len(plan)
    stats.uploads = sum(len(versions) for versions in plan.values())

    pairs = [(package, from_version, to_version) for package, versions in sorted(plan.items())
             for from_version, to_version in zip(versions, versions[1:])]
    pending = [pair for pair in pairs if pair not in done]
    stats.pairs = len(pairs)
    stats.pairs_skipped = len(pairs) - len(pending)
    stats.interval_seconds = request_interval(stats.uploads, budget_seconds=budget_seconds)

    report('packages with uploads: %d' % stats.packages)
    report('uploads: %d' % stats.uploads)
    report('pairs: %d (%d already recorded, %d to do)' % (stats.pairs, stats.pairs_skipped, len(pending)))
    report('request interval: %.2f s, spending %.1f h over %d planned requests' % (
        stats.interval_seconds, budget_seconds / 3600.0, planned_requests(stats.uploads)))

    source = make_source(stats.interval_seconds)
    # No single file may be larger than one response may carry, whatever the
    # unpack limit allows the upload as a whole.
    store = _Store(work_dir, max_bytes_total=max_bytes_total,
                   max_file_bytes=min(max_unpack_bytes, MAX_RESPONSE_BYTES))
    workspace = os.path.join(work_dir, WORKSPACE_NAME)
    os.makedirs(workspace, exist_ok=True)
    progress = Progress(len(pending), enabled=not quiet)
    counters = {DELTA_STATE: 'deltas', ORIG_CHANGED_STATE: 'orig_changed', ERROR_STATE: 'errors'}
    indexes: dict[str, dict] = {}

    try:
        for package, from_version, to_version in pending:
            try:
                row = _pair(package, from_version, to_version, source=source, store=store,
                            indexes=indexes.setdefault(package, {}), delta=delta, workspace=workspace,
                            max_unpack_bytes=max_unpack_bytes)
            except FileNotFoundError as error:
                # A missing dpkg-source or diff is this host lacking a tool, not this upload
                # being unreadable; recording it per pair would fetch every upload and then
                # call all of them unavailable. subprocess names the program it could not
                # run, which is what separates that from a file of this upload's going
                # missing underneath us.
                if error.filename in (reconstruct.DPKG_SOURCE, reconstruct.DIFF):
                    raise
                row = _error_row(package, from_version, to_version, 'local-failed: %s' % error)
            except OSError as error:
                row = _error_row(package, from_version, to_version, 'local-failed: %s' % error)
            results.append(row)
            counter = counters[row['state']]
            setattr(stats, counter, getattr(stats, counter) + 1)
            progress.step('%s %s..%s' % (package, from_version, to_version))
    except StoreLimitExceeded as limit:
        stats.refused = str(limit)
    progress.finish()

    # An unpacked tree that resists deletion is left where it is rather than
    # raised, so the only way it becomes visible is by counting what is still
    # in the workspace once the run is over. These share a disk with the store.
    try:
        stats.trees_left = len(os.listdir(workspace))
    except OSError:
        stats.trees_left = 0

    stats.bytes_fetched = store.bytes_fetched
    return stats


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def record_run(work_dir: str, row: dict) -> None:
    """Append one row describing this invocation to ``runs.jsonl``."""
    with open(os.path.join(work_dir, RUNS_NAME), 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(row, sort_keys=True) + '\n')


def print_summary(stats: CrawlStats) -> None:
    """A counts-only human summary of a run to stdout."""
    print('packages crawled: %d over %d uploads' % (stats.packages, stats.uploads))
    print('  pairs:        %d (%d already recorded)' % (stats.pairs, stats.pairs_skipped))
    print('  measured:     %d' % stats.deltas)
    print('  orig changed: %d' % stats.orig_changed)
    print('  errors:       %d' % stats.errors)
    print('  no pairs:     %d' % stats.no_pairs)
    print('bytes fetched: %d' % stats.bytes_fetched)
    if stats.trees_left:
        print('unpacked trees left behind: %d (in the work directory, under unpack/)'
              % stats.trees_left)


def _inside_repository(path: str) -> bool:
    return os.path.commonpath([os.path.abspath(path), REPO_ROOT]) == REPO_ROOT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--work-dir', required=True,
                        help='directory for the file store and the results, outside the checkout')
    parser.add_argument('--worklist', default=DEFAULT_WORKLIST,
                        help='blob-shape census report naming the opaque packages (default: the committed one)')
    parser.add_argument('--budget-hours', type=float, default=DEFAULT_BUDGET_HOURS,
                        help='hours to spread the requests over (default: %(default)s)')
    parser.add_argument('--limit', type=int, default=None,
                        help='crawl only the first N packages in name order (smoke runs)')
    parser.add_argument('--max-bytes-total', type=int, default=DEFAULT_MAX_BYTES_TOTAL,
                        help='refuse to fetch past this many bytes in one run (default: %(default)s)')
    parser.add_argument('--max-extract-bytes', type=int, default=reconstruct.MAX_UNPACK_BYTES,
                        help='refuse an upload declaring more than this much content (default: %(default)s)')
    parser.add_argument('--cache-dir', default=None, help='cache directory for the index requests')
    parser.add_argument('--quiet', action='store_true', help='suppress progress output')
    args = parser.parse_args(argv)

    for name, value in (('--budget-hours', args.budget_hours), ('--limit', args.limit),
                        ('--max-bytes-total', args.max_bytes_total),
                        ('--max-extract-bytes', args.max_extract_bytes)):
        if value is not None and value <= 0:
            print('error: %s must be greater than zero' % name, file=sys.stderr)
            return 2

    for tool, debian_package in ((reconstruct.DPKG_SOURCE, 'dpkg-dev'), (reconstruct.DIFF, 'diffutils')):
        if shutil.which(tool) is None:
            print('error: %s is not on PATH; install %s first. Without it every upload would be '
                  'fetched and then fail to unpack, spending the archive\'s bandwidth for nothing.'
                  % (tool, debian_package), file=sys.stderr)
            return 2

    work_dir = os.path.abspath(args.work_dir)
    if _inside_repository(work_dir):
        print('error: the work directory holds gigabytes of fetched archive and must be outside the '
              'checkout; %s is inside %s' % (work_dir, REPO_ROOT), file=sys.stderr)
        return 2

    try:
        packages, corpus_build_date = read_worklist(args.worklist)
    except (OSError, ValueError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    if args.limit is not None:
        packages = packages[:args.limit]

    cache = Cache(Path(args.cache_dir) if args.cache_dir else default_cache_dir())

    def make_source(interval: float) -> SnapshotSource:
        return SnapshotSource(HttpClient(cache, host_intervals={SNAPSHOT_HOST: interval}))

    started_at = _now()
    try:
        stats = crawl(packages, work_dir, make_source=make_source, budget_seconds=args.budget_hours * 3600,
                      max_bytes_total=args.max_bytes_total, max_unpack_bytes=args.max_extract_bytes,
                      quiet=args.quiet)
    except OSError as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 1

    record_run(work_dir, {
        'started_at': started_at, 'finished_at': _now(), 'worklist': os.path.abspath(args.worklist),
        'corpus_build_date': corpus_build_date, 'worklist_packages': len(packages), 'limit': args.limit,
        'budget_hours': args.budget_hours, 'interval_seconds': stats.interval_seconds,
        'packages': stats.packages, 'uploads': stats.uploads, 'pairs': stats.pairs,
        'pairs_skipped': stats.pairs_skipped, 'deltas': stats.deltas, 'orig_changed': stats.orig_changed,
        'errors': stats.errors, 'no_pairs': stats.no_pairs, 'bytes_fetched': stats.bytes_fetched,
        'refused': stats.refused})
    print_summary(stats)

    if stats.refused is not None:
        print('error: %s' % stats.refused, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
