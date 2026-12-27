#!/usr/bin/env python3
"""Record what each upload changed upstream as an observation on its blob's fingerprint.

The crawl measured, for every consecutive pair of uploads of an opaque package,
how much upstream source the later one changed. This turns those measurements
into something a reviewer meets: for each pair that changed anything, an
``increment`` observation on the fingerprint of the to-side upload's blob,
carrying the counts in its detail and the diff as its evidence.

The trees are not kept anywhere, so each pair is rebuilt from the ``.dsc`` files
the crawl stored and the trees are deleted as soon as the pair is answered. That
keeps the store's size flat and means the text is always derivable from recorded
bytes rather than trusted from a cache.

A pair whose two uploads share a blob fingerprint is not recorded: the blob did
not change, so there is nothing to review that the fingerprint has not already
answered -- and an observation keyed on a fingerprint two uploads share would
not say which of them it described. Every other reason a pair is passed over is
counted under its own name, because a skip that reports as an empty answer is
indistinguishable from an upload that genuinely changed nothing.

Recording is idempotent. A second run over the same store appends nothing: a
pair whose observation is already live under this rule identity is skipped, and
one whose fingerprint already carries a *different* live increment under the
same identity is left alone and counted, never overwritten.

This is curation-side only. It writes to the ledger, which no client reads, and
it lives under ``tools/`` so it is not importable as part of the client package.

Usage:

    PYTHONPATH=. python3 tools/increments/record.py --data /path/to/data-root
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

from divergulent import reconstruct
from divergulent.classify import fingerprint as fingerprint_module
from divergulent.classify import increment as increment_mod
from divergulent.classify import ledger as ledger_mod
from divergulent.classify import workspace as workspace_mod
from divergulent.classify.measure import CANONICAL_DROP_CONTEXT, CANONICAL_STRIP_PATH, NORMALISATION_VERSION
from divergulent.progress import Progress


# The crawl's layout, under the curation data root: the work directory it was
# run in is the root's ``increments/``, holding the results beside the files.
INCREMENTS_DIR = 'increments'
RESULTS_NAME = 'increments.jsonl'
STORE_NAME = 'files'
WORKSPACE_NAME = 'record-unpack'

DELTA_STATE = 'delta'
ORIG_CHANGED_STATE = 'orig-changed'
ERROR_STATE = 'error'
NO_PAIRS_STATE = 'no-pairs'

# The series entry a source package's whole Debian delta is generated into.
BLOB_PREFIX = 'debian-changes'

# Why a pair carries no increment observation. Every one is reported separately:
# an operator reading "3,950 pairs, 1,100 recorded" needs to know whether the
# rest were answered or simply dropped, and the reasons do not aggregate.
SKIP_ORIG_CHANGED = 'orig-changed: the pair was built from different upstream tarballs'
SKIP_ERROR_ROW = 'error: the crawl could not measure the pair'
SKIP_NO_PAIRS = 'no-pairs: the package has fewer than two uploads'
SKIP_UNKNOWN_STATE = 'unknown-state: the row is in no state this tool knows'
SKIP_UNCHANGED = 'unchanged: the upload changed no line of upstream source'
SKIP_MISSING_UPLOAD = 'missing-upload: the stored .dsc is absent or not unique'
SKIP_UNPACK_FAILED = 'unpack-failed: dpkg-source would not rebuild the upload'
SKIP_NO_BLOB = 'no-blob: an upload carries no debian-changes patch to key on'
SKIP_SEVERAL_BLOBS = 'several-blobs: an upload carries more than one, so no single key'
SKIP_SAME_BLOB = 'same-blob: both uploads share a blob fingerprint, so no blob changed'
SKIP_EMPTY_INCREMENT = 'empty-increment: the rebuilt trees differ in no text'
SKIP_INCREMENT_FAILED = 'increment-failed: the trees could not be compared'
SKIP_ALREADY_RECORDED = 'already-recorded: this increment is already live in the ledger'
SKIP_RECORDED_DIFFERENTLY = ('recorded-differently: this pair is already live with another line ceiling, '
                             'counts or diff')
SKIP_CONFLICTING = "conflicting: the fingerprint already carries another pair's live increment"

SKIP_REASONS = (
    SKIP_ORIG_CHANGED, SKIP_ERROR_ROW, SKIP_NO_PAIRS, SKIP_UNKNOWN_STATE, SKIP_UNCHANGED,
    SKIP_MISSING_UPLOAD, SKIP_UNPACK_FAILED, SKIP_NO_BLOB, SKIP_SEVERAL_BLOBS, SKIP_SAME_BLOB,
    SKIP_EMPTY_INCREMENT, SKIP_INCREMENT_FAILED, SKIP_ALREADY_RECORDED, SKIP_RECORDED_DIFFERENTLY,
    SKIP_CONFLICTING)

# How many pairs a reason names in the summary. Enough to start looking, few
# enough that the summary stays a summary.
MAX_EXAMPLES = 3


@dataclass(frozen=True)
class Skipped:
    """A pair that gets no observation, under the reason it got none for."""

    reason: str


@dataclass(frozen=True)
class Pending:
    """One increment observation, ready to append."""

    fingerprint: str
    detail: str
    evidence: str


@dataclass
class RecordStats:
    """What one invocation did, as the summary reports it.

    ``pairs`` counts the store's keys, and ``recorded`` plus every count in
    ``skipped`` sums to it: a pair is answered or passed over for exactly one
    stated reason, never both and never neither.
    """

    pairs: int = 0
    recorded: int = 0
    skipped: dict[str, int] = field(default_factory=lambda: {reason: 0 for reason in SKIP_REASONS})
    examples: dict[str, list[str]] = field(default_factory=lambda: {reason: [] for reason in SKIP_REASONS})
    evidence_bytes: int = 0
    largest_evidence_bytes: int = 0
    largest_evidence_pair: str | None = None
    trees_left: int = 0

    @property
    def skipped_total(self) -> int:
        return sum(self.skipped.values())

    def skip(self, reason: str, label: str) -> None:
        self.skipped[reason] += 1
        if len(self.examples[reason]) < MAX_EXAMPLES:
            self.examples[reason].append(label)


def _label(row: dict) -> str:
    """How a pair is named in the summary: package and version names only."""
    return '%s %s..%s' % (row.get('source_package'), row.get('from_version'), row.get('to_version'))


def read_store(path: str) -> dict[tuple[str, str | None, str | None], dict]:
    """The crawl's answer per ``(package, from_version, to_version)``, last row winning.

    The results file is append-only and a retried pair is appended again, so the
    last row for a key is the answer and every earlier one is a superseded
    attempt. A line that is not whole JSON is a crash during an append and is
    ignored, exactly as the crawl's own resume ignores it.
    """
    last: dict[tuple[str, str | None, str | None], dict] = {}
    with open(path, 'r', encoding='utf-8') as handle:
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
    return last


def _is_safe_name(value) -> bool:
    """Whether a store-supplied name can be used as one path component."""
    return (isinstance(value, str) and bool(value) and value not in ('.', '..')
            and value == os.path.basename(value) and '/' not in value)


def dsc_path(files_dir: str, package: str, version: str) -> str | None:
    """The stored ``.dsc`` of one upload, or ``None`` if there is not exactly one.

    The store's names come from the archive, so they are checked to be single
    path components before being joined: this walks a directory of downloaded
    content and must not be steerable out of it by a name in a results row.
    """
    if not _is_safe_name(package) or not _is_safe_name(version):
        return None
    directory = os.path.join(files_dir, package, version)
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return None
    found = [os.path.join(directory, name) for name in names
             if name.endswith('.dsc') and os.path.isfile(os.path.join(directory, name))]
    return found[0] if len(found) == 1 else None


def blob_paths(tree: str) -> list[str]:
    """Every ``debian/patches/debian-changes*`` of an unpacked upload, sorted.

    Links are not followed: an archive may plant one, and reading through it
    would fingerprint a file from outside the tree as though it were the
    upload's own.
    """
    patches = os.path.join(tree, 'debian', 'patches')
    try:
        names = sorted(os.listdir(patches))
    except OSError:
        return []
    paths = []
    for name in names:
        if not name.startswith(BLOB_PREFIX):
            continue
        path = os.path.join(patches, name)
        if os.path.isfile(path) and not os.path.islink(path):
            paths.append(path)
    return paths


def blob_fingerprint(path: str) -> str:
    """The v1 fingerprint of one blob's body -- the digest the ledger keys on.

    The canonical variant and the normalisation version are the ones the corpus
    was measured under: a digest taken any other way would key the observation
    to a fingerprint no verdict was ever decided against. Undecodable bytes
    become replacement characters, as they do everywhere else a patch body is
    read, so the same bytes always produce the same digest.
    """
    with open(path, 'r', encoding='utf-8', errors='replace') as handle:
        body = handle.read()
    _version, digest = fingerprint_module.fingerprint(
        body, version=NORMALISATION_VERSION, strip_path=CANONICAL_STRIP_PATH,
        drop_context=CANONICAL_DROP_CONTEXT)
    return digest


def pair_increment(row: dict, *, files_dir: str, workspace: str, max_lines: int | None,
                   unpack: Callable = reconstruct.reconstruct,
                   increment: Callable = reconstruct.tree_increment) -> Pending | Skipped:
    """The observation one ``delta`` row earns, or the reason it earns none.

    Both uploads are rebuilt because both are needed: the to-side blob is the
    key, the from-side blob is what says the blob changed at all, and the two
    trees are what the increment is the difference between. They are removed
    before this returns, whatever it returns.
    """
    package = row['source_package']
    versions = (row['from_version'], row['to_version'])
    dscs = []
    for version in versions:
        path = dsc_path(files_dir, package, version)
        if path is None:
            return Skipped(SKIP_MISSING_UPLOAD)
        dscs.append(path)

    scratch = tempfile.mkdtemp(dir=workspace, prefix='divergulent-increment-')
    try:
        trees = []
        for index, dsc in enumerate(dscs):
            outcome = unpack(dsc, os.path.join(scratch, 'upload-%d' % index))
            if isinstance(outcome, reconstruct.ReconstructionFailure):
                return Skipped(SKIP_UNPACK_FAILED)
            trees.append(outcome)

        digests = []
        for tree in trees:
            blobs = blob_paths(tree)
            if not blobs:
                return Skipped(SKIP_NO_BLOB)
            if len(blobs) > 1:
                return Skipped(SKIP_SEVERAL_BLOBS)
            digests.append(blob_fingerprint(blobs[0]))
        if digests[0] == digests[1]:
            return Skipped(SKIP_SAME_BLOB)

        measured = increment(trees[0], trees[1], max_lines=max_lines)
        if isinstance(measured, reconstruct.ReconstructionFailure):
            return Skipped(SKIP_INCREMENT_FAILED)
        if not measured.text:
            return Skipped(SKIP_EMPTY_INCREMENT)

        detail = increment_mod.detail_for(
            source_package=package, from_version=versions[0], to_version=versions[1],
            added=row['added'], removed=row['removed'], binary_files=row['binary_files'] or 0,
            max_lines=max_lines, truncated=measured.truncated)
        return Pending(fingerprint=digests[1], detail=detail, evidence=measured.text)
    finally:
        reconstruct.remove_tree(scratch)


def _pair_of(detail: str) -> tuple[str | None, str | None, str | None]:
    """The ``(package, from_version, to_version)`` an increment's ``detail`` names."""
    fields = increment_mod.detail_fields(detail)
    return fields.get('source_package'), fields.get('from_version'), fields.get('to_version')


