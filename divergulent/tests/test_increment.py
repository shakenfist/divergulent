"""Tests for divergulent.classify.increment -- the increment observation and its review.

Offline. Every ledger is this test's own, created fresh in a temporary directory
and populated with ``append_observation`` directly, so no test needs a corpus, a
rule engine or the shared curation ledger.

The last two cases are the reviewer-facing integration, and they live here rather
than in the front-ends' own test modules so the increment's read side, its
rendering and its two front-ends are read together.  They borrow the CLI and web
fixtures from those modules; the web fixture already borrows the CLI's.
"""
import contextlib
import io
import json
import os
import sys
import tempfile

import testtools

from divergulent.classify import increment as increment_mod
from divergulent.classify import ledger as ledger_mod
from divergulent.classify import review as review_mod
from divergulent.tests import test_review
from divergulent.tests import test_review_web


WHEN = '2026-12-27T00:00:00Z'
FINGERPRINT = 'f' * 16
OTHER_FINGERPRINT = 'e' * 16
DIFF = ('--- src/main.c\n'
        '+++ src/main.c\n'
        '@@\n'
        '-one\n'
        '+two\n')
# A second upload's increment, for the revert case where one fingerprint carries two.
OTHER_DIFF = ('--- src/other.c\n'
              '+++ src/other.c\n'
              '@@\n'
              '-three\n'
              '+four\n')
DETAIL_FIELDS = {'source_package': 'alpha', 'from_version': '1.0-1', 'to_version': '1.0-2',
                 'added': 2, 'removed': 1, 'binary_files': 0, 'max_lines': 5000,
                 'truncated': False}
SIZE_LINE = 'alpha 1.0-1..1.0-2: +2 -1 (3 changed), 0 binary files'
OTHER_SIZE_LINE = 'alpha 1.0-2..1.0-4: +2 -1 (3 changed), 0 binary files'


def seed_increment(conn, fingerprint, *, evidence=DIFF, **overrides):
    """Append one live increment observation on ``fingerprint``, through the real API."""
    fields = dict(DETAIL_FIELDS, **overrides)
    ledger_mod.append_observation(
        conn, fingerprint=fingerprint, kind=increment_mod.INCREMENT_KIND,
        detail=increment_mod.detail_for(**fields), evidence=evidence,
        observed_by=increment_mod.INCREMENT_OBSERVED_BY,
        rule_version=increment_mod.INCREMENT_VERSION, observed_at=WHEN, commit=True)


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
        return increment_mod.detail_for(**dict(DETAIL_FIELDS, **overrides))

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


class BlocksTestCase(IncrementLedgerTestCase):
    """The shape the front-ends iterate, and the note they share."""

    def _blocks(self):
        return increment_mod.review_blocks(
            increment_mod.live_increment_for(self.conn, FINGERPRINT))

    def test_no_increment_is_no_blocks_and_no_note(self):
        self.assertEqual((), increment_mod.review_blocks(None))
        self.assertIsNone(increment_mod.ambiguity_note(None))

    def test_one_increment_is_one_block_carrying_its_size_and_diff(self):
        self._append()
        blocks = self._blocks()
        self.assertEqual(1, len(blocks))
        self.assertEqual(SIZE_LINE, blocks[0]['size'])
        self.assertEqual(DIFF, blocks[0]['diff'])
        self.assertEqual(increment_mod.INCREMENT_VERSION, blocks[0]['rule_version'])
        self.assertEqual(WHEN, blocks[0]['observed_at'])
        self.assertIsNone(increment_mod.ambiguity_note(
            increment_mod.live_increment_for(self.conn, FINGERPRINT)))

    def test_every_live_increment_gets_a_block_and_the_note_counts_them(self):
        self._append(detail=self._detail(from_version='1.0-2', to_version='1.0-4'),
                     evidence=OTHER_DIFF)
        self._append()
        blocks = self._blocks()
        self.assertEqual([OTHER_SIZE_LINE, SIZE_LINE], [block['size'] for block in blocks])
        self.assertEqual([OTHER_DIFF, DIFF], [block['diff'] for block in blocks])
        self.assertIn('2 live increments share this fingerprint', increment_mod.ambiguity_note(
            increment_mod.live_increment_for(self.conn, FINGERPRINT)))

    def test_a_row_with_no_evidence_carries_no_diff(self):
        self._append(evidence=None)
        self.assertIsNone(self._blocks()[0]['diff'])


