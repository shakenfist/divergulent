"""Tests for divergulent.classify.increment -- the increment observation's read side.

Offline. Every ledger is this test's own, created fresh in a temporary directory
and populated with ``append_observation`` directly, so no test needs a corpus, a
rule engine or the shared curation ledger.
"""
import json
import os
import tempfile

import testtools

from divergulent.classify import increment as increment_mod
from divergulent.classify import ledger as ledger_mod


WHEN = '2026-12-27T00:00:00Z'
FINGERPRINT = 'f' * 16
OTHER_FINGERPRINT = 'e' * 16
DIFF = ('--- src/main.c\n'
        '+++ src/main.c\n'
        '@@\n'
        '-one\n'
        '+two\n')


class IncrementLedgerTestCase(testtools.TestCase):
    """A throwaway ledger per test, written through the real ledger API."""

    def setUp(self):
        super().setUp()
        directory = tempfile.mkdtemp(prefix='divergulent-increment-read-')
        self.addCleanup(self._remove, directory)
        self.path = os.path.join(directory, 'ledger.sqlite')
        ledger_mod.create_ledger(self.path).close()
        self.conn = ledger_mod.open_ledger(self.path)
        self.addCleanup(self.conn.close)

    @staticmethod
    def _remove(directory):
        for name in os.listdir(directory):
            os.unlink(os.path.join(directory, name))
        os.rmdir(directory)

    def _detail(self, **overrides):
        fields = {'source_package': 'alpha', 'from_version': '1.0-1', 'to_version': '1.0-2',
                  'added': 2, 'removed': 1, 'binary_files': 0, 'max_lines': 5000, 'truncated': False}
        fields.update(overrides)
        return increment_mod.detail_for(**fields)

    def _append(self, *, fingerprint=FINGERPRINT, detail=None, evidence=DIFF,
                kind=None, observed_by=None, rule_version=None, superseded_at=None):
        row_id = ledger_mod.append_observation(
            self.conn, fingerprint=fingerprint,
            kind=increment_mod.INCREMENT_KIND if kind is None else kind,
            detail=self._detail() if detail is None else detail,
            evidence=evidence,
            observed_by=increment_mod.INCREMENT_OBSERVED_BY if observed_by is None else observed_by,
            rule_version=increment_mod.INCREMENT_VERSION if rule_version is None else rule_version,
            observed_at=WHEN, commit=True)
        if superseded_at is not None:
            self.conn.execute('UPDATE observation SET superseded_at = ? WHERE id = ?',
                              (superseded_at, row_id))
            self.conn.commit()
        return row_id