def _live_increment_pairs(conn, fingerprint: str) -> set[tuple[str | None, str | None, str | None]]:
    """The pairs whose increments are live on ``fingerprint`` under this rule identity.

    Keyed on exactly what an append would write under -- kind, ``observed_by``
    and rule version together -- so a row this finds is a row this tool would
    otherwise have added beside, and nothing it finds belongs to another rule.
    """
    return {_pair_of(obs['detail']) for obs in ledger_mod.observations_for(conn, fingerprint)
            if (obs['kind'] == increment_mod.INCREMENT_KIND
                and obs['observed_by'] == increment_mod.INCREMENT_OBSERVED_BY
                and obs['rule_version'] == increment_mod.INCREMENT_VERSION
                and obs['superseded_at'] is None)}


def _state_skip(row: dict) -> str | None:
    """The reason a row is passed over before anything is unpacked, if there is one."""
    state = row.get('state')
    if state == ORIG_CHANGED_STATE:
        return SKIP_ORIG_CHANGED
    if state == ERROR_STATE:
        return SKIP_ERROR_ROW
    if state == NO_PAIRS_STATE:
        return SKIP_NO_PAIRS
    if state != DELTA_STATE:
        return SKIP_UNKNOWN_STATE
    if not row.get('changed'):
        return SKIP_UNCHANGED
    return None


