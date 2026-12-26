import contextlib
import io
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import testtools

from divergulent import bundle
from divergulent import cli
from divergulent import verify
from divergulent.cache import Cache
from divergulent.http import HttpClient
from divergulent.sources.debian_patches import (
    DebianPatchesSource, DivergenceState, DivergenceSummary)


FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'sources-index-sample.txt')


def _entry(repo, version, status, srcname):
    return {'repo': repo, 'version': version, 'status': status, 'srcname': srcname, 'visiblename': srcname}


# One Repology projects page covering the fixture archive's sources.
STALENESS_PAGE = {
    'bash': [_entry('debian_unstable', '5.3', 'newest', 'bash')],
    'hello': [_entry('debian_unstable', '2.12', 'newest', 'hello')],
    'zlib': [_entry('debian_unstable', '1.3', 'newest', 'zlib')],
}

# Patches-API responses keyed by source package name.
PATCHES = {
    'bash': {'format': '3.0 (quilt)', 'patches': ['a.patch', 'b.patch']},
    'hello': {'format': '3.0 (native)', 'patches': []},
    'zlib': {'format': '3.0 (quilt)', 'patches': []},
}


class FakeBuildHttp:
    '''Dispatches Repology projects pages and patches-API lookups by URL.'''

    def __init__(self):
        self.projects_calls = 0

    def get_json(self, url, *, cache_namespace, cache_key, ttl_seconds):
        if '/api/v1/projects/' in url:
            self.projects_calls += 1
            return STALENESS_PAGE if self.projects_calls == 1 else {}
        if '/patches/api/' in url:
            pkg = url.split('/patches/api/', 1)[1].split('/', 1)[0]
            return PATCHES.get(pkg)
        raise AssertionError('unexpected url %s' % url)

    def get_text(self, url, *, cache_namespace, cache_key, ttl_seconds):  # pragma: no cover - summary only
        raise AssertionError('summary() must not fetch patch bodies')


def _build(http, workers=1):
    return cli.build_bundle(
        http, [FIXTURE], release='trixie', repology_repo='debian_unstable', arch='amd64',
        generated_at='2026-06-17T00:00:00+00:00', workers=workers)


class BuildBundleTestCase(testtools.TestCase):

    def test_assembles_staleness_and_divergence(self):
        result = _build(FakeBuildHttp())

        self.assertEqual('trixie', result.release)
        self.assertEqual('debian_unstable', result.repology_repo)
        self.assertEqual({'arch': 'amd64', 'release': 'trixie'}, result.built_on)
        self.assertEqual('2026-06-17T00:00:00+00:00', result.generated_at)

        self.assertEqual({'bash': '5.3', 'hello': '2.12', 'zlib': '1.3'}, result.staleness)

        # Divergence keys on the newest version per source from the fixture.
        self.assertEqual(
            {'version': '5.2.15-3', 'format': '3.0 (quilt)', 'total': 2, 'state': 'patched',
             'shape': 'no-blob'},
            result.divergence['bash'])
        self.assertEqual(
            {'version': '2.10-3', 'format': '3.0 (native)', 'total': 0, 'state': 'native',
             'shape': 'no-blob'},
            result.divergence['hello'])
        # A quilt source with an empty series is CLEAN, not UNKNOWN.
        self.assertEqual('clean', result.divergence['zlib']['state'])
        self.assertEqual('1:1.2.13.dfsg-1', result.divergence['zlib']['version'])

    def test_concurrent_and_serial_agree(self):
        self.assertEqual(_build(FakeBuildHttp(), workers=1), _build(FakeBuildHttp(), workers=4))


class _BlobBuildHttp(FakeBuildHttp):
    """FakeBuildHttp, but bash's whole Debian delta is one generated patch."""

    def get_json(self, url, **kwargs):
        if '/patches/api/bash/' in url:
            return {'format': '3.0 (quilt)', 'patches': ['debian-changes']}
        return super().get_json(url, **kwargs)


