"""Tests for divergulent.classify.fetch -- bounded snapshot downloads.

Offline. The download path is exercised over ``file://`` URLs, which the fetcher
deliberately accepts (an operator's own mirrored export), so the size ceiling and
the scheme refusal are tested without a server or a socket.
"""
import gzip
import os
import tempfile

import testtools

from divergulent.classify import fetch


class SchemeTestCase(testtools.TestCase):

    def _tmpdir(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(tmpdir, ignore_errors=True))
        return tmpdir

    def test_refuses_an_unlisted_scheme(self):
        dest = os.path.join(self._tmpdir(), 'out')
        error = self.assertRaises(
            ValueError, fetch.download, 'ftp://example.invalid/index.tsv', dest,
            max_bytes=1024, timeout=1)
        self.assertIn('scheme', str(error))
        self.assertFalse(os.path.exists(dest))

    def test_accepts_file_urls(self):
        tmpdir = self._tmpdir()
        source = os.path.join(tmpdir, 'index.tsv')
        with open(source, 'w', encoding='utf-8') as handle:
            handle.write('42\tcurl\tdone\n')
        dest = os.path.join(tmpdir, 'out')
        written = fetch.download('file://' + source, dest, max_bytes=1024, timeout=5)
        self.assertEqual(13, written)
        with open(dest, encoding='utf-8') as handle:
            self.assertEqual('42\tcurl\tdone\n', handle.read())


class CeilingTestCase(testtools.TestCase):

    def _tmpdir(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(tmpdir, ignore_errors=True))
        return tmpdir

    def test_refuses_a_body_past_the_ceiling(self):
        tmpdir = self._tmpdir()
        source = os.path.join(tmpdir, 'big')
        with open(source, 'wb') as handle:
            handle.write(b'x' * 4096)
        dest = os.path.join(tmpdir, 'out')
        error = self.assertRaises(
            ValueError, fetch.download, 'file://' + source, dest, max_bytes=1024, timeout=5)
        self.assertIn('ceiling', str(error))
        # The partial write is removed: a truncated snapshot would parse.
        self.assertFalse(os.path.exists(dest))

    def test_accepts_a_body_at_the_ceiling(self):
        tmpdir = self._tmpdir()
        source = os.path.join(tmpdir, 'exact')
        with open(source, 'wb') as handle:
            handle.write(b'x' * 1024)
        dest = os.path.join(tmpdir, 'out')
        self.assertEqual(1024, fetch.download('file://' + source, dest, max_bytes=1024, timeout=5))


class ReadMaybeGzipTestCase(testtools.TestCase):

    def _tmpdir(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(tmpdir, ignore_errors=True))
        return tmpdir

    def _refusal(self, path, *, max_bytes):
        """The refusal message, failing the test if the read returned instead.

        Deliberately not ``assertRaises``: with the ceiling removed the call
        returns the WHOLE decompressed payload, and assertRaises puts the
        returned value in its failure detail -- megabytes of it, which breaks the
        subunit stream and loses the test result altogether rather than reporting
        a failure. So the payload is reduced to its length before anything is
        reported.
        """
        try:
            result = fetch.read_maybe_gzip(path, max_bytes=max_bytes)
        except ValueError as error:
            return str(error)
        self.fail('read_maybe_gzip returned %d characters instead of refusing' % len(result))

    def test_reads_plain_text(self):
        path = os.path.join(self._tmpdir(), 'plain.tsv')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('42\tcurl\tdone\n')
        self.assertEqual('42\tcurl\tdone\n', fetch.read_maybe_gzip(path, max_bytes=1024))

    def test_reads_gzipped_text(self):
        path = os.path.join(self._tmpdir(), 'index.tsv.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(b'42\tcurl\tdone\n')
        self.assertEqual('42\tcurl\tdone\n', fetch.read_maybe_gzip(path, max_bytes=1024))

    def test_refuses_a_decompression_bomb(self):
        # 8 MB of zeroes compresses to a few KB: the download ceiling would pass
        # it, and only the decompressed ceiling catches it.
        path = os.path.join(self._tmpdir(), 'bomb.tsv.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(b'\0' * (8 * 1024 * 1024))
        self.assertLess(os.path.getsize(path), 64 * 1024)
        self.assertIn('decompresses past', self._refusal(path, max_bytes=1024))

    def test_refuses_an_oversized_plain_file(self):
        path = os.path.join(self._tmpdir(), 'big.tsv')
        with open(path, 'wb') as handle:
            handle.write(b'x' * 4096)
        self.assertRaises(ValueError, fetch.read_maybe_gzip, path, max_bytes=1024)


class WiringTestCase(testtools.TestCase):
    """Each puller's ``_download`` must carry its own ceiling, not merely name one.

    A constant defined and never passed is the failure this guards: the bug being
    fixed was three fetchers that bypassed a limit the project already had.
    """

    def _tmpdir(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(tmpdir, ignore_errors=True))
        return tmpdir

    def test_each_puller_download_enforces_its_ceiling(self):
        from divergulent.classify import bts, popcon, security_tracker

        for module in (bts, popcon, security_tracker):
            tmpdir = self._tmpdir()
            source = os.path.join(tmpdir, 'big')
            with open(source, 'wb') as handle:
                handle.write(b'x' * 4096)
            dest = os.path.join(tmpdir, 'out')
            self.patch(module, 'MAX_SNAPSHOT_BYTES', 1024)
            error = self.assertRaises(
                ValueError, module._download, 'file://' + source, dest)
            self.assertIn('ceiling', str(error), module.__name__)
            self.assertFalse(os.path.exists(dest), module.__name__)

    def test_bts_index_read_enforces_the_decompressed_ceiling(self):
        from divergulent.classify import bts

        path = os.path.join(self._tmpdir(), 'bomb.tsv.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(b'\0' * (8 * 1024 * 1024))
        self.patch(bts, 'MAX_INDEX_BYTES', 1024)
        # Same reason as ReadMaybeGzipTestCase._refusal: never let an unbounded
        # return reach a failure message.
        try:
            result = bts._read_maybe_gzip(path)
        except ValueError:
            return
        self.fail('_read_maybe_gzip returned %d characters instead of refusing' % len(result))


class RedirectSchemeTestCase(testtools.TestCase):
    def test_redirect_to_ftp_is_refused_before_following(self):
        import http.server
        import threading

        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', 'ftp://127.0.0.1:1/x')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Redirect)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, 'out')
            err = self.assertRaises(
                ValueError, fetch.download, 'http://127.0.0.1:%d/' % server.server_port, dest,
                max_bytes=1024, timeout=5)
            self.assertIn('redirected to scheme', str(err))
            self.assertFalse(os.path.exists(dest))
