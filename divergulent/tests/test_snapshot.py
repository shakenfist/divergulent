"""The snapshot.debian.org adapter, tested entirely offline.

A fake client stands in for HttpClient, and the index responses it returns are
built from the committed anacron upload fixtures: every name, size and SHA-1 in
them is read off the files on disk and cross-checked against the SHA-1 the
archive reported when the capture was taken. So the fake agrees with the real
archive by construction, and a test that passes against it is not passing
against invented data.
"""

import glob
import hashlib
import json
import os
import tempfile

import testtools

from divergulent.sources import snapshot
from divergulent.sources.snapshot import SnapshotFailure, SnapshotSource, UploadFile, UploadFiles


FIXTURE_DIR = os.path.join(os.path.dirname(__file__), 'fixtures', 'uploads', 'anacron')
ORIG = 'anacron_2.3.orig.tar.gz'
FIXTURE_VERSIONS = ['2.3-45', '2.3-46', '2.3-47', '2.3-48', '2.3-49',
                    '2.3-50', '2.3-51', '2.3-52', '2.3-53', '2.3-53.1']


class FakeHttp:
    """The HttpClient surface the adapter uses, answering from a dict.

    Returning None for an unknown key is the real client's behaviour for a 404,
    a 429, a 503 and a timeout alike, which is the case the adapter has to turn
    into a recordable failure.
    """

    def __init__(self, json_by_key=None, bytes_by_url=None):
        self.json_by_key = json_by_key or {}
        self.bytes_by_url = bytes_by_url or {}
        self.json_calls = []
        self.bytes_calls = []

    def get_json(self, url, *, cache_namespace, cache_key, ttl_seconds):
        self.json_calls.append((cache_namespace, cache_key, ttl_seconds, url))
        return self.json_by_key.get(cache_key)

    def get_bytes(self, url):
        self.bytes_calls.append(url)
        return self.bytes_by_url.get(url)


def _fixtures_present():
    return os.path.exists(os.path.join(FIXTURE_DIR, ORIG))


def _fixture_bytes(name):
    with open(os.path.join(FIXTURE_DIR, name), 'rb') as handle:
        return handle.read()


def _provenance(name):
    with open(os.path.join(FIXTURE_DIR, name + '.provenance.json'), 'r', encoding='utf-8') as handle:
        return json.load(handle)


def _upload_file(name):
    """An UploadFile for a fixture, as snapshot's index described that file.

    The SHA-1 is computed from the bytes on disk and asserted equal to the one
    recorded from the archive, so neither a re-captured fixture nor a drifting
    provenance file can leave the fake describing a file that does not exist.
    """
    payload = _fixture_bytes(name)
    digest = hashlib.sha1(payload).hexdigest()
    assert digest == _provenance(name)['origin']['source_file_sha1'], name
    return UploadFile(sha1=digest, size=len(payload), names=(name,))


def _upload_names(version):
    return [ORIG, 'anacron_%s.dsc' % version, 'anacron_%s.debian.tar.xz' % version]


def _srcfiles_response(version):
    """The archive's srcfiles?fileinfo=1 answer for one anacron upload.

    Mirrors the recorded shape: a ``result`` list of bare hashes, a ``fileinfo``
    map from each hash to the LIST of archive locations that hold it, and the
    ``_comment`` key the service adds and that carries nothing.
    """
    files = [_upload_file(name) for name in _upload_names(version)]
    return {
        '_comment': 'foo',
        'package': 'anacron',
        'version': version,
        'result': [{'hash': entry.sha1} for entry in files],
        'fileinfo': {
            entry.sha1: [
                {'archive_name': 'debian', 'first_seen': '20251218T204144Z',
                 'name': entry.name, 'path': '/pool/main/a/anacron', 'size': entry.size},
                {'archive_name': 'debian-debug', 'first_seen': '20251218T205325Z',
                 'name': entry.name, 'path': '/pool/main/a/anacron', 'size': entry.size},
            ]
            for entry in files
        },
    }


