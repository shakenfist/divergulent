"""Tests for tools/risk-framing/sample.py -- the stratified patch fingerprint sampler.

All offline: a tiny fixture corpus (the fingerprint index, the ledger and the two external
indices) is built in a tempdir per test. ``sample.py`` is loaded via ``importlib`` (no
subprocess) since it lives under ``tools/``, not the importable ``divergulent`` package.
"""
import argparse
import contextlib
import datetime
import importlib.util
import io
import json
import os
import random
import sqlite3
import sys
import tempfile
from unittest import mock

import testtools

from divergulent.classify import cross_reference
from divergulent.classify import ledger
from divergulent.classify import reviewability
from divergulent.classify import risk

_SAMPLE_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'tools', 'risk-framing', 'sample.py')


def _load_sample():
    """Import ``sample.py`` fresh via ``importlib`` (it is not part of the package)."""
    spec = importlib.util.spec_from_file_location('risk_framing_sample', _SAMPLE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sample = _load_sample()

_WHEN = '2026-01-01T00:00:00+00:00'
_TRACKER_DATE = '2026-02-03'
_BTS_DATE = '2026-04-05'
_INDEX_META = {'normalisation_version': '7', 'built_by': 'fixture'}
_LEDGER_MTIME = 1700000000


def _fingerprints(prefix, count):
    return ['%s-%02d' % (prefix, index) for index in range(count)]


# Every group is bigger than the draw the tests make from it, so that which members are picked
# depends on the order of the pool and not only on its contents.
_PLAIN = _fingerprints('plain', 12)
_CVE = _fingerprints('cve', 8)
_BUG = _fingerprints('bug', 6)
_CLAIM = _fingerprints('claim', 5)
_LARGE = _fingerprints('large', 7)
_OVERSIZED = _fingerprints('oversized', 4)
_EVERY_FINGERPRINT = _PLAIN + _CVE + _BUG + _CLAIM + _LARGE + _OVERSIZED


def _observe(conn, fingerprint, kind, detail, observed_by, superseded=False):
    row_id = ledger.append_observation(
        conn, fingerprint=fingerprint, kind=kind, detail=detail, evidence=None,
        observed_by=observed_by, rule_version=1, observed_at=_WHEN)
    if superseded:
        conn.execute('UPDATE observation SET superseded_at = ? WHERE id = ?', (_WHEN, row_id))
        conn.commit()


def _observe_provenance(conn, fingerprint, detail, superseded=False):
    _observe(conn, fingerprint, cross_reference.PROVENANCE_KIND, detail,
             cross_reference.PROVENANCE_OBSERVED_BY, superseded)


def _observe_band(conn, fingerprint, level, superseded=False):
    _observe(conn, fingerprint, reviewability.REVIEWABILITY_KIND, level,
             reviewability.REVIEWABILITY_OBSERVED_BY, superseded)


def _write_meta(path, table, values):
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE %s (key TEXT PRIMARY KEY, value TEXT NOT NULL)' % table)
    conn.executemany('INSERT INTO %s (key, value) VALUES (?, ?)' % table, sorted(values.items()))
    conn.commit()
    conn.close()


class SampleTestCase(testtools.TestCase):

    def _build_corpus(self):
        """A corpus directory holding all four databases, with observations for every stratum."""
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        corpus_dir = tempdir.name

        index_path = os.path.join(corpus_dir, 'fingerprints.sqlite')
        _write_meta(index_path, 'meta', _INDEX_META)
        conn = sqlite3.connect(index_path)
        conn.execute('CREATE TABLE patch (source_package TEXT, version TEXT, patch_name TEXT, '
                     'raw_sha256 TEXT, normalisation_version INTEGER, fingerprint TEXT)')
        # Two rows per fingerprint, the later one sorting first, so only row order picks 'z-'.
        for prefix in ('z', 'a'):
            conn.executemany(
                'INSERT INTO patch VALUES (?, ?, ?, ?, ?, ?)',
                [('pkg', '1.0-1', 'fix.patch', '%s-%s' % (prefix, fingerprint), 7, fingerprint)
                 for fingerprint in _EVERY_FINGERPRINT])
        conn.commit()
        conn.close()

        conn = ledger.create_ledger(os.path.join(corpus_dir, 'ledger.sqlite'))
        for fingerprints, detail in ((_CVE, cross_reference.DETAIL_CVE_CONFIRMED),
                                     (_BUG, cross_reference.DETAIL_BUG_CONFIRMED),
                                     (_CLAIM, cross_reference.DETAIL_CLAIM_UNCONFIRMED)):
            for fingerprint in fingerprints:
                _observe_provenance(conn, fingerprint, detail)
        for fingerprints, level in ((_LARGE, 'large'), (_OVERSIZED, 'oversized')):
            for fingerprint in fingerprints:
                _observe_band(conn, fingerprint, level)
        conn.close()

        _write_meta(os.path.join(corpus_dir, 'security_tracker.sqlite'), 'tracker_meta',
                    {'snapshot_date': _TRACKER_DATE})
        _write_meta(os.path.join(corpus_dir, 'bts.sqlite'), 'bts_meta', {'snapshot_date': _BTS_DATE})
        return corpus_dir

    def _open_ledger(self, corpus_dir):
        conn = ledger.open_ledger(os.path.join(corpus_dir, 'ledger.sqlite'))
        self.addCleanup(conn.close)
        return conn

    def _strata(self, frame):
        return {(s['band'], s['provenance']): s for s in frame['strata']}

    def _placement(self, frame):
        return {m['fingerprint']: (m['band'], m['provenance']) for m in frame['members']}


class ReproducibilityTestCase(SampleTestCase):

    def test_same_seed_and_databases_give_the_same_sample(self):
        first = sample.build_frame(self._build_corpus(), 3, seed=11)
        # The sampler must not depend on whatever state the global generator is left in.
        random.seed(999)
        random.random()
        second = sample.build_frame(self._build_corpus(), 3, seed=11)

        self.assertEqual(first['members'], second['members'])
        self.assertEqual(first['strata'], second['strata'])

    def test_a_larger_draw_contains_every_member_of_a_smaller_one(self):
        corpus_dir = self._build_corpus()

        small = sample.build_frame(corpus_dir, 2, seed=11)
        large = sample.build_frame(corpus_dir, 5, seed=11)

        small_members = {m['fingerprint']: m['representative_sha256'] for m in small['members']}
        large_members = {m['fingerprint']: m['representative_sha256'] for m in large['members']}
        self.assertTrue(small_members)
        self.assertLess(len(small_members), len(large_members))
        self.assertEqual(small_members, {f: large_members[f] for f in small_members})

    def test_sampling_leaves_the_global_generator_alone(self):
        random.seed(5)
        expected = random.random()
        random.seed(5)

        sample.build_frame(self._build_corpus(), 3, seed=11)

        self.assertEqual(expected, random.random())

    def test_a_different_seed_gives_a_different_sample(self):
        corpus_dir = self._build_corpus()

        first = sample.build_frame(corpus_dir, 3, seed=11)
        second = sample.build_frame(corpus_dir, 3, seed=12)

        self.assertNotEqual(first['members'], second['members'])

    def test_the_representative_is_the_first_row_for_a_fingerprint(self):
        frame = sample.build_frame(self._build_corpus(), 100)

        self.assertEqual(
            {fingerprint: 'z-%s' % fingerprint for fingerprint in _EVERY_FINGERPRINT},
            {m['fingerprint']: m['representative_sha256'] for m in frame['members']})


class StratumTestCase(SampleTestCase):

    def test_inclusion_probability_is_drawn_over_population(self):
        frame = sample.build_frame(self._build_corpus(), 5)
        strata = self._strata(frame)

        populations = {key: s['population'] for key, s in strata.items() if s['population']}
        self.assertEqual({
            ('normal', 'none'): len(_PLAIN),
            ('normal', 'cve-confirmed'): len(_CVE),
            ('normal', 'bug-confirmed'): len(_BUG),
            ('normal', 'claim-unconfirmed'): len(_CLAIM),
            ('large', 'none'): len(_LARGE),
            ('oversized', 'none'): len(_OVERSIZED),
        }, populations)
        for key, stratum in strata.items():
            members = [m for m in frame['members'] if (m['band'], m['provenance']) == key]
            self.assertEqual(len(members), stratum['drawn'])
            self.assertEqual(min(5, stratum['population']), stratum['drawn'])
            if stratum['population']:
                expected = stratum['drawn'] / stratum['population']
                self.assertEqual(expected, stratum['inclusion_probability'])
                self.assertEqual({expected}, {m['inclusion_probability'] for m in members})

    def test_an_empty_stratum_has_no_inclusion_probability(self):
        frame = sample.build_frame(self._build_corpus(), 5)

        empty = self._strata(frame)[('large', 'cve-confirmed')]
        self.assertEqual(0, empty['population'])
        self.assertEqual(0, empty['drawn'])
        self.assertIsNone(empty['inclusion_probability'])

    def test_no_provenance_observation_is_none_not_claim_unconfirmed(self):
        placement = self._placement(sample.build_frame(self._build_corpus(), 100))

        self.assertEqual({'none'}, {placement[fp][1] for fp in _PLAIN})
        self.assertEqual({'claim-unconfirmed'}, {placement[fp][1] for fp in _CLAIM})

    def test_no_reviewability_observation_is_normal(self):
        placement = self._placement(sample.build_frame(self._build_corpus(), 100))

        self.assertEqual({'normal'}, {placement[fp][0] for fp in _PLAIN})

    def test_superseded_observations_are_not_live(self):
        corpus_dir = self._build_corpus()
        conn = self._open_ledger(corpus_dir)
        only_superseded, replaced = _PLAIN[0], _PLAIN[1]
        _observe_provenance(conn, only_superseded, cross_reference.DETAIL_CVE_CONFIRMED, superseded=True)
        _observe_band(conn, only_superseded, 'oversized', superseded=True)
        # The superseded rows are the newer ones, so a reader taking the last row would see them.
        _observe_provenance(conn, replaced, cross_reference.DETAIL_BUG_CONFIRMED)
        _observe_provenance(conn, replaced, cross_reference.DETAIL_CVE_CONFIRMED, superseded=True)
        _observe_band(conn, replaced, 'large')
        _observe_band(conn, replaced, 'oversized', superseded=True)

        placement = self._placement(sample.build_frame(corpus_dir, 100))

        self.assertEqual(('normal', 'none'), placement[only_superseded])
        self.assertEqual(('large', 'bug-confirmed'), placement[replaced])


class PinTestCase(SampleTestCase):

    def test_the_pin_identifies_what_was_sampled(self):
        corpus_dir = self._build_corpus()
        conn = self._open_ledger(corpus_dir)
        _observe(conn, _PLAIN[0], risk.RISK_KIND, 'low', risk.RISK_OBSERVED_BY_PREFIX + 'model')
        _observe_band(conn, _PLAIN[1], 'large', superseded=True)
        conn.close()
        os.utime(os.path.join(corpus_dir, 'ledger.sqlite'), (_LEDGER_MTIME, _LEDGER_MTIME))

        pin = sample.build_frame(corpus_dir, 3, seed=42)['pin']

        self.assertEqual(
            datetime.datetime.fromtimestamp(_LEDGER_MTIME, tz=datetime.timezone.utc).isoformat(),
            pin['ledger_mtime'])
        self.assertEqual({
            cross_reference.PROVENANCE_KIND: len(_CVE) + len(_BUG) + len(_CLAIM),
            reviewability.REVIEWABILITY_KIND: len(_LARGE) + len(_OVERSIZED),
            risk.RISK_KIND: 1,
        }, pin['live_observation_counts'])
        self.assertEqual(_TRACKER_DATE, pin['security_tracker_snapshot_date'])
        self.assertEqual(_BTS_DATE, pin['bts_snapshot_date'])
        self.assertEqual(_INDEX_META, pin['fingerprint_index_meta'])
        self.assertEqual(42, pin['seed'])
        self.assertEqual('%d.%d' % sys.version_info[:2], pin['python_version'])


class GateIndependenceTestCase(SampleTestCase):
    """The sample is for checking the security-risk gate, so the gate must have no say in it."""

    def _selection(self, corpus_dir):
        # Not the pin: its mtime and per-kind counts are meant to move when the ledger does.
        frame = sample.build_frame(corpus_dir, 3, seed=11)
        return frame['strata'], frame['members']

    def test_security_risk_observations_do_not_change_the_sample(self):
        corpus_dir = self._build_corpus()
        conn = self._open_ledger(corpus_dir)
        baseline = self._selection(corpus_dir)
        levels = ('none', 'low', 'elevated', 'high')
        observers = (risk.RISK_OBSERVED_BY_PREFIX + 'model', risk.RISK_CULL_OBSERVED_BY,
                     risk.RISK_INJECTION_OBSERVED_BY)

        # Add. Levels are uneven and leave some fingerprints unscored, so that filtering,
        # stratifying or ordering on them would each move something.
        for index, fingerprint in enumerate(_EVERY_FINGERPRINT):
            if index % 5:
                _observe(conn, fingerprint, risk.RISK_KIND, levels[index * 7 % len(levels)],
                         observers[index % len(observers)])
        self.assertEqual(baseline, self._selection(corpus_dir), 'after adding gate levels')

        # Change.
        for index, fingerprint in enumerate(_EVERY_FINGERPRINT):
            ledger.supersede_observations_for_fingerprint(
                conn, fingerprint=fingerprint, kind=risk.RISK_KIND, superseded_at=_WHEN)
            if index % 3:
                _observe(conn, fingerprint, risk.RISK_KIND, levels[-1 - index % len(levels)], observers[0])
        self.assertEqual(baseline, self._selection(corpus_dir), 'after changing gate levels')

        # Remove.
        conn.execute('DELETE FROM observation WHERE kind = ?', (risk.RISK_KIND,))
        conn.commit()
        self.assertEqual(baseline, self._selection(corpus_dir), 'after removing gate levels')


class TargetParsingTestCase(testtools.TestCase):
    """``--target`` is how step 1f allocates the real budget, so its grammar is pinned here."""

    def test_a_target_names_a_band_a_provenance_and_a_count(self):
        self.assertEqual(('large', 'cve-confirmed', 40),
                         sample.parse_target('large/cve-confirmed=40'))

    def test_either_half_may_be_a_wildcard(self):
        self.assertEqual(('*', 'cve-confirmed', 12), sample.parse_target('*/cve-confirmed=12'))
        self.assertEqual(('oversized', '*', 0), sample.parse_target('oversized/*=0'))
        self.assertEqual(('*', '*', 3), sample.parse_target('*/*=3'))

    def test_a_malformed_target_is_refused(self):
        for value in ('large/cve-confirmed', 'large=40', 'large/cve-confirmed=x',
                      '/cve-confirmed=40', 'large/=40', 'large/cve-confirmed=-1', ''):
            self.assertRaises(argparse.ArgumentTypeError, sample.parse_target, value)

    def test_an_unknown_band_or_provenance_is_refused(self):
        self.assertRaises(argparse.ArgumentTypeError, sample.parse_target, 'huge/cve-confirmed=1')
        self.assertRaises(argparse.ArgumentTypeError, sample.parse_target, 'large/cve-maybe=1')

    def test_the_last_matching_target_wins(self):
        overrides = [('*', '*', 1), ('large', '*', 2), ('large', 'cve-confirmed', 3)]

        self.assertEqual(3, sample.target_for('large', 'cve-confirmed', 9, overrides))
        self.assertEqual(2, sample.target_for('large', 'none', 9, overrides))
        self.assertEqual(1, sample.target_for('normal', 'none', 9, overrides))

    def test_no_target_leaves_the_per_stratum_default(self):
        self.assertEqual(9, sample.target_for('normal', 'none', 9, []))


class SampleCliTestCase(SampleTestCase):

    def _main(self, *argv):
        """``main`` with the streams captured. argparse exits rather than returning, so a
        rejected argument and a refused corpus both arrive here as the same status."""
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            try:
                status = sample.main(list(argv))
            except SystemExit as exc:
                status = exc.code
        return status, stderr.getvalue()

    def test_a_missing_database_is_refused_without_writing_a_frame(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        output = os.path.join(tempdir.name, 'frame.json')

        status, stderr = self._main(tempdir.name, '--output', output, '--per-stratum', '1')

        self.assertEqual(2, status)
        self.assertIn('not found', stderr)
        self.assertFalse(os.path.exists(output))

    def test_a_non_positive_per_stratum_is_refused(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'frame.json')

        for value in ('0', '-1'):
            status, _ = self._main(corpus_dir, '--output', output, '--per-stratum', value)
            self.assertEqual(2, status)
            self.assertFalse(os.path.exists(output))

    def test_a_ledger_refusal_is_an_error_line_not_a_traceback(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'frame.json')

        with mock.patch.object(sample, 'build_frame', side_effect=ValueError('unknown provenance')):
            status, stderr = self._main(corpus_dir, '--output', output, '--per-stratum', '1')

        self.assertEqual(2, status)
        self.assertIn('error: unknown provenance', stderr)
        self.assertFalse(os.path.exists(output))

    def test_a_frame_with_no_members_is_not_written(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'frame.json')

        status, stderr = self._main(corpus_dir, '--output', output, '--per-stratum', '1', '--target', '*/*=0')

        self.assertEqual(2, status)
        self.assertIn('no members', stderr)
        self.assertFalse(os.path.exists(output))

    def test_an_unwritable_output_is_an_error_line_and_leaves_nothing_behind(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'no-such-dir', 'frame.json')

        status, stderr = self._main(corpus_dir, '--output', output, '--per-stratum', '1')

        self.assertEqual(2, status)
        self.assertIn('error:', stderr)

    def test_a_failed_replace_leaves_no_partial_file(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'out')
        os.mkdir(output)

        status, _ = self._main(corpus_dir, '--output', output, '--per-stratum', '1')

        self.assertEqual(2, status)
        self.assertFalse(os.path.exists(output + '.partial'))

    def test_an_unknown_provenance_detail_is_refused_by_the_real_guard(self):
        corpus_dir = self._build_corpus()
        conn = self._open_ledger(corpus_dir)
        _observe_provenance(conn, _PLAIN[0], 'cve-maybe')

        with self.assertRaises(ValueError) as caught:
            sample.build_frame(corpus_dir, 1)
        self.assertIn('cve-maybe', str(caught.exception))

    def test_an_index_with_no_snapshot_date_is_refused(self):
        corpus_dir = self._build_corpus()
        conn = sqlite3.connect(os.path.join(corpus_dir, 'bts.sqlite'))
        conn.execute('DELETE FROM bts_meta')
        conn.commit()
        conn.close()

        with self.assertRaises(ValueError) as caught:
            sample.build_frame(corpus_dir, 1)
        self.assertIn('no snapshot_date', str(caught.exception))

    def test_a_negative_target_can_never_reach_the_draw(self):
        corpus_dir = self._build_corpus()

        self.assertRaises(ValueError, sample.build_frame, corpus_dir, 2, [('*', '*', -1)])

    def test_a_drawn_frame_is_written_as_json(self):
        corpus_dir = self._build_corpus()
        output = os.path.join(corpus_dir, 'frame.json')

        status, _ = self._main(corpus_dir, '--output', output, '--per-stratum', '2',
                               '--target', '*/cve-confirmed=1')

        self.assertEqual(0, status)
        with open(output, encoding='utf-8') as handle:
            frame = json.load(handle)
        self.assertEqual(['*/cve-confirmed=1'], frame['allocation']['overrides'])
        self.assertEqual(1, self._strata(frame)[('normal', 'cve-confirmed')]['drawn'])


class NestingTestCase(testtools.TestCase):
    """``draw`` over one stratum big enough to tell a nesting draw from an accidental one.

    Nesting comes from permuting the whole pool once and truncating, which holds for every pool
    size and seed. Drawing ``k`` directly instead would agree with it for most of them -- including
    every group in the small fixture above -- so this pins the arithmetic at a pool of 25 under
    seed 18, where the two disagree: 3 of 25 is then not a subset of 8 of 25. The real corpus has
    a 25-member stratum.
    """

    def _draw(self, per_stratum, seed=18):
        representatives = {'fp-%03d' % index: 'sha-%03d' % index for index in range(25)}
        _, members = sample.draw(representatives, {}, {}, per_stratum, [], seed)
        return {member['fingerprint'] for member in members}

    def test_a_larger_draw_contains_the_smaller_one_at_every_size(self):
        for small, large in ((2, 5), (3, 8), (5, 20)):
            drawn_small, drawn_large = self._draw(small), self._draw(large)

            self.assertEqual(small, len(drawn_small))
            self.assertEqual(large, len(drawn_large))
            self.assertTrue(drawn_small <= drawn_large, '%d of 25 not within %d' % (small, large))
