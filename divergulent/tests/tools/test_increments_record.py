"""Tests for tools/increments/record.py -- increments into the classification ledger.

All offline. The rebuild boundary is injected: a fake unpacker lays down the two
trees the real one would, so no test needs ``dpkg-source``, an archive or a
network, and the blob each tree carries is a real patch body put through the
real fingerprinter. Every ledger a test touches is its own, built fresh in a
temporary directory.

``record.py`` is loaded via ``importlib`` since it lives under ``tools/``, not
the importable ``divergulent`` package.
"""
import argparse
import importlib.util
import json
import os
import sys
import tempfile

import testtools

from divergulent import reconstruct
from divergulent.classify import fingerprint as fingerprint_module
from divergulent.classify import increment as increment_mod
from divergulent.classify import ledger as ledger_mod


_RECORD_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'tools', 'increments', 'record.py')


def _load_record():
    """Import ``record.py`` via ``importlib`` (it is not part of the package).

    Registered in ``sys.modules`` before it executes because ``dataclass``
    resolves a class's annotations through the module it was defined in, which
    an unregistered module does not have.
    """
    spec = importlib.util.spec_from_file_location('increments_record', _RECORD_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


record = _load_record()

_BLOB_A = ('--- a/src/main.c\n'
           '+++ b/src/main.c\n'
           '@@ -1,3 +1,3 @@\n'
           '-int old(void);\n'
           '+int new(void);\n')
_BLOB_B = ('--- a/src/main.c\n'
           '+++ b/src/main.c\n'
           '@@ -1,4 +1,4 @@\n'
           '-int old(void);\n'
           '+int newer(void);\n')

_INCREMENT_TEXT = ('--- src/main.c\n'
                   '+++ src/main.c\n'
                   '@@\n'
                   '-one\n'
                   '+two\n')


def _digest(body):
    return fingerprint_module.fingerprint(body)[1]


def _row(package='alpha', from_version='1.0-1', to_version='1.0-2', state='delta',
         added=2, removed=1, changed=3, binary_files=0, **fields):
    row = {'source_package': package, 'from_version': from_version, 'to_version': to_version,
           'state': state, 'added': added, 'removed': removed, 'changed': changed,
           'binary_files': binary_files, 'from_origs': None, 'to_origs': None, 'error': None}
    row.update(fields)
    return row


class _Trees:
    """A fake unpacker that lays down the trees the real one would.

    ``blobs`` maps a ``.dsc`` path to the ``debian/patches`` entries that
    upload carries, so a test says what each side's blob is and the module
    fingerprints it for real.
    """

    def __init__(self, blobs):
        self.blobs = blobs
        self.unpacked = []

    def unpack(self, dsc_path, tree_path, **kwargs):
        entries = self.blobs.get(dsc_path)
        if entries is None:
            return reconstruct.ReconstructionFailure('unpack', dsc_path, 'no such upload here')
        self.unpacked.append(dsc_path)
        patches = os.path.join(tree_path, 'debian', 'patches')
        os.makedirs(patches)
        for name, body in entries.items():
            with open(os.path.join(patches, name), 'w', encoding='utf-8') as handle:
                handle.write(body)
        return tree_path


def _increment_stub(text=_INCREMENT_TEXT, truncated=False, binary_files=()):
    def stub(from_tree, to_tree, **kwargs):
        return reconstruct.TreeIncrement(text=text, binary_files=binary_files, truncated=truncated)
    return stub


class _RecordTestCase(testtools.TestCase):
    """A store, a files directory and a ledger of this test's own."""

    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.store_path = os.path.join(self.root, 'increments.jsonl')
        self.files_dir = os.path.join(self.root, record.STORE_NAME)
        self.ledger_path = os.path.join(self.root, 'ledger.sqlite')
        ledger_mod.create_ledger(self.ledger_path).close()

    def _write_store(self, rows):
        with open(self.store_path, 'w', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True) + '\n')

    def _place_upload(self, package, version, name=None):
        """An upload directory holding one ``.dsc``, returning its path."""
        directory = os.path.join(self.files_dir, package, version)
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, name or '%s_%s.dsc' % (package, version))
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 3.0 (quilt)\n')
        return path

    def _pair(self, package='alpha', from_version='1.0-1', to_version='1.0-2',
              from_blobs=None, to_blobs=None):
        """Both uploads of one pair placed, with a fake unpacker over them."""
        from_dsc = self._place_upload(package, from_version)
        to_dsc = self._place_upload(package, to_version)
        return _Trees({from_dsc: from_blobs if from_blobs is not None else {'debian-changes': _BLOB_A},
                       to_dsc: to_blobs if to_blobs is not None else {'debian-changes': _BLOB_B}})

    def _record(self, trees=None, *, increment=None, **kwargs):
        return record.record(
            self.store_path, self.ledger_path, now='2026-12-27T00:00:00+00:00',
            workspace=os.path.join(self.root, 'workspace'), quiet=True,
            unpack=(trees or _Trees({})).unpack,
            increment=increment or _increment_stub(), **kwargs)

    def _observations(self, fingerprint):
        conn = ledger_mod.open_ledger(self.ledger_path)
        try:
            return ledger_mod.observations_for(conn, fingerprint)
        finally:
            conn.close()

    def _observation_count(self):
        conn = ledger_mod.open_ledger(self.ledger_path)
        try:
            return conn.execute('SELECT COUNT(*) FROM observation').fetchone()[0]
        finally:
            conn.close()