def _versions_response(versions):
    return {'_comment': 'foo', 'package': 'anacron',
            'result': [{'version': version} for version in reversed(versions)]}


class ScratchTestCase(testtools.TestCase):
    """A test case that can make a throwaway directory to store files in."""

    def scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name


class FixtureBackedTestCase(ScratchTestCase):
    """Base for the tests that read the upload fixtures.

    The fixture directory is pruned from the sdist, so an sdist-based run has
    nothing to read and skips rather than fails.
    """

    def setUp(self):
        super().setUp()
        if not _fixtures_present():
            self.skipTest('upload fixtures are not shipped in the sdist')


class UrlTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.source = SnapshotSource(FakeHttp())

    def test_versions_url(self):
        self.assertEqual('https://snapshot.debian.org/mr/package/anacron/',
                         self.source.versions_url('anacron'))

    def test_srcfiles_url_asks_for_fileinfo(self):
        self.assertEqual('https://snapshot.debian.org/mr/package/anacron/2.3-46/srcfiles?fileinfo=1',
                         self.source.srcfiles_url('anacron', '2.3-46'))

    def test_srcfiles_url_encodes_an_epoch(self):
        self.assertEqual('https://snapshot.debian.org/mr/package/vim/2%3A9.2.1479-2/srcfiles?fileinfo=1',
                         self.source.srcfiles_url('vim', '2:9.2.1479-2'))

    def test_srcfiles_url_keeps_tilde_and_encodes_plus(self):
        """``~`` is unreserved so it stays; ``+`` is not, and an unencoded one is a space."""
        self.assertEqual('https://snapshot.debian.org/mr/package/foo/1.0%2Bdfsg-1~exp1/srcfiles?fileinfo=1',
                         self.source.srcfiles_url('foo', '1.0+dfsg-1~exp1'))

    def test_file_url_is_the_hash_alone(self):
        self.assertEqual('https://snapshot.debian.org/file/b3ffd675af02882b93f305466fe88eed8c86bf95',
                         self.source.file_url('b3ffd675af02882b93f305466fe88eed8c86bf95'))

    def test_base_override_drops_a_trailing_slash(self):
        source = SnapshotSource(FakeHttp(), base='https://mirror.example/')
        self.assertEqual('https://mirror.example/mr/package/anacron/', source.versions_url('anacron'))


class VersionsTestCase(testtools.TestCase):

    def test_versions_read_in_the_order_given(self):
        http = FakeHttp(json_by_key={'anacron': _versions_response(FIXTURE_VERSIONS)})
        self.assertEqual(list(reversed(FIXTURE_VERSIONS)), SnapshotSource(http).versions('anacron'))

    def test_versions_use_the_long_ttl_and_namespace(self):
        http = FakeHttp(json_by_key={'anacron': _versions_response(FIXTURE_VERSIONS)})
        SnapshotSource(http).versions('anacron')
        namespace, key, ttl, _url = http.json_calls[0]
        self.assertEqual((snapshot.VERSIONS_NAMESPACE, 'anacron', snapshot.VERSIONS_TTL_SECONDS),
                         (namespace, key, ttl))

    def test_unfetchable_version_list_is_a_failure(self):
        result = SnapshotSource(FakeHttp()).versions('anacron')
        self.assertIsInstance(result, SnapshotFailure)
        self.assertEqual(('versions', 'anacron'), (result.operation, result.target))

    def test_malformed_version_list_is_a_failure(self):
        http = FakeHttp(json_by_key={'anacron': {'package': 'anacron', 'result': 'nope'}})
        self.assertIsInstance(SnapshotSource(http).versions('anacron'), SnapshotFailure)

    def test_malformed_entries_are_dropped(self):
        http = FakeHttp(json_by_key={
            'anacron': {'result': [{'version': '2.3-46'}, {'nope': 1}, 'string', {'version': 7}]}})
        self.assertEqual(['2.3-46'], SnapshotSource(http).versions('anacron'))

    def test_no_uploads_is_an_answer_not_a_failure(self):
        http = FakeHttp(json_by_key={'anacron': {'package': 'anacron', 'result': []}})
        self.assertEqual([], SnapshotSource(http).versions('anacron'))