class BuildBundleShapeTestCase(testtools.TestCase):
    """Each entry publishes the series shape its summary carried."""

    def test_every_entry_carries_a_shape(self):
        result = _build(FakeBuildHttp())
        for name in ('bash', 'hello', 'zlib'):
            self.assertEqual('no-blob', result.divergence[name]['shape'], name)

    def test_collapsed_series_is_published_as_single_blob(self):
        result = _build(_BlobBuildHttp())
        self.assertEqual('single-blob', result.divergence['bash']['shape'])
        self.assertEqual(1, result.divergence['bash']['total'])

    def test_published_shape_is_the_summarys_own(self):
        result = _build(_BlobBuildHttp())
        summary = DebianPatchesSource(_BlobBuildHttp()).summary('bash', '5.2.15-3')
        self.assertEqual(summary.shape.value, result.divergence['bash']['shape'])


class FakeBytesUrlopen:
    '''A urllib-style urlopen returning recorded bytes by URL, counting calls.'''

    def __init__(self):
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.calls.append(url)
        if '/api/v1/projects/' in url:
            page = STALENESS_PAGE if url.endswith('projects/?inrepo=debian_unstable') else {}
            return _Resp(json.dumps(page).encode('utf-8'))
        if '/patches/api/' in url:
            pkg = url.split('/patches/api/', 1)[1].split('/', 1)[0]
            return _Resp(json.dumps(PATCHES.get(pkg)).encode('utf-8'))
        raise AssertionError('unexpected url %s' % url)


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def read(self, amt=None):
        return self._payload if amt is None else self._payload[:amt]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class BuildBundleRefreshTestCase(testtools.TestCase):
    '''A refresh-mode build re-hits the origins even with a warm cache.'''

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache(Path(tmp.name), clock=lambda: 0.0)

    def _client(self, urlopen, refresh):
        return HttpClient(
            self.cache, urlopen=urlopen, sleep=lambda s: None,
            host_intervals={'sources.debian.org': 0.0}, min_interval=0.0, refresh=refresh)

    def test_refresh_refetches_after_warm_build(self):
        # First build warms the cache.
        warm = FakeBytesUrlopen()
        _build(self._client(warm, refresh=False))
        self.assertNotEqual([], warm.calls)

        # A non-refresh rebuild reuses the cache and touches no network.
        reused = FakeBytesUrlopen()
        _build(self._client(reused, refresh=False))
        self.assertEqual([], reused.calls)

        # A refresh rebuild re-hits the origins despite the warm cache.
        refreshed = FakeBytesUrlopen()
        _build(self._client(refreshed, refresh=True))
        self.assertNotEqual([], refreshed.calls)


def _bundle_bytes(testcase, release='trixie'):
    obj = bundle.Bundle(
        schema=bundle.SCHEMA_VERSION,
        cache_schema=bundle.CACHE_SCHEMA_VERSION,
        generated_at='2026-06-18T00:00:00+00:00',
        release=release,
        repology_repo='debian_unstable',
        built_on={'arch': 'amd64', 'release': release},
        staleness={'bash': '5.3'},
        divergence={'bash': {'version': '5.2-1', 'format': '3.0 (quilt)', 'total': 2, 'state': 'patched'}})
    fd, path = tempfile.mkstemp(suffix='.json.gz')
    os.close(fd)
    testcase.addCleanup(os.unlink, path)
    bundle.write(obj, path)
    with open(path, 'rb') as handle:
        return handle.read()


class FakeDownloadHttp:
    '''get_bytes returns the bundle for the bundle URL and a signature for the
    .sigstore.json URL (or None for either to simulate a missing download).'''

    def __init__(self, data, signature=b'fake-signature'):
        self.data = data
        self.signature = signature
        self.urls = []

    def get_bytes(self, url):
        self.urls.append(url)
        if url.endswith(verify.SIGNATURE_SUFFIX):
            return self.signature
        return self.data


class _StubPatches:
    '''A live divergence source returning a fixed summary per source.'''

    def __init__(self, by_source):
        self.by_source = by_source

    def summary(self, source, version):
        return self.by_source.get(source)


def _agreeing_patches():
    # Matches the _bundle_bytes divergence for bash exactly.
    return _StubPatches({'bash': DivergenceSummary('bash', '5.2-1', '3.0 (quilt)', 2, DivergenceState.PATCHED)})


def _disagreeing_patches():
    return _StubPatches({'bash': DivergenceSummary('bash', '5.2-1', '3.0 (quilt)', 99, DivergenceState.PATCHED)})