class StoreTestCase(_RecordTestCase):
    """Reading the crawl's append-only results."""

    def test_the_last_row_for_a_pair_is_the_answer(self):
        self._write_store([
            _row(state='error', changed=None, error='fetch-failed: nothing'),
            _row(added=4, removed=0, changed=4)])
        store = record.read_store(self.store_path)
        self.assertEqual(1, len(store))
        self.assertEqual('delta', store[('alpha', '1.0-1', '1.0-2')]['state'])

    def test_a_half_written_final_line_is_ignored(self):
        with open(self.store_path, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(_row(), sort_keys=True) + '\n')
            handle.write('{"source_package": "alpha", "from_vers')
        self.assertEqual(1, len(record.read_store(self.store_path)))

    def test_a_version_that_is_not_a_path_component_yields_no_upload_path(self):
        self.assertIsNone(record.dsc_path(self.files_dir, 'alpha', '../../etc'))
        self.assertIsNone(record.dsc_path(self.files_dir, '..', '1.0-1'))


class SkipReasonTestCase(_RecordTestCase):
    """Each reason a pair carries no increment, counted under its own name."""

    def _only_skip(self, stats):
        """The single reason this run skipped under, asserting there is exactly one."""
        reasons = [reason for reason, count in stats.skipped.items() if count]
        self.assertEqual(1, len(reasons), reasons)
        return reasons[0]

    def test_an_orig_changed_pair_is_skipped_as_orig_changed(self):
        self._write_store([_row(state='orig-changed', added=None, removed=None, changed=None)])
        stats = self._record()
        self.assertEqual(record.SKIP_ORIG_CHANGED, self._only_skip(stats))
        self.assertEqual(0, stats.recorded)

    def test_an_error_row_is_skipped_as_an_error_row(self):
        self._write_store([_row(state='error', changed=None, error='reconstruct-failed: no')])
        self.assertEqual(record.SKIP_ERROR_ROW, self._only_skip(self._record()))

    def test_a_no_pairs_row_is_skipped_as_no_pairs(self):
        self._write_store([_row(state='no-pairs', from_version=None, to_version=None, changed=None)])
        self.assertEqual(record.SKIP_NO_PAIRS, self._only_skip(self._record()))

    def test_a_state_this_tool_does_not_know_is_skipped_as_unknown(self):
        self._write_store([_row(state='invented-later')])
        self.assertEqual(record.SKIP_UNKNOWN_STATE, self._only_skip(self._record()))

    def test_a_pair_that_changed_no_line_is_skipped_as_unchanged(self):
        self._write_store([_row(added=0, removed=0, changed=0)])
        self.assertEqual(record.SKIP_UNCHANGED, self._only_skip(self._record()))

    def test_a_pair_whose_dsc_was_never_stored_is_skipped_as_missing(self):
        self._write_store([_row()])
        self.assertEqual(record.SKIP_MISSING_UPLOAD, self._only_skip(self._record()))

    def test_an_upload_directory_with_two_dscs_is_skipped_as_missing(self):
        self._write_store([_row()])
        trees = self._pair()
        self._place_upload('alpha', '1.0-2', name='alpha_1.0-2.extra.dsc')
        self.assertEqual(record.SKIP_MISSING_UPLOAD, self._only_skip(self._record(trees)))

    def test_an_upload_that_will_not_rebuild_is_skipped_as_unpack_failed(self):
        self._write_store([_row()])
        self._place_upload('alpha', '1.0-1')
        self._place_upload('alpha', '1.0-2')
        self.assertEqual(record.SKIP_UNPACK_FAILED, self._only_skip(self._record(_Trees({}))))

    def test_an_upload_carrying_no_blob_is_skipped_as_no_blob(self):
        self._write_store([_row()])
        trees = self._pair(to_blobs={'0001-a-named-patch.patch': _BLOB_B})
        self.assertEqual(record.SKIP_NO_BLOB, self._only_skip(self._record(trees)))

    def test_an_upload_carrying_two_blobs_is_skipped_as_several(self):
        self._write_store([_row()])
        trees = self._pair(to_blobs={'debian-changes': _BLOB_B, 'debian-changes-1.0-2': _BLOB_A})
        self.assertEqual(record.SKIP_SEVERAL_BLOBS, self._only_skip(self._record(trees)))

    def test_a_pair_whose_uploads_share_a_blob_fingerprint_is_skipped_as_same_blob(self):
        self._write_store([_row()])
        trees = self._pair(from_blobs={'debian-changes': _BLOB_A},
                           to_blobs={'debian-changes': _BLOB_A})
        stats = self._record(trees)
        self.assertEqual(record.SKIP_SAME_BLOB, self._only_skip(stats))
        self.assertEqual(0, stats.recorded)
        self.assertEqual(0, self._observation_count())

    def test_a_blob_differing_only_in_what_normalisation_strips_counts_as_shared(self):
        # The hunk header's line numbers are stripped, so two blobs that differ
        # in nothing else are one fingerprint and the pair has no blob change.
        self._write_store([_row()])
        trees = self._pair(from_blobs={'debian-changes': _BLOB_A},
                           to_blobs={'debian-changes': _BLOB_A.replace('@@ -1,3 +1,3 @@', '@@ -9,3 +9,3 @@')})
        self.assertEqual(record.SKIP_SAME_BLOB, self._only_skip(self._record(trees)))

    def test_trees_that_differ_in_no_text_are_skipped_as_empty(self):
        self._write_store([_row()])
        trees = self._pair()
        stats = self._record(trees, increment=_increment_stub(text=''))
        self.assertEqual(record.SKIP_EMPTY_INCREMENT, self._only_skip(stats))
        self.assertEqual(0, self._observation_count())

    def test_trees_that_could_not_be_compared_are_skipped_as_failed(self):
        self._write_store([_row()])
        trees = self._pair()

        def failing(from_tree, to_tree, **kwargs):
            return reconstruct.ReconstructionFailure('compare', to_tree, 'diff timed out')

        self.assertEqual(record.SKIP_INCREMENT_FAILED, self._only_skip(self._record(trees, increment=failing)))

    def test_every_reason_is_its_own_counter(self):
        self.assertEqual(len(record.SKIP_REASONS), len(set(record.SKIP_REASONS)))

    def test_the_counts_sum_to_the_pairs_not_recorded(self):
        self._write_store([
            _row(to_version='1.0-2'),
            _row(from_version='1.0-2', to_version='1.0-3', state='orig-changed'),
            _row(from_version='1.0-3', to_version='1.0-4', state='error'),
            _row(from_version='1.0-4', to_version='1.0-5', added=0, removed=0, changed=0),
            _row(package='beta', state='no-pairs', from_version=None, to_version=None)])
        trees = self._pair()
        stats = self._record(trees)
        self.assertEqual(5, stats.pairs)
        self.assertEqual(1, stats.recorded)
        self.assertEqual(stats.pairs, stats.recorded + stats.skipped_total)
        self.assertEqual(
            {record.SKIP_ORIG_CHANGED: 1, record.SKIP_ERROR_ROW: 1,
             record.SKIP_UNCHANGED: 1, record.SKIP_NO_PAIRS: 1},
            {reason: count for reason, count in stats.skipped.items() if count})