class OrderedVersionsTestCase(testtools.TestCase):

    def test_debian_ordering_not_string_ordering(self):
        """``2.3-53.1`` follows ``2.3-53``, and ``2.3-9`` precedes ``2.3-45``."""
        self.assertEqual(['2.3-9'] + FIXTURE_VERSIONS,
                         snapshot.ordered_versions(list(reversed(FIXTURE_VERSIONS)) + ['2.3-9']))

    def test_epoch_outranks_the_upstream_version(self):
        self.assertEqual(['9.0-1', '1:1.0-1'], snapshot.ordered_versions(['1:1.0-1', '9.0-1']))

    def test_tilde_sorts_before_the_release(self):
        self.assertEqual(['2.3-27~exp1', '2.3-27'], snapshot.ordered_versions(['2.3-27', '2.3-27~exp1']))

    def test_unparseable_version_is_dropped(self):
        self.assertEqual(['1.0-1'], snapshot.ordered_versions(['1.0-1', 'not a version']))


class UploadFilesTestCase(FixtureBackedTestCase):

    def source_for(self, version):
        self.http = FakeHttp(json_by_key={'anacron:%s' % version: _srcfiles_response(version)})
        return SnapshotSource(self.http)

    def test_the_three_files_of_an_upload(self):
        files = self.source_for('2.3-46').upload_files('anacron', '2.3-46')
        self.assertIsInstance(files, UploadFiles)
        self.assertEqual(_upload_names('2.3-46'), [entry.name for entry in files.files])

    def test_every_name_of_a_hash_is_reported_once(self):
        payload = _srcfiles_response('2.3-46')
        sha1 = _upload_file(ORIG).sha1
        recorded = payload['fileinfo'][sha1][0]
        payload['fileinfo'][sha1] = [recorded, dict(recorded, name='anacron_2.3.tar.gz'), recorded]
        source = SnapshotSource(FakeHttp(json_by_key={'anacron:2.3-46': payload}))
        files = source.upload_files('anacron', '2.3-46')
        entry = next(entry for entry in files.files if entry.sha1 == sha1)
        self.assertEqual((ORIG, (ORIG, 'anacron_2.3.tar.gz')), (entry.name, entry.names))

    def test_a_files_kind_is_judged_across_all_its_names(self):
        """A hash the archive lists under a plain name first is still an orig.

        ``ilisp`` is the measured case: its upstream tarball is published both
        as ``...tar.gz`` and ``...orig.tar.gz``, and only the second reads as an
        orig. Judging the first name alone leaves the upload with no orig at
        all.
        """
        payload = _srcfiles_response('2.3-46')
        sha1 = _upload_file(ORIG).sha1
        recorded = payload['fileinfo'][sha1][0]
        payload['fileinfo'][sha1] = [dict(recorded, name='anacron_2.3.tar.gz'), recorded]
        source = SnapshotSource(FakeHttp(json_by_key={'anacron:2.3-46': payload}))
        files = source.upload_files('anacron', '2.3-46')
        entry = next(entry for entry in files.files if entry.sha1 == sha1)
        self.assertEqual('anacron_2.3.tar.gz', entry.name)
        self.assertTrue(entry.is_orig)
        self.assertEqual([entry], list(files.origs))

    def test_declared_sizes_match_the_archive(self):
        """The sizes the brief measured, known before anything is downloaded."""
        files = self.source_for('2.3-46').upload_files('anacron', '2.3-46')
        self.assertEqual({'anacron_2.3.orig.tar.gz': 24085, 'anacron_2.3-46.dsc': 1826,
                          'anacron_2.3-46.debian.tar.xz': 40096},
                         {entry.name: entry.size for entry in files.files})
        self.assertEqual(24085 + 1826 + 40096, files.total_bytes)

    def test_a_file_with_no_name_is_refused(self):
        self.assertRaises(ValueError, UploadFile, sha1='a' * 40, size=1, names=())

    def test_roles_are_read_off_the_names(self):
        files = self.source_for('2.3-46').upload_files('anacron', '2.3-46')
        self.assertEqual('anacron_2.3-46.dsc', files.dsc.name)
        self.assertEqual('anacron_2.3-46.debian.tar.xz', files.debian_tarball.name)
        self.assertEqual([ORIG], [entry.name for entry in files.origs])

    def test_the_debian_tarball_hash_is_the_recorded_one(self):
        files = self.source_for('2.3-46').upload_files('anacron', '2.3-46')
        self.assertEqual('b3ffd675af02882b93f305466fe88eed8c86bf95', files.debian_tarball.sha1)

    def test_every_upload_shares_one_orig_hash(self):
        """One orig serves all ten uploads, so its hash identifies it across them."""
        digests = set()
        for version in FIXTURE_VERSIONS:
            files = self.source_for(version).upload_files('anacron', version)
            digests.update(entry.sha1 for entry in files.origs)
        self.assertEqual({'12d8ae5b19b859931c81c85fa7e07477b78545a0'}, digests)

    def test_srcfiles_use_the_immutable_ttl(self):
        self.source_for('2.3-46').upload_files('anacron', '2.3-46')
        namespace, key, ttl, _url = self.http.json_calls[0]
        self.assertEqual((snapshot.SRCFILES_NAMESPACE, 'anacron:2.3-46', snapshot.SRCFILES_TTL_SECONDS),
                         (namespace, key, ttl))


