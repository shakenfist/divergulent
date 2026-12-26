"""How ``review`` treats untrusted or mistyped input, at display and at query time."""

import contextlib
import io
import os
import sqlite3
import tempfile

import testtools

from divergulent.classify import review


class PageSanitisesTestCase(testtools.TestCase):
    """``_page`` must run its text through the terminal guard, both routes.

    The guard itself is tested in test_terminal.py; what matters here is that
    the display path uses it -- $PAGER is the reviewer's own, and with no tty
    _page prints directly.
    """

    def test_page_sanitises_before_printing(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            review._page('x\x1b[2Jy')
        self.assertNotIn('\x1b', buffer.getvalue())
        self.assertIn('<U+001B>', buffer.getvalue())


class FingerprintsForPackageEscapeTestCase(testtools.TestCase):
    """A ``%`` or ``_`` in the reviewer's query matches itself, not everything."""

    def test_wildcards_are_literal(self):
        path = os.path.join(tempfile.mkdtemp(), 'index.sqlite')
        conn = sqlite3.connect(path)
        conn.execute('CREATE TABLE patch (fingerprint TEXT, source_package TEXT)')
        conn.execute("INSERT INTO patch VALUES ('f1', 'llvm-toolchain')")
        conn.commit()
        conn.close()
        self.assertEqual({'f1'}, review.fingerprints_for_package(path, 'llvm'))
        self.assertEqual(set(), review.fingerprints_for_package(path, '%'))
        self.assertEqual(set(), review.fingerprints_for_package(path, 'l_vm'))