def _paged_view(context):
    """The whole paged CLI review view for ``context`` -- exactly what a reviewer sees.

    ``_interactive_ask`` pages through ``_page``, which prints when stdout is not a TTY
    (it never is under the runner), so capturing stdout captures the view.  stdin is
    scripted so the verdict prompt returns at once.
    """
    original_stdin = sys.stdin
    sys.stdin = io.StringIO('defer\n')
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            review_mod._interactive_ask(context, blind=True)
    finally:
        sys.stdin = original_stdin
    return buffer.getvalue()


class CliReviewViewTestCase(test_review.ReviewFixture, testtools.TestCase):
    """The CLI pager view: the increment beside the blob, or the view exactly as it was."""

    def _view(self, seeds=()):
        conn, corpus_dir, index_path, fp_hex = self._setup()
        for evidence, overrides in seeds:
            seed_increment(conn, fp_hex, evidence=evidence, **overrides)
        context = review_mod.build_review_context(
            conn, corpus_dir, index_path, fingerprint=fp_hex,
            fetch=test_review._recording_fetch()[0])
        return context, _paged_view(context)

    def test_the_increment_size_sits_beside_the_blobs_and_its_diff_is_readable(self):
        _context, view = self._view([(DIFF, {})])
        self.assertIn('files changed:', view)
        self.assertIn('  ' + SIZE_LINE, view)
        # The increment diff is on the page to read ...
        self.assertIn('+two', view)
        # ... and the blob it was cut from is still there in full underneath it.
        self.assertIn('char buf[4096]', view)
        self.assertLess(view.index(SIZE_LINE), view.index('char buf[4096]'))

    def test_every_live_increment_is_shown_under_the_note(self):
        _context, view = self._view([(OTHER_DIFF, dict(from_version='1.0-2', to_version='1.0-4')),
                                     (DIFF, {})])
        self.assertIn('2 live increments share this fingerprint', view)
        self.assertIn(OTHER_SIZE_LINE, view)
        self.assertIn(SIZE_LINE, view)
        self.assertIn('+four', view)
        self.assertIn('+two', view)

    def test_a_row_with_no_diff_says_so_rather_than_showing_a_blank(self):
        _context, view = self._view([(None, {})])
        self.assertIn('(this increment recorded no diff)', view)

    def test_a_fingerprint_with_no_increment_renders_as_it_did_before(self):
        context, view = self._view()
        # The formatter is the view's only insertion point, so an empty list from it
        # is what makes this view byte-identical to the pre-increment one.
        self.assertEqual([], review_mod._format_increment(context))
        self.assertNotIn('increment', view.lower())
        self.assertIn('char buf[4096]', view)


class WebReviewViewTestCase(test_review_web.ReviewWebFixture, testtools.TestCase):
    """The web review page: the same facts as the CLI, in the markup this UI uses."""

    def _page(self, seeds=()):
        client, conn, fp_hex = self._client()
        for evidence, overrides in seeds:
            seed_increment(conn, fp_hex, evidence=evidence, **overrides)
        return client.get('/review/' + fp_hex).get_data(as_text=True)

    def test_the_increment_size_and_diff_are_on_the_page_with_the_blob(self):
        page = self._page([(DIFF, {})])
        self.assertIn('Files changed', page)
        self.assertIn(SIZE_LINE, page)
        self.assertIn('+two', page)
        self.assertIn('char buf[4096]', page)
        self.assertLess(page.index(SIZE_LINE), page.index('Diff in upstream context'))

    def test_every_live_increment_is_on_the_page_under_the_note(self):
        page = self._page([(OTHER_DIFF, dict(from_version='1.0-2', to_version='1.0-4')),
                           (DIFF, {})])
        self.assertIn('2 live increments share this fingerprint', page)
        self.assertIn(OTHER_SIZE_LINE, page)
        self.assertIn(SIZE_LINE, page)
        self.assertIn('+four', page)
        self.assertIn('+two', page)

    def test_a_row_with_no_diff_says_so_rather_than_showing_a_blank(self):
        self.assertIn('(this increment recorded no diff)', self._page([(None, {})]))

    def test_a_fingerprint_with_no_increment_renders_as_it_did_before(self):
        page = self._page()
        self.assertNotIn('ncrement', page)
        self.assertIn('char buf[4096]', page)
