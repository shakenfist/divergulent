"""Tests for tools/increments/crawl.py -- the snapshot increment crawl.

All offline. A fake client answers from a synthetic archive whose index
responses are built from the bytes of the uploads themselves, so every name,
size and SHA-1 the fake reports is the one the adapter will verify the body
against; a test that passes against it is not passing against invented data.
The measurement is injected, so no test needs ``dpkg-source``, an archive or a
network. ``crawl.py`` is loaded via ``importlib`` since it lives under
``tools/``, not the importable ``divergulent`` package.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile

import fixtures
import testtools

from divergulent import reconstruct
from divergulent.sources import snapshot
from divergulent.sources.snapshot import SnapshotSource


_CRAWL_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'tools', 'increments', 'crawl.py')


def _load_crawl():
    """Import ``crawl.py`` via ``importlib`` (it is not part of the package).

    It is registered in ``sys.modules`` before it executes because ``dataclass``
    resolves a class's annotations through the module it was defined in, which
    an unregistered module does not have.
    """
    spec = importlib.util.spec_from_file_location('increments_crawl', _CRAWL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


crawl = _load_crawl()

_ORIG_SHA256 = 'a' * 64
_MOVED_ORIG_SHA256 = 'c' * 64
_DEBIAN_SHA256 = 'b' * 64


class FakeHttp:
    """The HttpClient surface the adapter uses, answering from a dict.

    Returning None for an unknown key is the real client's behaviour for a 404,
    a 429, a 503 and a timeout alike, which is the case the crawl has to turn
    into a recorded row.
    """

    def __init__(self, json_by_key=None, bytes_by_url=None):
        self.json_by_key = json_by_key or {}
        self.bytes_by_url = bytes_by_url or {}
        self.json_calls = []
        self.bytes_calls = []

    def get_json(self, url, *, cache_namespace, cache_key, ttl_seconds):
        self.json_calls.append(cache_key)
        return self.json_by_key.get(cache_key)

    def get_bytes(self, url):
        self.bytes_calls.append(url)
        return self.bytes_by_url.get(url)


class _Archive:
    """Synthetic snapshot uploads, with the index responses derived from their bytes."""

    def __init__(self):
        self.versions = {}
        self.bodies = {}
        self.json_by_key = {}
        self.bytes_by_url = {}

    def add(self, package, version, *, orig_sha256=_ORIG_SHA256, orig_body=b'upstream tarball bytes',
            dsc_body=None):
        upstream = version.split('-')[0]
        bodies = {
            '%s_%s.dsc' % (package, version): dsc_body or _dsc_bytes(package, version, upstream, orig_sha256),
            '%s_%s.debian.tar.xz' % (package, version): b'packaging tarball for %s' % version.encode('ascii'),
            '%s_%s.orig.tar.gz' % (package, upstream): orig_body,
        }
        self.bodies[(package, version)] = bodies
        self.versions.setdefault(package, []).append(version)
        # The archive answers newest first, which is what the adapter reorders.
        self.json_by_key[package] = {
            'package': package,
            'result': [{'version': known} for known in reversed(self.versions[package])]}
        self.json_by_key['%s:%s' % (package, version)] = self._srcfiles(package, version)
        for body in bodies.values():
            self.bytes_by_url[self.file_url(body)] = body
        return self

    def file_url(self, body):
        return '%s/file/%s' % (snapshot.SNAPSHOT_BASE, hashlib.sha1(body).hexdigest())

    def _srcfiles(self, package, version):
        result = []
        fileinfo = {}
        for name, body in self.bodies[(package, version)].items():
            sha1 = hashlib.sha1(body).hexdigest()
            result.append({'hash': sha1})
            fileinfo[sha1] = [{'name': name, 'size': len(body), 'archive_name': 'debian',
                               'path': '/pool/main/%s/%s' % (package[0], package),
                               'first_seen': '20200101T000000Z'}]
        return {'package': package, 'version': version, 'result': result, 'fileinfo': fileinfo}

    def http(self):
        return FakeHttp(self.json_by_key, self.bytes_by_url)


def _dsc_bytes(package, version, upstream, orig_sha256):
    """A ``.dsc`` holding the two checksums the crawl reads out of it."""
    return (
        'Format: 3.0 (quilt)\n'
        'Source: %s\n'
        'Version: %s\n'
        'Checksums-Sha256:\n'
        ' %s 1024 %s_%s.orig.tar.gz\n'
        ' %s 64 %s_%s.debian.tar.xz\n' % (
            package, version, orig_sha256, package, upstream, _DEBIAN_SHA256, package, version)
    ).encode('utf-8')


def _dated_dsc_bytes(package, version, upstream, orig_md5, orig_sha256=None):
    """A ``.dsc`` as the archive recorded it before, or after, stronger checksums arrived.

    An upload old enough has its checksums in ``Files`` alone, as MD5s; a later
    one has both. Which it is here is ``orig_sha256``.
    """
    stronger = ''
    if orig_sha256 is not None:
        stronger = ('Checksums-Sha256:\n'
                    ' %s 1024 %s_%s.orig.tar.gz\n'
                    ' %s 64 %s_%s.debian.tar.xz\n' % (
                        orig_sha256, package, upstream, _DEBIAN_SHA256, package, version))
    return (
        'Format: 1.0\n'
        'Source: %s\n'
        'Version: %s\n'
        '%s'
        'Files:\n'
        ' %s 1024 %s_%s.orig.tar.gz\n'
        ' %s 64 %s_%s.debian.tar.xz\n' % (
            package, version, stronger, orig_md5, package, upstream, 'f' * 32, package, version)
    ).encode('utf-8')


def _delta_stub(calls, outcome=None):
    """A measurement boundary that records its calls instead of unpacking anything."""
    def delta(from_dsc, to_dsc, *, workspace, max_unpack_bytes):
        calls.append((from_dsc, to_dsc))
        return outcome if outcome is not None else reconstruct.TreeDelta(added=3, removed=1)
    return delta


def _rows(work_dir):
    path = os.path.join(work_dir, crawl.RESULTS_NAME)
    if not os.path.exists(path):
        return []
    with open(path, 'r', encoding='utf-8') as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _write_rows(work_dir, rows, trailing=''):
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, crawl.RESULTS_NAME), 'w', encoding='utf-8') as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + '\n')
        handle.write(trailing)


class IntervalTestCase(testtools.TestCase):
    """How the request interval is derived from the budget."""

    def test_budget_of_twelve_hours_yields_the_documented_interval(self):
        # 8,000 uploads is the figure the 154 opaque packages are expected to
        # come to at snapshot's 52-versions-for-anacron scale.
        interval = crawl.request_interval(8000, budget_seconds=12 * 3600)
        self.assertEqual((12 * 3600) / (8000 * 3), interval)
        self.assertEqual(24000, crawl.planned_requests(8000))
        self.assertAlmostEqual(1.8, interval, places=2)

    def test_one_file_worklist_is_bounded_not_slowed_to_the_whole_budget(self):
        # One upload is three requests, and twelve hours divided by three is
        # four hours apart: it is the ceiling that saves a short worklist, and
        # the floor that the result still has to clear.
        interval = crawl.request_interval(1, budget_seconds=12 * 3600)
        self.assertEqual(crawl.MAX_REQUEST_INTERVAL_SECONDS, interval)
        self.assertGreaterEqual(interval, crawl.MIN_REQUEST_INTERVAL_SECONDS)
        self.assertLess(interval, 12 * 3600)

    def test_ceiling_holds_where_the_quotient_passes_it(self):
        # 1,440 uploads is 4,320 requests, which is exactly ten seconds apart;
        # one upload fewer would be slower than that and is held at ten.
        self.assertEqual(10.0, crawl.request_interval(1440, budget_seconds=12 * 3600))
        self.assertEqual(10.0, crawl.request_interval(1439, budget_seconds=12 * 3600))

    def test_floor_holds_for_a_worklist_the_budget_cannot_cover(self):
        self.assertEqual(1.0, crawl.request_interval(100000, budget_seconds=12 * 3600))
        self.assertEqual(1.0, crawl.request_interval(0, budget_seconds=12 * 3600))

    def test_the_interval_is_applied_to_the_snapshot_host(self):
        self.assertEqual('snapshot.debian.org', crawl.SNAPSHOT_HOST)


class WorklistTestCase(testtools.TestCase):
    """Where the worklist comes from."""

    def test_committed_census_yields_the_opaque_packages(self):
        packages, build_date = crawl.read_worklist(crawl.DEFAULT_WORKLIST)
        self.assertEqual(154, len(packages))
        self.assertIn('anacron', packages)
        self.assertEqual('2026-06-21T08:39:27+00:00', build_date)

    def test_a_census_missing_a_population_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'census.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'single_blob': ['alpha'], 'corpus_build_date': '2026-06-21'}, handle)
            self.assertRaises(ValueError, crawl.read_worklist, path)

    def test_a_package_name_that_is_not_a_path_component_is_refused(self):
        for name in ('../..', '/etc', 'a/b', '..'):
            with tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, 'census.json')
                with open(path, 'w', encoding='utf-8') as handle:
                    json.dump({'single_blob': [name], 'contains_blob': [], 'corpus_build_date': '2026-06-21'},
                              handle)
                self.assertRaises(ValueError, crawl.read_worklist, path)


class CrawlTestCase(testtools.TestCase):
    """The crawl itself, over a synthetic archive."""

    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work_dir = os.path.join(directory.name, 'increments')
        self.delta_calls = []

    def _run(self, archive, *, delta=None, **kwargs):
        http = archive.http()
        source = SnapshotSource(http)
        self.intervals = []

        def make_source(interval):
            self.intervals.append(interval)
            return source

        stats = crawl.crawl(
            sorted(archive.versions), self.work_dir, make_source=make_source,
            delta=delta or _delta_stub(self.delta_calls), quiet=True, report=lambda line: None, **kwargs)
        return http, stats

    def test_restart_over_a_half_written_state_fetches_nothing_for_terminal_rows(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2').add('alpha', '1.0-3')
        _write_rows(self.work_dir, [
            {'source_package': 'alpha', 'from_version': '1.0-1', 'to_version': '1.0-2',
             'state': 'delta', 'added': 3, 'removed': 1, 'changed': 4, 'error': None},
            {'source_package': 'alpha', 'from_version': '1.0-2', 'to_version': '1.0-3',
             'state': 'delta', 'added': 0, 'removed': 0, 'changed': 0, 'error': None},
        ], trailing='{"source_package": "alpha", "from_vers')
        before = open(os.path.join(self.work_dir, crawl.RESULTS_NAME), 'rb').read()

        http, stats = self._run(archive)

        self.assertEqual([], http.bytes_calls)
        self.assertEqual(['alpha'], http.json_calls)
        self.assertEqual([], self.delta_calls)
        self.assertEqual(2, stats.pairs)
        self.assertEqual(2, stats.pairs_skipped)
        self.assertEqual(0, stats.bytes_fetched)
        self.assertEqual(before, open(os.path.join(self.work_dir, crawl.RESULTS_NAME), 'rb').read())

    def test_a_transient_failure_row_is_done_again_on_restart(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')
        _write_rows(self.work_dir, [
            {'source_package': 'alpha', 'from_version': '1.0-1', 'to_version': '1.0-2',
             'state': 'error', 'error': 'fetch-failed: file alpha_1.0-2.dsc: could not fetch'},
        ])

        _http, stats = self._run(archive)

        self.assertEqual(0, stats.pairs_skipped)
        self.assertEqual(1, stats.deltas)
        self.assertEqual('delta', _rows(self.work_dir)[-1]['state'])

    def test_a_missing_unpacker_stops_rather_than_failing_every_pair(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2').add('alpha', '1.0-3')

        def delta(from_dsc, to_dsc, *, workspace, max_unpack_bytes):
            # What subprocess raises when the program itself is not on PATH.
            raise FileNotFoundError(2, 'No such file or directory', reconstruct.DPKG_SOURCE)

        self.assertRaises(FileNotFoundError, self._run, archive, delta=delta)

    def test_a_local_read_error_becomes_a_row_and_the_crawl_carries_on(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2').add('alpha', '1.0-3')
        calls = []

        def delta(from_dsc, to_dsc, *, workspace, max_unpack_bytes):
            calls.append(to_dsc)
            if len(calls) == 1:
                raise FileNotFoundError('vanished .dsc')
            return reconstruct.TreeDelta(added=3, removed=1)

        _http, stats = self._run(archive, delta=delta)

        rows = _rows(self.work_dir)
        self.assertEqual(['error', 'delta'], [row['state'] for row in rows])
        self.assertTrue(rows[0]['error'].startswith('local-failed: '), rows[0]['error'])
        self.assertEqual(1, stats.errors)
        self.assertEqual(1, stats.deltas)

    def test_a_local_failure_is_retried_on_the_next_run(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')
        calls = []

        def delta(from_dsc, to_dsc, *, workspace, max_unpack_bytes):
            calls.append(to_dsc)
            if len(calls) == 1:
                raise OSError('no space left on device')
            return reconstruct.TreeDelta(added=3, removed=1)

        self._run(archive, delta=delta)
        self._run(archive, delta=delta)

        self.assertEqual(2, len(calls))
        self.assertEqual('delta', _rows(self.work_dir)[-1]['state'])

    def test_a_failed_fetch_becomes_a_row_with_an_error(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')
        missing = archive.bodies[('alpha', '1.0-2')]['alpha_1.0-2.dsc']
        archive.bytes_by_url.pop(archive.file_url(missing))

        _http, stats = self._run(archive)

        rows = _rows(self.work_dir)
        self.assertEqual(1, len(rows))
        self.assertEqual(('alpha', '1.0-1', '1.0-2'),
                         (rows[0]['source_package'], rows[0]['from_version'], rows[0]['to_version']))
        self.assertEqual('error', rows[0]['state'])
        self.assertTrue(rows[0]['error'].startswith('fetch-failed: '), rows[0]['error'])
        self.assertIsNone(rows[0]['changed'])
        self.assertEqual(1, stats.errors)
        self.assertEqual([], self.delta_calls)

    def test_max_bytes_total_refuses_rather_than_truncating(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')

        http, stats = self._run(archive, max_bytes_total=10)

        self.assertIsNotNone(stats.refused)
        self.assertIn('past the 10 byte limit', stats.refused)
        self.assertEqual([], _rows(self.work_dir))
        self.assertEqual([], http.bytes_calls)
        self.assertEqual(0, stats.bytes_fetched)

    def test_a_moved_orig_is_recorded_with_both_checksums_and_no_count(self):
        archive = _Archive().add('alpha', '1.0-1')
        archive.add('alpha', '1.0-2', orig_sha256=_MOVED_ORIG_SHA256, orig_body=b'a different tarball')

        http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual('orig-changed', row['state'])
        self.assertEqual([['alpha_1.0.orig.tar.gz', _ORIG_SHA256]], row['from_origs'])
        self.assertEqual([['alpha_1.0.orig.tar.gz', _MOVED_ORIG_SHA256]], row['to_origs'])
        self.assertIsNone(row['changed'])
        self.assertEqual(1, stats.orig_changed)
        self.assertEqual([], self.delta_calls)
        # Only the two .dsc files: saying a pair is incomparable costs neither
        # tarball a download.
        self.assertEqual(2, len(http.bytes_calls))

    def test_a_moved_orig_is_recorded_when_only_the_legacy_field_is_there(self):
        """An upload too old for the stronger fields is still told from the next one."""
        archive = _Archive()
        archive.add('alpha', '1.0-1', dsc_body=_dated_dsc_bytes('alpha', '1.0-1', '1.0', 'a' * 32))
        archive.add('alpha', '2.0-1', dsc_body=_dated_dsc_bytes('alpha', '2.0-1', '2.0', 'c' * 32))

        http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual('orig-changed', row['state'])
        self.assertEqual([['alpha_1.0.orig.tar.gz', 'a' * 32]], row['from_origs'])
        self.assertEqual([['alpha_2.0.orig.tar.gz', 'c' * 32]], row['to_origs'])
        self.assertEqual([], self.delta_calls)

    def test_an_unchanged_orig_across_the_checksum_change_is_measured(self):
        """One side records only an MD5 and the other a SHA-256 as well; the tarball is the same."""
        archive = _Archive()
        archive.add('alpha', '1.0-1', dsc_body=_dated_dsc_bytes('alpha', '1.0-1', '1.0', 'a' * 32))
        archive.add('alpha', '1.0-2', dsc_body=_dated_dsc_bytes('alpha', '1.0-2', '1.0', 'a' * 32,
                                                                orig_sha256=_ORIG_SHA256))

        http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual('delta', row['state'])
        self.assertEqual(4, row['changed'])
        self.assertEqual(1, len(self.delta_calls))

    def test_a_file_past_what_one_response_carries_is_refused_terminally(self):
        """Not recorded as a download that failed: a restart would retry it for ever."""
        self.patch(crawl, 'MAX_RESPONSE_BYTES', 10)
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')

        http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual('error', row['state'])
        self.assertTrue(row['error'].startswith('refused: '), row['error'])
        self.assertIn('one response may carry', row['error'])
        self.assertFalse(crawl.is_transient(row['error']))
        self.assertEqual([], http.bytes_calls)
        self.assertEqual([], self.delta_calls)

    def test_a_dsc_with_no_checksums_is_an_error_row_rather_than_a_measurement(self):
        no_checksums = b'Format: 1.0\nSource: alpha\nVersion: 1.0-1\n'
        archive = _Archive()
        archive.add('alpha', '1.0-1', dsc_body=no_checksums)
        archive.add('alpha', '1.0-2', dsc_body=no_checksums)

        http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual('error', row['state'])
        self.assertIn('lists no file checksums', row['error'])
        self.assertIsNone(row['changed'])
        self.assertEqual([], self.delta_calls)

    def test_a_shared_orig_is_fetched_once_and_placed_beside_both_uploads(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')

        http, stats = self._run(archive)

        orig_url = archive.file_url(archive.bodies[('alpha', '1.0-1')]['alpha_1.0.orig.tar.gz'])
        self.assertEqual(1, http.bytes_calls.count(orig_url))
        for version in ('1.0-1', '1.0-2'):
            self.assertTrue(os.path.exists(os.path.join(
                self.work_dir, crawl.STORE_NAME, 'alpha', version, 'alpha_1.0.orig.tar.gz')))
        self.assertEqual(1, stats.deltas)
        self.assertEqual(1, len(self.delta_calls))

    def test_a_measured_pair_records_its_counts(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')

        _http, stats = self._run(
            archive, delta=_delta_stub(self.delta_calls, reconstruct.TreeDelta(added=1688, removed=0)))

        row = _rows(self.work_dir)[0]
        self.assertEqual(('delta', 1688, 0, 1688, 0),
                         (row['state'], row['added'], row['removed'], row['changed'], row['binary_files']))
        self.assertIsNone(row['error'])
        self.assertEqual(1, stats.deltas)

    def test_a_reconstruction_failure_is_recorded_and_not_retried(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')
        failure = reconstruct.ReconstructionFailure('unpack', 'alpha_1.0-2.dsc', 'checksum mismatch')

        self._run(archive, delta=_delta_stub(self.delta_calls, failure))
        first = _rows(self.work_dir)
        self._run(archive, delta=_delta_stub(self.delta_calls, failure))

        self.assertEqual('error', first[0]['state'])
        self.assertTrue(first[0]['error'].startswith('reconstruct-failed: '), first[0]['error'])
        self.assertEqual(first, _rows(self.work_dir))

    def test_a_package_the_archive_will_not_list_leaves_a_row(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')
        archive.json_by_key.pop('alpha')

        _http, stats = self._run(archive)

        row = _rows(self.work_dir)[0]
        self.assertEqual(('alpha', None, None, 'error'),
                         (row['source_package'], row['from_version'], row['to_version'], row['state']))
        self.assertTrue(row['error'].startswith('fetch-failed: versions'), row['error'])
        self.assertEqual(1, stats.errors)

    def test_a_package_with_one_upload_has_no_pair_to_measure(self):
        archive = _Archive().add('alpha', '1.0-1')

        _http, stats = self._run(archive)
        rows = _rows(self.work_dir)
        self._run(archive)

        self.assertEqual('no-pairs', rows[0]['state'])
        self.assertEqual(1, stats.no_pairs)
        self.assertEqual(0, stats.pairs)
        self.assertEqual(rows, _rows(self.work_dir))

    def test_the_download_pass_runs_at_the_interval_the_enumeration_implies(self):
        archive = _Archive().add('alpha', '1.0-1').add('alpha', '1.0-2')

        self._run(archive, budget_seconds=12 * 3600)

        self.assertEqual([crawl.MIN_REQUEST_INTERVAL_SECONDS, crawl.MAX_REQUEST_INTERVAL_SECONDS],
                         self.intervals)


class MainTestCase(testtools.TestCase):
    """The command line, which reports an unusable argument rather than raising."""

    def test_a_missing_worklist_exits_with_a_message(self):
        with tempfile.TemporaryDirectory() as directory:
            work_dir = os.path.join(directory, 'increments')
            self.assertEqual(2, crawl.main(
                ['--work-dir', work_dir, '--worklist', os.path.join(directory, 'absent.json')]))

    def test_a_work_dir_inside_the_checkout_is_refused(self):
        self.assertEqual(2, crawl.main(['--work-dir', os.path.join(crawl.REPO_ROOT, 'increments')]))

    def test_a_budget_of_zero_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(2, crawl.main(
                ['--work-dir', os.path.join(directory, 'increments'), '--budget-hours', '0']))


class PreflightTestCase(testtools.TestCase):
    """The tools the crawl cannot work without are checked before any request."""

    def _without(self, missing):
        real = shutil.which

        def fake(name, *args, **kwargs):
            return None if name == missing else real(name, *args, **kwargs)
        return fake

    def _empty_worklist(self, directory):
        """A census naming no packages, so a crawl that starts reaches no host.

        The point of the guard is that it refuses before the worklist is even
        read. Pointing at an empty one means a regression shows up as a run
        that succeeds, rather than as a test that goes to the network.
        """
        path = os.path.join(directory, 'worklist.json')
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'single_blob': [], 'contains_blob': [],
                       'corpus_build_date': '2026-06-21'}, handle)
        return path

    def _main_without(self, directory, missing):
        self.useFixture(fixtures.MonkeyPatch('shutil.which', self._without(missing)))
        return crawl.main(['--work-dir', os.path.join(directory, 'increments'),
                           '--worklist', self._empty_worklist(directory)])

    def test_a_missing_unpacker_is_refused_before_anything_is_fetched(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(2, self._main_without(directory, reconstruct.DPKG_SOURCE))
            # Refused before the store was even made, so no upload was fetched.
            self.assertFalse(os.path.exists(os.path.join(directory, 'increments', 'files')))

    def test_a_missing_diff_is_refused_too(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(2, self._main_without(directory, reconstruct.DIFF))

    def test_both_tools_present_is_not_refused_here(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(0, crawl.main(
                ['--work-dir', os.path.join(directory, 'increments'),
                 '--worklist', self._empty_worklist(directory)]))


class DeclaredNameTestCase(testtools.TestCase):
    """A hash published under several names is placed under the one the ``.dsc`` declares."""

    VERSIONS = ('5.12.0+cvs.2004.12.26-1', '5.12.0+cvs.2004.12.26-2')
    DECLARED = 'ilisp_5.12.0+cvs.2004.12.26.orig.tar.gz'
    OTHER = 'ilisp_5.12.0+cvs.2004.12.26.tar.gz'

    def _placed(self, names):
        """The files beside each ``.dsc`` when the orig's hash is listed under ``names``, in that order."""
        archive = _Archive()
        for version in self.VERSIONS:
            archive.add('ilisp', version)
        for version in self.VERSIONS:
            fileinfo = archive.json_by_key['ilisp:%s' % version]['fileinfo']
            locations = fileinfo[hashlib.sha1(b'upstream tarball bytes').hexdigest()]
            locations[:] = [dict(locations[0], name=name) for name in names]

        listings = []

        def delta(from_dsc, to_dsc, *, workspace, max_unpack_bytes):
            listings.extend(sorted(os.listdir(os.path.dirname(dsc))) for dsc in (from_dsc, to_dsc))
            return reconstruct.TreeDelta(added=3, removed=1)

        with tempfile.TemporaryDirectory() as work_dir:
            crawl.crawl(['ilisp'], work_dir, make_source=lambda _interval: SnapshotSource(archive.http()),
                        delta=delta, quiet=True, report=lambda _line: None)
        return listings

    def _expected(self, orig_name):
        return [sorted([orig_name, 'ilisp_%s.debian.tar.xz' % version, 'ilisp_%s.dsc' % version])
                for version in self.VERSIONS]

    def test_the_declared_name_wins_over_the_first_listed(self):
        self.assertEqual(self._expected(self.DECLARED), self._placed([self.OTHER, self.DECLARED]))

    def test_the_first_name_is_used_when_none_is_declared(self):
        self.assertEqual(self._expected(self.OTHER), self._placed([self.OTHER, 'ilisp.tar.gz']))