class ObservationTestCase(_RecordTestCase):
    """What a recorded increment is, and where it lands."""

    def test_a_changed_pair_becomes_one_increment_observation(self):
        self._write_store([_row(added=2, removed=1, changed=3, binary_files=1)])
        trees = self._pair()
        stats = self._record(trees)

        self.assertEqual(1, stats.recorded)
        rows = self._observations(_digest(_BLOB_B))
        self.assertEqual(1, len(rows))
        self.assertEqual(increment_mod.INCREMENT_KIND, rows[0]['kind'])
        self.assertEqual(increment_mod.INCREMENT_OBSERVED_BY, rows[0]['observed_by'])
        self.assertEqual(increment_mod.INCREMENT_VERSION, rows[0]['rule_version'])
        self.assertEqual('2026-12-27T00:00:00+00:00', rows[0]['observed_at'])
        self.assertIsNone(rows[0]['superseded_at'])

    def test_the_observation_is_keyed_on_the_to_side_blob(self):
        self._write_store([_row()])
        trees = self._pair()
        self._record(trees)
        self.assertEqual(1, len(self._observations(_digest(_BLOB_B))))
        self.assertEqual([], list(self._observations(_digest(_BLOB_A))))

    def test_the_detail_carries_the_counts_and_the_version_pair(self):
        self._write_store([_row(added=2, removed=1, changed=3, binary_files=4)])
        trees = self._pair()
        self._record(trees)
        fields = increment_mod.detail_fields(self._observations(_digest(_BLOB_B))[0]['detail'])
        self.assertEqual(
            {'source_package': 'alpha', 'from_version': '1.0-1', 'to_version': '1.0-2',
             'added': 2, 'removed': 1, 'changed': 3, 'binary_files': 4,
             'max_lines': reconstruct.MAX_INCREMENT_LINES, 'truncated': False},
            fields)

    def test_the_counts_come_from_the_store_not_from_the_emitted_text(self):
        # A cut increment still reports the whole difference's size, because the
        # crawl measured it from the trees rather than reading it back out.
        self._write_store([_row(added=400000, removed=218510, changed=618510)])
        trees = self._pair()
        self._record(trees, increment=_increment_stub(truncated=True))
        fields = increment_mod.detail_fields(self._observations(_digest(_BLOB_B))[0]['detail'])
        self.assertEqual(618510, fields['changed'])
        self.assertTrue(fields['truncated'])

    def test_the_evidence_is_the_increment_diff(self):
        self._write_store([_row()])
        trees = self._pair()
        self._record(trees)
        self.assertEqual(_INCREMENT_TEXT, self._observations(_digest(_BLOB_B))[0]['evidence'])

    def test_the_evidence_bytes_are_measured(self):
        self._write_store([_row()])
        trees = self._pair()
        stats = self._record(trees)
        self.assertEqual(len(_INCREMENT_TEXT.encode('utf-8')), stats.evidence_bytes)
        self.assertEqual(len(_INCREMENT_TEXT.encode('utf-8')), stats.largest_evidence_bytes)
        self.assertEqual('alpha 1.0-1..1.0-2', stats.largest_evidence_pair)

    def test_a_dry_run_measures_and_appends_nothing(self):
        self._write_store([_row()])
        trees = self._pair()
        stats = self._record(trees, dry_run=True)
        self.assertEqual(1, stats.recorded)
        self.assertEqual(0, self._observation_count())

    def test_a_limit_considers_only_the_first_pairs_in_key_order(self):
        self._write_store([_row(to_version='1.0-2'), _row(package='beta')])
        stats = self._record(self._pair())
        self.assertEqual(2, stats.pairs)
        self.assertEqual(1, self._record(self._pair(), limit=1).pairs)

    def test_the_unpacked_trees_are_gone_when_the_pair_is_answered(self):
        self._write_store([_row()])
        trees = self._pair()
        stats = self._record(trees)
        self.assertEqual(0, stats.trees_left)
        self.assertEqual([], sorted(os.listdir(os.path.join(self.root, 'workspace'))))