def record(store_path: str, ledger_path: str, *, now: str, workspace: str | None = None,
           max_lines: int | None = reconstruct.MAX_INCREMENT_LINES,
           limit: int | None = None, dry_run: bool = False, quiet: bool = False,
           unpack: Callable = reconstruct.reconstruct,
           increment: Callable = reconstruct.tree_increment) -> RecordStats:
    """Record every increment the store earns into the ledger at ``ledger_path``.

    ``unpack`` and ``increment`` are the rebuild boundary, so a test needs
    neither ``dpkg-source`` nor an archive. ``now`` is caller-supplied: this
    never reads a clock, which is what makes a run reproducible.

    Each observation is committed as it is appended. The run is hours long over
    a store of thousands of pairs, and an interruption should leave the work it
    did behind rather than discard it -- which costs nothing, because the next
    run recognises what is already live and skips it.
    """
    store = read_store(store_path)
    store_dir = os.path.dirname(os.path.abspath(store_path))
    files_dir = os.path.join(store_dir, STORE_NAME)
    workspace = workspace or os.path.join(store_dir, WORKSPACE_NAME)
    stats = RecordStats()

    keys = sorted(store)
    if limit is not None:
        keys = keys[:limit]
    stats.pairs = len(keys)

    # What a dry run would have appended, which the ledger cannot tell it: without
    # this it counts two pairs sharing a fingerprint as two rows, not one.
    unwritten: dict[str, tuple] = {}

    conn = ledger_mod.open_ledger(ledger_path)
    os.makedirs(workspace, exist_ok=True)
    progress = Progress(len(keys), enabled=not quiet)
    try:
        for key in keys:
            row = store[key]
            label = _label(row)
            reason = _state_skip(row)
            if reason is not None:
                stats.skip(reason, label)
                progress.step(label)
                continue

            outcome = pair_increment(row, files_dir=files_dir, workspace=workspace, max_lines=max_lines,
                                     unpack=unpack, increment=increment)
            if isinstance(outcome, Skipped):
                stats.skip(outcome.reason, label)
                progress.step(label)
                continue

            if ledger_mod.live_observation_exists(
                    conn, fingerprint=outcome.fingerprint,
                    observed_by=increment_mod.INCREMENT_OBSERVED_BY,
                    rule_version=increment_mod.INCREMENT_VERSION,
                    detail=outcome.detail, evidence=outcome.evidence):
                stats.skip(SKIP_ALREADY_RECORDED, label)
                progress.step(label)
                continue

            live = _live_increment_pairs(conn, outcome.fingerprint)
            if outcome.fingerprint in unwritten:
                live.add(unwritten[outcome.fingerprint])
            if _pair_of(outcome.detail) in live:
                stats.skip(SKIP_RECORDED_DIFFERENTLY, label)
            elif live:
                # Two uploads whose blobs normalise alike, in this package or
                # another: the fingerprint cannot say which increment is
                # whose, so the one already recorded stands and this one is
                # reported rather than piled on top of it.
                stats.skip(SKIP_CONFLICTING, label)
            else:
                if dry_run:
                    unwritten[outcome.fingerprint] = _pair_of(outcome.detail)
                else:
                    ledger_mod.append_observation(
                        conn, fingerprint=outcome.fingerprint, kind=increment_mod.INCREMENT_KIND,
                        detail=outcome.detail, evidence=outcome.evidence,
                        observed_by=increment_mod.INCREMENT_OBSERVED_BY,
                        rule_version=increment_mod.INCREMENT_VERSION, observed_at=now, commit=True)
                stats.recorded += 1
                size = len(outcome.evidence.encode('utf-8'))
                stats.evidence_bytes += size
                if size > stats.largest_evidence_bytes:
                    stats.largest_evidence_bytes = size
                    stats.largest_evidence_pair = label
            progress.step(label)
    finally:
        conn.close()
        progress.finish()

    # An unpacked tree that resisted deletion is left where it is rather than
    # raised, so the only way it becomes visible is by counting what is still in
    # the workspace once the run is over. These share a disk with the store.
    try:
        stats.trees_left = len(os.listdir(workspace))
    except OSError:
        stats.trees_left = 0
    return stats