class UploadFilesFailureTestCase(testtools.TestCase):

    def result_for(self, payload):
        http = FakeHttp(json_by_key={'anacron:2.3-46': payload} if payload is not None else {})
        result = SnapshotSource(http).upload_files('anacron', '2.3-46')
        self.assertIsInstance(result, SnapshotFailure)
        self.assertEqual(('srcfiles', 'anacron 2.3-46'), (result.operation, result.target))
        return result

    def test_unfetchable_file_list_is_a_failure(self):
        self.result_for(None)

    def test_missing_fileinfo_section_is_a_failure(self):
        self.result_for({'result': [{'hash': 'a' * 40}]})

    def test_a_hash_with_no_location_is_a_failure(self):
        """A file whose name is unknown cannot be unpacked, so the upload is unusable."""
        result = self.result_for({'result': [{'hash': 'a' * 40}], 'fileinfo': {'a' * 40: []}})
        self.assertIn('a' * 40, result.detail)

    def test_a_location_without_a_name_is_a_failure(self):
        self.result_for({'result': [{'hash': 'a' * 40}],
                         'fileinfo': {'a' * 40: [{'size': 10}]}})

    def test_a_location_without_a_size_is_a_failure(self):
        self.result_for({'result': [{'hash': 'a' * 40}],
                         'fileinfo': {'a' * 40: [{'name': 'x.dsc', 'size': '10'}]}})

    def test_a_malformed_result_entry_is_a_failure(self):
        self.result_for({'result': ['a' * 40], 'fileinfo': {}})

    def test_a_hash_that_is_not_a_sha1_is_a_failure(self):
        bad = '../../../x'
        self.result_for({'result': [{'hash': bad}],
                         'fileinfo': {bad: [{'name': 'x.dsc', 'size': 10}]}})