class IdempotenceTestCase(_RecordTestCase):
    """The ledger's second structural promise, over this tool."""

    def test_a_second_run_appends_nothing(self):
        self._write_store([_row()])
        first = self._record(self._pair())
        before = self._observation_count()
        second = self._record(self._pair())

        self.assertEqual(1, first.recorded)
        self.assertEqual(0, second.recorded)
        self.assertEqual(1, second.skipped[record.SKIP_ALREADY_RECORDED])
        self.assertEqual(before, self._observation_count())

    def test_a_third_run_still_appends_nothing(self):
        self._write_store([_row()])
        self._record(self._pair())
        self._record(self._pair())
        self._record(self._pair())
        self.assertEqual(1, self._observation_count())

    def test_another_ceiling_is_not_reported_as_a_conflict(self):
        self._write_store([_row()])
        self._record(self._pair())
        stats = self._record(self._pair(), max_lines=10)
        self.assertEqual(1, stats.skipped[record.SKIP_RECORDED_DIFFERENTLY])
        self.assertEqual(0, stats.skipped[record.SKIP_CONFLICTING])
        self.assertEqual(1, self._observation_count())

    def test_another_diff_for_the_same_pair_is_not_reported_as_a_conflict(self):
        self._write_store([_row()])
        self._record(self._pair())
        stats = self._record(self._pair(), increment=_increment_stub(text=_INCREMENT_TEXT + '+three\n'))
        self.assertEqual(1, stats.skipped[record.SKIP_RECORDED_DIFFERENTLY])
        self.assertEqual(1, self._observation_count())

    def _pairs_sharing_a_blob(self):
        self._write_store([_row(package='alpha'), _row(package='beta')])
        return _Trees({**self._pair(package='alpha').blobs, **self._pair(package='beta').blobs})

    def test_a_real_conflict_is_still_one_under_another_ceiling(self):
        self._record(self._pairs_sharing_a_blob())
        stats = self._record(self._pairs_sharing_a_blob(), max_lines=10)
        self.assertEqual(1, stats.skipped[record.SKIP_RECORDED_DIFFERENTLY])
        self.assertEqual(1, stats.skipped[record.SKIP_CONFLICTING])

    def test_a_dry_run_counts_what_a_real_run_does(self):
        dry = self._record(self._pairs_sharing_a_blob(), dry_run=True)
        self.assertEqual(0, self._observation_count())
        real = self._record(self._pairs_sharing_a_blob())
        self.assertEqual(1, dry.recorded)
        self.assertEqual((real.recorded, real.skipped, real.evidence_bytes),
                         (dry.recorded, dry.skipped, dry.evidence_bytes))

    def test_a_different_increment_on_a_shared_fingerprint_is_not_piled_on(self):
        # Two pairs whose to-side blobs normalise alike: the fingerprint cannot
        # say which increment is whose, so the first stands and the second is
        # reported rather than appended beside it.
        stats = self._record(self._pairs_sharing_a_blob())
        self.assertEqual(1, stats.recorded)
        self.assertEqual(1, stats.skipped[record.SKIP_CONFLICTING])
        self.assertEqual(1, self._observation_count())

    def test_a_live_observation_of_another_kind_is_not_mistaken_for_ours(self):
        self._write_store([_row()])
        conn = ledger_mod.open_ledger(self.ledger_path)
        ledger_mod.append_observation(
            conn, fingerprint=_digest(_BLOB_B), kind='dangerous-construct', detail='eval',
            evidence='eval(x)', observed_by='rules', rule_version=1,
            observed_at='2026-12-01T00:00:00+00:00')
        conn.close()

        stats = self._record(self._pair())
        self.assertEqual(1, stats.recorded)
        self.assertEqual(2, self._observation_count())

    def test_nothing_is_superseded(self):
        self._write_store([_row()])
        self._record(self._pair())
        self._record(self._pair())
        conn = ledger_mod.open_ledger(self.ledger_path)
        try:
            live = conn.execute(
                'SELECT COUNT(*) FROM observation WHERE superseded_at IS NOT NULL').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(0, live)