class ReadTestCase(IncrementLedgerTestCase):

    def test_no_increment_for_the_fingerprint(self):
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_an_increment_on_another_fingerprint_is_not_this_one(self):
        self._append(fingerprint=OTHER_FINGERPRINT)
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_one_live_increment(self):
        self._append()
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertFalse(report.ambiguous)
        self.assertEqual(1, len(report.observations))
        observation = report.observations[0]
        self.assertEqual(FINGERPRINT, observation.fingerprint)
        self.assertEqual('alpha', observation.fields['source_package'])
        self.assertEqual(3, observation.fields['changed'])
        self.assertEqual(DIFF, observation.diff)
        self.assertEqual(increment_mod.INCREMENT_OBSERVED_BY, observation.observed_by)
        self.assertEqual(increment_mod.INCREMENT_VERSION, observation.rule_version)
        self.assertEqual(WHEN, observation.observed_at)

    def test_a_superseded_row_is_ignored(self):
        self._append(superseded_at=WHEN)
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_a_superseded_row_beside_a_live_one_is_ignored(self):
        self._append(detail=self._detail(to_version='1.0-1.1'), superseded_at=WHEN)
        self._append()
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertEqual(1, len(report.observations))
        self.assertEqual('1.0-2', report.observations[0].fields['to_version'])

    def test_several_live_rows_are_all_reported(self):
        # A revert restores an earlier blob exactly, so one fingerprint can be
        # the to-side of two uploads. Neither may be dropped: the key cannot say
        # which upload each belongs to, and showing one alone would show a
        # reviewer another upload's increment with nothing to say so.
        self._append(detail=self._detail(from_version='1.0-2', to_version='1.0-4'))
        self._append()
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertTrue(report.ambiguous)
        self.assertEqual(['1.0-4', '1.0-2'],
                         [obs.fields['to_version'] for obs in report.observations])

    def test_an_observation_of_another_kind_is_ignored(self):
        self._append(kind='dangerous-construct', detail='exec-family', observed_by='rules-scan')
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_an_increment_kind_from_another_observer_is_ignored(self):
        self._append(observed_by='some-other-tool')
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_another_kind_from_this_observer_is_ignored(self):
        self._append(kind='reviewability', detail='oversized')
        self.assertIsNone(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_an_older_rule_version_is_still_read_back(self):
        self._append(rule_version=increment_mod.INCREMENT_VERSION - 1)
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertEqual(increment_mod.INCREMENT_VERSION - 1, report.observations[0].rule_version)

    def test_a_malformed_detail_does_not_raise(self):
        self._append(detail='{not json')
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertEqual({}, report.observations[0].fields)
        self.assertEqual(DIFF, report.observations[0].diff)

    def test_a_detail_that_is_not_an_object_does_not_raise(self):
        self._append(detail=json.dumps([1, 2, 3]))
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertEqual({}, report.observations[0].fields)

    def test_an_increment_with_no_evidence(self):
        self._append(evidence=None)
        report = increment_mod.live_increment_for(self.conn, FINGERPRINT)
        self.assertIsNone(report.observations[0].diff)


class SummaryTestCase(IncrementLedgerTestCase):

    def _summary(self):
        return increment_mod.size_summary(increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_the_size_line_names_the_pair_and_the_counts(self):
        self._append()
        self.assertEqual('alpha 1.0-1..1.0-2: +2 -1 (3 changed), 0 binary files', self._summary())

    def test_binary_files_are_counted(self):
        self._append(detail=self._detail(binary_files=4))
        self.assertIn('4 binary files', self._summary())

    def test_a_truncated_diff_names_its_ceiling(self):
        self._append(detail=self._detail(truncated=True, max_lines=5000))
        self.assertEqual('alpha 1.0-1..1.0-2: +2 -1 (3 changed), 0 binary files, '
                         'diff cut at 5000 lines', self._summary())

    def test_an_untruncated_diff_says_nothing_about_cutting(self):
        self._append()
        self.assertNotIn('cut', self._summary())

    def test_a_malformed_detail_renders_as_unreadable(self):
        self._append(detail='{not json')
        self.assertEqual('increment on %s: detail unreadable' % FINGERPRINT, self._summary())

    def test_a_count_that_is_not_a_number_renders_as_unknown(self):
        self._append(detail=json.dumps({'source_package': 'alpha', 'from_version': '1.0-1',
                                        'to_version': '1.0-2', 'added': 'two'}))
        self.assertEqual('alpha 1.0-1..1.0-2: +? -? (? changed), ? binary files', self._summary())

    def test_a_detail_missing_the_pair_renders_the_gap(self):
        self._append(detail=json.dumps({'added': 2, 'removed': 1, 'changed': 3, 'binary_files': 0}))
        self.assertEqual('? ?..?: +2 -1 (3 changed), 0 binary files', self._summary())

    def test_several_live_rows_are_summarised_as_ambiguous(self):
        self._append(detail=self._detail(from_version='1.0-2', to_version='1.0-4'))
        self._append()
        summary = self._summary()
        self.assertIn('2 live increments share this fingerprint', summary)
        self.assertIn('alpha 1.0-2..1.0-4: +2 -1 (3 changed), 0 binary files', summary)
        self.assertIn('alpha 1.0-1..1.0-2: +2 -1 (3 changed), 0 binary files', summary)