class VerifyBeforeDecompressTestCase(testtools.TestCase):
    """`cache pull` and `cache verify` check the signature before parsing.

    bundle.loads gzip-decompresses, and the 64 MB download cap bounds the
    compressed bytes only. The audit raised this against
    `pull-classification`; `cache pull` and `cache verify` had the same order.
    """

    def setUp(self):
        super().setUp()
        self.cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cache_dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'DIVERGULENT_CACHE_DIR': self.cache_dir})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _bomb(self):
        import gzip as _gzip
        data = _gzip.compress(b'\0' * (64 * 1024 * 1024))
        self.assertLess(len(data), 256 * 1024)
        return data

    def _refuse(self, artifact, signature, **kwargs):
        return verify.SignatureResult(verify.SignatureStatus.FAILED, 'not signed by the builder')

    def _spy_loads(self, parsed):
        def loads(raw):
            parsed.append(len(raw))
            raise AssertionError('the bundle was decompressed before its signature was checked')
        return loads

    def test_pull_does_not_parse_a_badly_signed_bundle(self):
        parsed = []
        http = FakeDownloadHttp(self._bomb(), signature=b'{"signature": "forged"}')
        err = io.StringIO()
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.cli._http_client', return_value=http), \
                mock.patch('divergulent.verify.verify_signature', self._refuse), \
                mock.patch.object(bundle, 'loads', self._spy_loads(parsed)), \
                contextlib.redirect_stderr(err):
            rc = cli.main(['cache', 'pull'])
        self.assertEqual(1, rc)
        self.assertEqual([], parsed)
        self.assertIn('verification failed', err.getvalue())

    def test_verify_does_not_parse_a_badly_signed_stored_bundle(self):
        parsed = []
        path = bundle.stored_path(self.cache_dir, 'trixie')
        with open(path, 'wb') as handle:
            handle.write(self._bomb())
        with open(str(path) + verify.SIGNATURE_SUFFIX, 'wb') as handle:
            handle.write(b'{"signature": "forged"}')
        err = io.StringIO()
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.verify.verify_signature', self._refuse), \
                mock.patch.object(bundle, 'loads', self._spy_loads(parsed)), \
                contextlib.redirect_stderr(err):
            rc = cli.main(['cache', 'verify'])
        self.assertEqual(1, rc)
        self.assertEqual([], parsed)
        self.assertIn('failed verification', err.getvalue())


class CachePullTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cache_dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'DIVERGULENT_CACHE_DIR': self.cache_dir})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, argv, http, patches=None):
        patches = patches if patches is not None else _agreeing_patches()
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.cli._http_client', return_value=http), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=patches):
            return cli.main(argv)

    def _stored(self):
        return bundle.stored_path(self.cache_dir, 'trixie')

    def test_pull_verifies_and_stores_bundle_and_signature(self):
        data = _bundle_bytes(self)
        http = FakeDownloadHttp(data)
        # The spot-check agrees and the signature is SKIPPED (no sigstore extra
        # in the test env), so the bundle is trusted and stored.
        rc = self._run(['cache', 'pull', '--cache-url', 'http://example/cache-trixie.json.gz'], http)
        self.assertEqual(0, rc)
        self.assertIn('http://example/cache-trixie.json.gz', http.urls)
        self.assertIn('http://example/cache-trixie.json.gz' + verify.SIGNATURE_SUFFIX, http.urls)
        with open(self._stored(), 'rb') as handle:
            self.assertEqual(data, handle.read())  # stored exactly as downloaded
        # The signature is stored beside the bundle.
        self.assertTrue((self._stored().parent / (self._stored().name + verify.SIGNATURE_SUFFIX)).exists())

    def test_default_url_is_keyed_on_release(self):
        http = FakeDownloadHttp(_bundle_bytes(self))
        self._run(['cache', 'pull'], http)
        # The default URL targets the rolling 'cache' release, keyed on release.
        self.assertIn('/releases/download/cache/cache-trixie.json.gz', http.urls[0])

    def test_spot_check_mismatch_refuses_to_store(self):
        http = FakeDownloadHttp(_bundle_bytes(self))
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b'], http, patches=_disagreeing_patches())
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_insecure_skips_verification(self):
        http = FakeDownloadHttp(_bundle_bytes(self))
        # Even a disagreeing live source is ignored under --insecure.
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--insecure'], http,
            patches=_disagreeing_patches())
        self.assertEqual(0, rc)
        self.assertTrue(self._stored().exists())

    def test_require_signature_fails_without_extra(self):
        http = FakeDownloadHttp(_bundle_bytes(self))
        # sigstore is not installed in the test env, so the signature check is
        # SKIPPED; --require-signature turns that into a refusal.
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--require-signature', '--spot-check', '0'],
            http)
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_wrong_release_is_not_stored(self):
        http = FakeDownloadHttp(_bundle_bytes(self, release='bookworm'))
        rc = self._run(['cache', 'pull', '--cache-url', 'http://example/b'], http)
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_unparseable_download_is_not_stored(self):
        http = FakeDownloadHttp(b'not a gzip bundle')
        rc = self._run(['cache', 'pull', '--cache-url', 'http://example/b'], http)
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_failed_download_returns_error(self):
        http = FakeDownloadHttp(None)
        rc = self._run(['cache', 'pull', '--cache-url', 'http://example/b'], http)
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_keep_existing_succeeds_when_a_usable_bundle_is_stored(self):
        # A first pull stores a good bundle...
        data = _bundle_bytes(self)
        self.assertEqual(0, self._run(['cache', 'pull', '--cache-url', 'http://example/b'],
                                      FakeDownloadHttp(data)))
        # ...then the publish side breaks. --keep-existing rides it out rather than
        # taking down the caller, and leaves the stored bundle untouched.
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--keep-existing'],
            FakeDownloadHttp(None))
        self.assertEqual(0, rc)
        with open(self._stored(), 'rb') as handle:
            self.assertEqual(data, handle.read())

    def test_keep_existing_still_fails_when_nothing_is_stored(self):
        # Opt-in fallback must not paper over a cache that was never fetched at all.
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--keep-existing'],
            FakeDownloadHttp(None))
        self.assertEqual(1, rc)
        self.assertFalse(self._stored().exists())

    def test_keep_existing_does_not_rescue_a_verification_failure(self):
        # The bundle downloads but disagrees with the live source: a trust problem,
        # not a publish-side outage, so it stays fatal even under --keep-existing.
        good = _bundle_bytes(self)
        self.assertEqual(0, self._run(['cache', 'pull', '--cache-url', 'http://example/b'],
                                      FakeDownloadHttp(good)))
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--keep-existing'],
            FakeDownloadHttp(_bundle_bytes(self)), patches=_disagreeing_patches())
        self.assertEqual(1, rc)
        # The exit code is the lesser half: the rejected download must not have
        # disturbed the good bundle already on disk.
        with open(self._stored(), 'rb') as handle:
            self.assertEqual(good, handle.read())

    def test_failed_download_does_not_inspect_the_stored_bundle(self):
        # Without --keep-existing the stored bundle is irrelevant, so it must not
        # be read: parsing the whole-archive bundle for nothing is waste, and a
        # corrupt one would print "could not be read" directly under "could not
        # download", where it reads as if it described the download.
        path = self._stored()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(b'not a gzip bundle')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = self._run(['cache', 'pull', '--cache-url', 'http://example/b'],
                           FakeDownloadHttp(None))
        self.assertEqual(1, rc)
        self.assertIn('could not download', err.getvalue())
        self.assertNotIn('could not be read', err.getvalue())

    def test_keep_existing_ignores_an_unreadable_stored_bundle(self):
        # A corrupt bundle on disk is not something to fall back to.
        path = self._stored()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(b'not a gzip bundle')
        rc = self._run(
            ['cache', 'pull', '--cache-url', 'http://example/b', '--keep-existing'],
            FakeDownloadHttp(None))
        self.assertEqual(1, rc)


class CacheVerifyTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cache_dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'DIVERGULENT_CACHE_DIR': self.cache_dir})
        patcher.start()
        self.addCleanup(patcher.stop)
        # Store a bundle to verify.
        self.path = bundle.stored_path(self.cache_dir, 'trixie')
        with open(self.path, 'wb') as handle:
            handle.write(_bundle_bytes(self))

    def _run(self, argv, patches):
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.cli._http_client', return_value=object()), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=patches):
            return cli.main(argv)

    def test_verify_passes_on_agreeing_data(self):
        self.assertEqual(0, self._run(['cache', 'verify'], _agreeing_patches()))

    def test_verify_fails_on_disagreeing_data(self):
        self.assertEqual(1, self._run(['cache', 'verify'], _disagreeing_patches()))

    def test_verify_missing_bundle(self):
        os.unlink(self.path)
        self.assertEqual(1, self._run(['cache', 'verify'], _agreeing_patches()))