class DetailTestCase(testtools.TestCase):
    """The increment observation's detail encoding."""

    def test_the_detail_is_canonical_json(self):
        detail = increment_mod.detail_for(
            source_package='alpha', from_version='1.0-1', to_version='1.0-2',
            added=2, removed=1, binary_files=0, max_lines=5000, truncated=False)
        self.assertEqual(sorted(json.loads(detail)), list(json.loads(detail)))
        self.assertEqual(3, json.loads(detail)['changed'])

    def test_the_same_measurement_encodes_identically(self):
        fields = dict(source_package='alpha', from_version='1.0-1', to_version='1.0-2',
                      added=2, removed=1, binary_files=0, max_lines=5000, truncated=False)
        self.assertEqual(increment_mod.detail_for(**fields), increment_mod.detail_for(**fields))

    def test_a_detail_that_is_not_an_increment_reads_as_no_fields(self):
        self.assertEqual({}, increment_mod.detail_fields('oversized'))
        self.assertEqual({}, increment_mod.detail_fields('[1, 2]'))


class MainTestCase(_RecordTestCase):
    """The command line."""

    def test_a_max_lines_of_zero_is_refused(self):
        self.assertEqual(2, record.main(['--max-lines', '0', '--store', self.store_path,
                                         '--ledger', self.ledger_path, '--quiet']))

    def test_a_store_that_does_not_exist_exits_with_a_message(self):
        self.assertEqual(1, record.main(['--store', os.path.join(self.root, 'absent.jsonl'),
                                         '--ledger', self.ledger_path, '--quiet']))

    def test_a_ledger_that_is_not_one_exits_with_a_message(self):
        self._write_store([_row()])
        self.assertEqual(1, record.main(['--store', self.store_path, '--quiet',
                                         '--ledger', os.path.join(self.root, 'absent.sqlite')]))

    def test_both_paths_are_filled_from_one_data_root(self):
        root = os.path.realpath(self.root)
        store, ledger = record._resolve(argparse.Namespace(data=root, store=None, ledger=None))
        self.assertEqual(os.path.join(root, record.INCREMENTS_DIR, record.RESULTS_NAME), store)
        self.assertEqual(os.path.join(root, 'corpus', 'ledger.sqlite'), ledger)

    def test_an_explicit_path_is_not_overridden_by_the_data_root(self):
        parsed = argparse.Namespace(data=self.root, store=self.store_path, ledger=self.ledger_path)
        self.assertEqual((self.store_path, self.ledger_path), record._resolve(parsed))

    def test_a_run_over_a_store_of_skips_reports_and_succeeds(self):
        self._write_store([_row(state='orig-changed', changed=None)])
        lines = []
        stats = self._record()
        record.print_summary(stats, report=lines.append)
        self.assertIn('pairs in the store: 1', lines)
        self.assertTrue(any(record.SKIP_ORIG_CHANGED in line for line in lines))