class FetchFileTestCase(FixtureBackedTestCase):

    def setUp(self):
        super().setUp()
        self.name = 'anacron_2.3-46.debian.tar.xz'
        self.payload = _fixture_bytes(self.name)
        self.file = _upload_file(self.name)
        self.url = 'https://snapshot.debian.org/file/' + self.file.sha1
        self.dest = os.path.join(self.scratch(), 'store', self.name)

    def client(self, payload=None):
        return FakeHttp(bytes_by_url={self.url: self.payload if payload is None else payload})

    def test_fetches_and_stores_the_file(self):
        http = self.client()
        self.assertEqual(self.dest, SnapshotSource(http).fetch_file(self.file, self.dest))
        self.assertEqual([self.url], http.bytes_calls)
        with open(self.dest, 'rb') as handle:
            self.assertEqual(self.payload, handle.read())

    def test_leaves_no_temporary_files_behind(self):
        SnapshotSource(self.client()).fetch_file(self.file, self.dest)
        self.assertEqual([self.dest], sorted(glob.glob(os.path.join(os.path.dirname(self.dest), '*'))))

    def test_a_file_already_stored_costs_no_request(self):
        """Snapshot's content is immutable, so a byte-correct file is the file."""
        SnapshotSource(self.client()).fetch_file(self.file, self.dest)
        http = self.client()
        self.assertEqual(self.dest, SnapshotSource(http).fetch_file(self.file, self.dest))
        self.assertEqual([], http.bytes_calls)

    def test_a_wrong_file_at_the_path_is_replaced(self):
        os.makedirs(os.path.dirname(self.dest), exist_ok=True)
        with open(self.dest, 'wb') as handle:
            handle.write(b'truncated')
        http = self.client()
        self.assertEqual(self.dest, SnapshotSource(http).fetch_file(self.file, self.dest))
        self.assertEqual([self.url], http.bytes_calls)
        with open(self.dest, 'rb') as handle:
            self.assertEqual(self.payload, handle.read())

    def test_an_oversize_file_is_refused_without_a_request(self):
        """The declared size is known a request earlier than the bytes are."""
        http = self.client()
        result = SnapshotSource(http).fetch_file(self.file, self.dest, max_bytes=self.file.size - 1)
        self.assertIsInstance(result, SnapshotFailure)
        self.assertEqual([], http.bytes_calls)
        self.assertFalse(os.path.exists(self.dest))
        self.assertIn(str(self.file.size), result.detail)

    def test_a_file_at_the_limit_is_fetched(self):
        http = self.client()
        self.assertEqual(self.dest, SnapshotSource(http).fetch_file(self.file, self.dest,
                                                                    max_bytes=self.file.size))
        self.assertEqual([self.url], http.bytes_calls)

    def test_a_body_larger_than_declared_is_refused(self):
        """The limit holds against the bytes that arrive, not only the declared size."""
        understated = UploadFile(sha1=self.file.sha1, size=10, names=(self.name,))
        result = SnapshotSource(self.client()).fetch_file(understated, self.dest, max_bytes=100)
        self.assertIsInstance(result, SnapshotFailure)
        self.assertIn('over the 100 byte limit', result.detail)
        self.assertFalse(os.path.exists(self.dest))

    def test_an_unfetchable_file_is_a_failure(self):
        result = SnapshotSource(FakeHttp()).fetch_file(self.file, self.dest)
        self.assertIsInstance(result, SnapshotFailure)
        self.assertEqual(('file', self.name), (result.operation, result.target))
        self.assertFalse(os.path.exists(self.dest))

    def test_an_empty_body_is_a_failure_not_an_empty_file(self):
        """A zero-length body is a bad read, never a file that happens to be empty."""
        result = SnapshotSource(self.client(payload=b'')).fetch_file(self.file, self.dest)
        self.assertIsInstance(result, SnapshotFailure)
        self.assertFalse(os.path.exists(self.dest))

    def test_a_body_that_hashes_wrong_never_reaches_the_disk(self):
        result = SnapshotSource(self.client(payload=self.payload[:-1])).fetch_file(self.file, self.dest)
        self.assertIsInstance(result, SnapshotFailure)
        self.assertIn('does not match', result.detail)
        self.assertFalse(os.path.exists(self.dest))