def print_summary(stats: RecordStats, *, dry_run: bool = False, report: Callable[[str], None] = print) -> None:
    """A counts-only human summary: no path, no diff, no file content."""
    report('pairs in the store: %d' % stats.pairs)
    report('increments %s: %d' % ('that would be recorded' if dry_run else 'recorded', stats.recorded))
    report('pairs not recorded: %d' % stats.skipped_total)
    for reason in SKIP_REASONS:
        count = stats.skipped[reason]
        if not count:
            continue
        report('  %6d  %s' % (count, reason))
        report('          e.g. %s' % '; '.join(stats.examples[reason]))
    report('evidence bytes: %d over %d observations' % (stats.evidence_bytes, stats.recorded))
    if stats.largest_evidence_pair is not None:
        report('largest single evidence: %d bytes (%s)' % (
            stats.largest_evidence_bytes, stats.largest_evidence_pair))
    if stats.trees_left:
        report('unpacked trees left behind: %d (in the store directory, under %s/)' % (
            stats.trees_left, WORKSPACE_NAME))


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def _resolve(args) -> tuple[str, str]:
    """``(store path, ledger path)`` from the flags, filling either from the data root.

    Discovery is the one the curation commands already share, so a run with no
    paths at all binds to the same root they do or fails saying so, rather than
    guessing at a directory beside the checkout.
    """
    store, ledger = args.store, args.ledger
    if store is None or ledger is None:
        found = workspace_mod.find(args.data)
        store = store or os.path.join(str(found.root), INCREMENTS_DIR, RESULTS_NAME)
        ledger = ledger or str(found.ledger)
    return store, ledger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--data', default=None,
                        help='the curation data root (default: discovered as the curation commands do)')
    parser.add_argument('--store', default=None,
                        help='the crawl results file (default: <data-root>/%s/%s)' % (
                            INCREMENTS_DIR, RESULTS_NAME))
    parser.add_argument('--ledger', default=None,
                        help='the classification ledger to append to (default: <data-root>/corpus/ledger.sqlite)')
    parser.add_argument('--workspace', default=None,
                        help='where the trees are unpacked and deleted again (default: beside the store, '
                             'under %s/, which is sized for them)' % WORKSPACE_NAME)
    parser.add_argument('--max-lines', type=int, default=reconstruct.MAX_INCREMENT_LINES,
                        help='cut an increment diff past this many lines (default: %(default)s)')
    parser.add_argument('--limit', type=int, default=None,
                        help='consider only the first N pairs in key order (smoke runs)')
    parser.add_argument('--dry-run', action='store_true',
                        help='measure and report without appending anything to the ledger')
    parser.add_argument('--quiet', action='store_true', help='suppress progress output')
    args = parser.parse_args(argv)

    for name, value in (('--max-lines', args.max_lines), ('--limit', args.limit)):
        if value is not None and value <= 0:
            print('error: %s must be greater than zero' % name, file=sys.stderr)
            return 2

    for tool, debian_package in ((reconstruct.DPKG_SOURCE, 'dpkg-dev'), (reconstruct.DIFF, 'diffutils')):
        if shutil.which(tool) is None:
            print('error: %s is not on PATH; install %s first. Every upload would otherwise be '
                  'reported as one that could not be rebuilt.' % (tool, debian_package), file=sys.stderr)
            return 2

    try:
        store_path, ledger_path = _resolve(args)
    except workspace_mod.WorkspaceNotFound as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2

    try:
        stats = record(store_path, ledger_path, now=_now(), workspace=args.workspace,
                       max_lines=args.max_lines, limit=args.limit, dry_run=args.dry_run,
                       quiet=args.quiet)
    except (OSError, ledger_mod.LedgerError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 1

    print_summary(stats, dry_run=args.dry_run)
    if stats.recorded + stats.skipped_total != stats.pairs:
        print('error: %d pairs accounted for, %d read; a pair was counted twice or not at all'
              % (stats.recorded + stats.skipped_total, stats.pairs), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
