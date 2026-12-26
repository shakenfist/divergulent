#!/usr/bin/env python3
"""Draw a stratified, seeded sample of patch fingerprints to hand-label.

The population is every fingerprint in ``<corpus_dir>/fingerprints.sqlite``. It is stratified by
reviewability band (``normal``, ``large``, ``oversized``) crossed with external provenance
(``cve-confirmed``, ``bug-confirmed``, ``claim-unconfirmed`` or ``none``), both read from the live
rows of ``<corpus_dir>/ledger.sqlite``. The output records each stratum's population, draw and
inclusion probability, so rates measured on the sample can be re-weighted to the population.

The security-risk gate's own levels are deliberately neither read nor used to order anything: the
sample exists to check that gate, so the gate must not choose its members.

Every database is opened read-only; the only write is ``--output``. There is no network access.

Run from the repository root with ``PYTHONPATH=.``.

Usage:

    PYTHONPATH=. python3 tools/risk-framing/sample.py <corpus_dir> --output sample.json \\
        --per-stratum 5 [--target '*/cve-confirmed=40'] [--seed N]

``--per-stratum`` is the number drawn from each stratum; a stratum smaller than that is drawn
whole. ``--target BAND/PROVENANCE=N`` overrides it for the matching strata (``*`` matches any
band or any provenance) and may be repeated, the last match winning.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime
import json
import os
import pathlib
import random
import sqlite3
import sys

from divergulent.classify import cross_reference
from divergulent.classify import reviewability

DEFAULT_SEED = 20261226

_NO_PROVENANCE = 'none'
_PROVENANCES = (
    cross_reference.DETAIL_CVE_CONFIRMED,
    cross_reference.DETAIL_BUG_CONFIRMED,
    cross_reference.DETAIL_CLAIM_UNCONFIRMED,
    _NO_PROVENANCE,
)
_STRATA = tuple((band, provenance) for band in reviewability.REVIEWABILITY_LEVELS for provenance in _PROVENANCES)

_DATABASES = ('fingerprints.sqlite', 'ledger.sqlite', 'security_tracker.sqlite', 'bts.sqlite')


def _connect_read_only(path: str) -> contextlib.AbstractContextManager[sqlite3.Connection]:
    """A closing, read-only connection to ``path``.

    ``immutable`` is left off on purpose: the ledger may have a live writer, and ``immutable``
    would make SQLite skip the locking which keeps these reads coherent.
    """
    uri = pathlib.Path(path).resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return contextlib.closing(conn)


def read_population(path: str) -> tuple[dict[str, str], dict[str, str]]:
    """``({fingerprint: representative raw sha256}, meta)`` from the fingerprint index.

    The representative is the first row in row order, the same body the classification passes
    read for a fingerprint, so a label is made against what was classified.
    """
    representatives: dict[str, str] = {}
    with _connect_read_only(path) as conn:
        for row in conn.execute('SELECT fingerprint, raw_sha256 FROM patch ORDER BY rowid'):
            representatives.setdefault(row['fingerprint'], row['raw_sha256'])
        meta = {row['key']: row['value'] for row in conn.execute('SELECT key, value FROM meta')}
    return representatives, meta


def read_ledger(path: str) -> tuple[dict[str, str], dict[str, str], dict]:
    """``(bands, provenance, pin)`` from one consistent view of the ledger.

    One deferred read transaction gives all three reads a single consistent snapshot of the live
    rows, so the recorded counts describe the rows the strata came from. Nothing slow belongs
    inside it: the corpus ledger is in rollback-journal mode, where this read blocks the gate's
    writer for as long as the transaction is open.
    """
    with _connect_read_only(path) as conn:
        conn.execute('BEGIN')
        counts = {row['kind']: row['n'] for row in conn.execute(
            'SELECT kind, COUNT(*) AS n FROM observation WHERE superseded_at IS NULL GROUP BY kind')}
        mtime = os.path.getmtime(path)
        provenance = {row['fingerprint']: row['detail'] for row in conn.execute(
            'SELECT fingerprint, detail FROM observation '
            'WHERE superseded_at IS NULL AND kind = ? AND observed_by = ? ORDER BY id',
            (cross_reference.PROVENANCE_KIND, cross_reference.PROVENANCE_OBSERVED_BY))}
        bands = reviewability.reviewability_by_fingerprint(conn)
        conn.rollback()

    unknown = sorted(set(provenance.values()) - set(_PROVENANCES))
    if unknown:
        raise ValueError('%s: unknown provenance detail(s): %s' % (path, ', '.join(unknown)))
    pin = {
        'ledger_mtime': datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc).isoformat(),
        'live_observation_counts': counts,
    }
    return bands, provenance, pin


def read_snapshot_date(path: str, table: str) -> str:
    """The ``snapshot_date`` an external index records about itself."""
    with _connect_read_only(path) as conn:
        row = conn.execute('SELECT value FROM %s WHERE key = ?' % table, ('snapshot_date',)).fetchone()
    if row is None:
        raise ValueError('%s: no snapshot_date in %s' % (path, table))
    return row['value']


def parse_target(text: str) -> tuple[str, str, int]:
    """Parse a ``BAND/PROVENANCE=N`` override."""
    stratum, separator, count = text.rpartition('=')
    band, slash, provenance = stratum.partition('/')
    if (not separator or not slash
            or band not in reviewability.REVIEWABILITY_LEVELS + ('*',)
            or provenance not in _PROVENANCES + ('*',)
            or not count.isdecimal()):
        raise argparse.ArgumentTypeError(
            '%r is not BAND/PROVENANCE=N (bands: %s; provenance: %s; or *)'
            % (text, ', '.join(reviewability.REVIEWABILITY_LEVELS), ', '.join(_PROVENANCES)))
    return band, provenance, int(count)


def target_for(band: str, provenance: str, per_stratum: int, overrides: list[tuple[str, str, int]]) -> int:
    """The requested draw for one stratum: the last matching override, else ``per_stratum``."""
    target = per_stratum
    for want_band, want_provenance, count in overrides:
        if want_band in (band, '*') and want_provenance in (provenance, '*'):
            target = count
    return target


def draw(representatives: dict[str, str], bands: dict[str, str], provenance: dict[str, str],
         per_stratum: int, overrides: list[tuple[str, str, int]], seed: int) -> tuple[list[dict], list[dict]]:
    """``(strata, members)``: every stratum's arithmetic, and the drawn fingerprints.

    A fingerprint with no live band is ``normal``. Each stratum is shuffled under its own seed
    and truncated, so changing one stratum's target leaves the others alone, and a larger draw
    from the same databases contains every member of a smaller one.
    """
    pools: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for fingerprint in sorted(representatives):
        key = (bands.get(fingerprint, 'normal'), provenance.get(fingerprint, _NO_PROVENANCE))
        pools[key].append(fingerprint)

    strata = []
    members = []
    for band, source in _STRATA:
        pool = pools[(band, source)]
        target = target_for(band, source, per_stratum, overrides)
        if target < 0:
            raise ValueError('negative target for %s/%s: %d' % (band, source, target))
        rng = random.Random('%d/%s/%s' % (seed, band, source))
        picked = rng.sample(pool, len(pool))[:target]
        probability = len(picked) / len(pool) if pool else None
        strata.append({
            'band': band,
            'provenance': source,
            'population': len(pool),
            'target': target,
            'drawn': len(picked),
            'inclusion_probability': probability,
        })
        members.extend({
            'fingerprint': fingerprint,
            'representative_sha256': representatives[fingerprint],
            'band': band,
            'provenance': source,
            'inclusion_probability': probability,
        } for fingerprint in picked)

    # Fingerprint order, so that position in the file says nothing about a member's stratum.
    members.sort(key=lambda member: member['fingerprint'])
    return strata, members


def build_frame(corpus_dir: str, per_stratum: int, overrides: list[tuple[str, str, int]] | None = None,
                seed: int = DEFAULT_SEED) -> dict:
    """Sample ``corpus_dir`` and return the frame as a plain dict."""
    overrides = overrides or []
    fingerprint_path, ledger_path, tracker_path, bts_path = (os.path.join(corpus_dir, name) for name in _DATABASES)
    representatives, index_meta = read_population(fingerprint_path)
    bands, provenance, ledger_pin = read_ledger(ledger_path)
    strata, members = draw(representatives, bands, provenance, per_stratum, overrides, seed)

    pin = dict(ledger_pin)
    pin.update({
        'security_tracker_snapshot_date': read_snapshot_date(tracker_path, 'tracker_meta'),
        'bts_snapshot_date': read_snapshot_date(bts_path, 'bts_meta'),
        'fingerprint_index_meta': index_meta,
        'seed': seed,
        'python_version': '%d.%d' % sys.version_info[:2],
        'stratum_populations': {'%s/%s' % (s['band'], s['provenance']): s['population'] for s in strata},
    })
    return {
        'pin': pin,
        'allocation': {
            'per_stratum': per_stratum,
            'overrides': ['%s/%s=%d' % override for override in overrides],
        },
        'population': len(representatives),
        'sample_size': len(members),
        'strata': strata,
        'members': members,
    }


def print_summary(frame: dict) -> None:
    """A counts-only human summary of ``frame`` to stdout."""
    print('population %d fingerprints, sample %d' % (frame['population'], frame['sample_size']))
    print('  %-10s %-18s %10s %6s %s' % ('band', 'provenance', 'population', 'drawn', 'probability'))
    for stratum in frame['strata']:
        probability = stratum['inclusion_probability']
        print('  %-10s %-18s %10d %6d %s' % (
            stratum['band'], stratum['provenance'], stratum['population'], stratum['drawn'],
            '-' if probability is None else '%.6f' % probability))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('corpus_dir', help='corpus directory holding %s' % ', '.join(_DATABASES))
    parser.add_argument('--output', required=True, help='write the sampling frame as JSON to this path')
    parser.add_argument('--per-stratum', type=int, required=True,
                        help='number to draw from each stratum (at least 1)')
    parser.add_argument('--target', type=parse_target, action='append', default=[], metavar='BAND/PROVENANCE=N',
                        help="override --per-stratum for matching strata; '*' matches any; repeatable")
    parser.add_argument('--seed', type=int, default=DEFAULT_SEED, help='sampling seed (default: %(default)s)')
    args = parser.parse_args(argv)
    if args.per_stratum < 1:
        print('error: --per-stratum must be at least 1', file=sys.stderr)
        return 2

    for name in _DATABASES:
        path = os.path.join(args.corpus_dir, name)
        if not os.path.isfile(path):
            print('error: %s not found' % path, file=sys.stderr)
            return 2

    try:
        frame = build_frame(args.corpus_dir, args.per_stratum, args.target, seed=args.seed)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    if not frame['members']:
        print('error: the targets select no members; refusing to write an empty frame', file=sys.stderr)
        return 2
    print_summary(frame)

    temporary = '%s.partial' % args.output
    try:
        with open(temporary, 'w', encoding='utf-8') as handle:
            json.dump(frame, handle, sort_keys=True, indent=2)
            handle.write('\n')
        os.replace(temporary, args.output)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        print('error: %s' % exc, file=sys.stderr)
        return 2
    print('\nwrote the sampling frame to %s' % args.output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