class DscTestCase(FixtureBackedTestCase):

    def test_checksums_name_every_file_of_the_upload(self):
        checksums = snapshot.read_dsc_checksums(os.path.join(FIXTURE_DIR, 'anacron_2.3-46.dsc'))
        self.assertEqual({ORIG, 'anacron_2.3-46.debian.tar.xz'}, set(checksums))

    def test_the_orig_checksum_is_the_same_in_every_upload(self):
        """The maintainer's own checksum agrees that one orig serves all ten."""
        digests = {snapshot.read_dsc_checksums(
            os.path.join(FIXTURE_DIR, 'anacron_%s.dsc' % version))[ORIG]['sha256'] for version in FIXTURE_VERSIONS}
        self.assertEqual(1, len(digests))

    def test_the_checksum_describes_the_fixture_on_disk(self):
        checksums = snapshot.read_dsc_checksums(os.path.join(FIXTURE_DIR, 'anacron_2.3-46.dsc'))
        self.assertEqual(hashlib.sha256(_fixture_bytes(ORIG)).hexdigest(), checksums[ORIG]['sha256'])

    def test_a_dsc_without_any_checksum_field_reads_as_unknown(self):
        """Not as an empty upload: two of those would compare equal to each other."""
        path = os.path.join(self.scratch(), 'bare.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 3.0 (quilt)\nSource: anacron\n')
        self.assertIsNone(snapshot.read_dsc_checksums(path))

    def test_the_legacy_files_field_is_read_when_it_is_the_only_one(self):
        path = os.path.join(self.scratch(), 'legacy.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 1.0\nSource: anacron\nFiles:\n %s 12 anacron_2.3.orig.tar.gz\n' % ('d' * 32))
        self.assertEqual({'anacron_2.3.orig.tar.gz': {'md5sum': 'd' * 32}}, snapshot.read_dsc_checksums(path))

    def test_every_checksum_field_is_read_rather_than_only_the_strongest(self):
        """A caller comparing two uploads needs an algorithm both of them have."""
        path = os.path.join(self.scratch(), 'both.dsc')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('Format: 3.0 (quilt)\nSource: anacron\n'
                         'Files:\n %s 12 anacron_2.3.orig.tar.gz\n'
                         'Checksums-Sha1:\n %s 12 anacron_2.3.orig.tar.gz\n'
                         'Checksums-Sha256:\n %s 12 anacron_2.3.orig.tar.gz\n' % ('d' * 32, 'f' * 40, 'e' * 64))
        self.assertEqual({'anacron_2.3.orig.tar.gz': {'md5sum': 'd' * 32, 'sha1': 'f' * 40, 'sha256': 'e' * 64}},
                         snapshot.read_dsc_checksums(path))


class OrigNameTestCase(testtools.TestCase):

    def test_plain_and_component_tarballs_are_origs(self):
        self.assertTrue(snapshot.is_orig_name('anacron_2.3.orig.tar.gz'))
        self.assertTrue(snapshot.is_orig_name('foo_1.0.orig-docs.tar.xz'))

    def test_the_packaging_tarball_is_not_an_orig(self):
        self.assertFalse(snapshot.is_orig_name('anacron_2.3-46.debian.tar.xz'))
        self.assertFalse(snapshot.is_orig_name('anacron_2.3-46.dsc'))


class NeverRaisesTestCase(ScratchTestCase):
    """Every operation answers with a failure when the client answers with None.

    This is the whole contract the crawl depends on: a 404, a throttle, a 503
    and a timeout all arrive as None, and each has to become a row.
    """

    def test_all_three_operations_degrade_to_a_failure(self):
        source = SnapshotSource(FakeHttp())
        missing = UploadFile(sha1='a' * 40, size=1826, names=('anacron_2.3-46.dsc',))
        results = [source.versions('anacron'),
                   source.upload_files('anacron', '2.3-46'),
                   source.fetch_file(missing, os.path.join(
                       self.scratch(), 'anacron_2.3-46.dsc'))]
        for result in results:
            self.assertIsInstance(result, SnapshotFailure)
            self.assertTrue(str(result))