class StorePlacementTestCase(testtools.TestCase):
    """A file already sitting at the upload's path is not trusted on sight."""

    def test_a_stale_file_is_replaced_rather_than_handed_over(self):
        with tempfile.TemporaryDirectory() as directory:
            store = crawl._Store(directory, max_bytes_total=1 << 30, max_file_bytes=1 << 26)
            canonical = os.path.join(directory, 'canonical')
            with open(canonical, 'wb') as handle:
                handle.write(b'the fetched bytes\n')
            placed = os.path.join(directory, 'pkg', '1-1', 'file.tar.gz')
            os.makedirs(os.path.dirname(placed), exist_ok=True)
            with open(placed, 'wb') as handle:
                handle.write(b'half a file')
            self.assertEqual(placed, store._place(canonical, placed))
            with open(placed, 'rb') as handle:
                self.assertEqual(b'the fetched bytes\n', handle.read())

    def test_the_same_file_is_left_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            store = crawl._Store(directory, max_bytes_total=1 << 30, max_file_bytes=1 << 26)
            canonical = os.path.join(directory, 'canonical')
            with open(canonical, 'wb') as handle:
                handle.write(b'body\n')
            placed = os.path.join(directory, 'pkg', '1-1', 'file.tar.gz')
            store._place(canonical, placed)
            before = os.stat(placed).st_ino
            store._place(canonical, placed)
            self.assertEqual(before, os.stat(placed).st_ino)
