import hashlib
import io
import os
import subprocess
import tarfile
import tempfile

import testtools

from divergulent.dep3 import PatchClass
from divergulent.sources.apt_patches import (AptSourcePatches, _download_source, _source_uris,
                                             deb_src_available, fetch_patch_texts,
                                             fetch_source_details)
from divergulent.sources.debian_patches import DivergenceState


SAMPLE_URIS = (
    "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37.orig.tar.xz' bash_5.2.37.orig.tar.xz 9999 SHA256:a\n"
    "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37-2.debian.tar.xz' "
    "bash_5.2.37-2.debian.tar.xz 50 SHA256:b\n"
    "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37-2.dsc' bash_5.2.37-2.dsc 20 SHA256:c\n"
)


# A --print-uris fixture whose sizes and digests match _BODIES, so the download
# path can be exercised through the verification it now performs.
_BODIES = {
    'bash_5.2.37-2.dsc': b'Format: 3.0 (quilt)\n',
    'bash_5.2.37-2.debian.tar.xz': b'not really xz, but a known body\n',
}
_VERIFIABLE_URIS = ''.join(
    "'http://deb.debian.org/debian/pool/main/b/bash/%s' %s %d SHA256:%s\n"
    % (name, name, len(body), hashlib.sha256(body).hexdigest())
    for name, body in _BODIES.items())


DEBIAN_ONLY = 'Description: distro tweak\nForwarded: not-needed\nOrigin: vendor\n\n--- a/x\n'
FORWARDED = 'Description: upstreamable\nForwarded: https://lists.example/1\n\n--- a/x\n'
BARE = '--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n'


def _add(tar, name, content):
    data = content.encode()
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def _writer(patches, fmt='3.0 (quilt)', with_debian_tar=True, series=None):
    '''Return a fake download() that writes a fixture source package into dest.

    ``patches`` is the ``{name: text}`` written under ``debian/patches/``. By
    default the series file lists exactly those names, one bare name per line.
    Pass ``series`` to write RAW series content instead -- comments, blank
    lines, quilt options, entries naming absent patches -- so the series parser
    itself can be exercised.
    '''
    def download(source_package, version, dest):
        with open(os.path.join(dest, 'pkg.dsc'), 'w') as handle:
            handle.write('Format: %s\n' % fmt)
        if with_debian_tar:
            body = series if series is not None else ''.join(name + '\n' for name in (patches or {}))
            with tarfile.open(os.path.join(dest, 'pkg.debian.tar.xz'), 'w:xz') as tar:
                _add(tar, 'debian/patches/series', body)
                for name, text in (patches or {}).items():
                    _add(tar, 'debian/patches/' + name, text)
        return True
    return download


def _source(download):
    return AptSourcePatches(download=download, available=lambda: True)


class AptSourcePatchesTestCase(testtools.TestCase):

    def test_patched_classifies_each_patch(self):
        patches = {'a.patch': DEBIAN_ONLY, 'b.patch': FORWARDED, 'c.patch': BARE}
        package = _source(_writer(patches)).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, package.state)
        self.assertEqual(3, len(package.patches))
        classes = {p.name: p.patch_class for p in package.patches}
        self.assertEqual(PatchClass.DEBIAN_ONLY, classes['a.patch'])
        self.assertEqual(PatchClass.FORWARDED, classes['b.patch'])
        self.assertEqual(PatchClass.UNKNOWN, classes['c.patch'])

    def test_empty_series_is_clean(self):
        package = _source(_writer({})).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.CLEAN, package.state)

    def test_native_is_native(self):
        package = _source(_writer(None, fmt='3.0 (native)', with_debian_tar=False)).details('foo', '1.2')
        self.assertEqual(DivergenceState.NATIVE, package.state)

    def test_non_quilt_is_unknown(self):
        package = _source(_writer(None, fmt='1.0', with_debian_tar=False)).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.UNKNOWN, package.state)

    def test_download_failure_is_unknown(self):
        package = _source(lambda p, v, d: False).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.UNKNOWN, package.state)

    def test_name(self):
        self.assertEqual('apt-source', AptSourcePatches.name)


class SeriesParsingTestCase(testtools.TestCase):
    """The ``debian/patches/series`` parser -- the tool's front door.

    Every patch divergulent ever classifies arrives through these three
    behaviours: comment and blank lines are skipped, an entry is stripped of
    surrounding whitespace and of any trailing quilt options, and an entry
    naming a patch that is not in the tarball is dropped rather than raising.
    """

    def _texts(self, patches, series):
        source_format, texts = fetch_patch_texts('foo', '1.2-1', download=_writer(patches, series=series))
        self.assertEqual('3.0 (quilt)', source_format)
        return texts

    def test_comment_lines_are_skipped(self):
        texts = self._texts({'a.patch': BARE, 'b.patch': DEBIAN_ONLY},
                            '# a leading comment\na.patch\n# mid-series note\nb.patch\n')
        self.assertEqual({'a.patch': BARE, 'b.patch': DEBIAN_ONLY}, texts)

    def test_blank_lines_are_skipped(self):
        texts = self._texts({'a.patch': BARE, 'b.patch': DEBIAN_ONLY},
                            '\na.patch\n\n   \n\nb.patch\n\n')
        self.assertEqual({'a.patch': BARE, 'b.patch': DEBIAN_ONLY}, texts)

    def test_surrounding_whitespace_is_stripped(self):
        # Leading and trailing whitespace (including a tab) must not become
        # part of the patch name, or the member lookup misses and the patch is
        # silently dropped.
        texts = self._texts({'a.patch': BARE}, '   a.patch\t \n')
        self.assertEqual({'a.patch': BARE}, texts)

    def test_trailing_quilt_options_are_stripped(self):
        # 'a.patch -p1' names the patch 'a.patch'; keeping the option in the
        # name would drop the patch entirely.
        texts = self._texts({'a.patch': BARE, 'b.patch': DEBIAN_ONLY},
                            'a.patch -p1\nb.patch  -p0 -R\n')
        self.assertEqual({'a.patch': BARE, 'b.patch': DEBIAN_ONLY}, texts)

    def test_entry_absent_from_the_tarball_is_dropped(self):
        # A series entry with no corresponding file yields no key -- and does
        # not raise or abort the rest of the series.
        texts = self._texts({'a.patch': BARE}, 'a.patch\nmissing.patch\n')
        self.assertEqual({'a.patch': BARE}, texts)

    def test_series_of_only_comments_is_empty(self):
        self.assertEqual({}, self._texts({}, '# nothing here\n#\n\n'))

    def test_series_of_only_comments_reads_as_clean(self):
        # The empty dict reaches details() as CLEAN, not PATCHED-with-nothing.
        package = _source(_writer({}, series='# nothing here\n\n')).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.CLEAN, package.state)
        self.assertEqual([], package.patches)

    def test_options_and_comments_together_reach_the_classifier(self):
        # End to end: an option-carrying entry still classifies under its bare
        # name once details() has run.
        package = _source(_writer({'a.patch': DEBIAN_ONLY},
                                  series='# quilt series\n\na.patch -p1\n')).details('foo', '1.2-1')
        self.assertEqual(DivergenceState.PATCHED, package.state)
        self.assertEqual(['a.patch'], [p.name for p in package.patches])
        self.assertEqual(PatchClass.DEBIAN_ONLY, package.patches[0].patch_class)


class DownloadTestCase(testtools.TestCase):

    @staticmethod
    def _run(stdout, returncode=0):
        def run(args, cwd=None):
            return subprocess.CompletedProcess(args, returncode, stdout, '')
        return run

    def test_source_uris_picks_dsc_and_debian_tar(self):
        dsc, debian = _source_uris('bash', '5.2.37-2', run=self._run(SAMPLE_URIS))
        self.assertTrue(dsc.url.endswith('.dsc'))
        self.assertIn('.debian.tar.xz', debian.url)

    def test_source_uris_keeps_the_size_and_digest_apt_gave(self):
        # apt has already authenticated the Sources index these come from, and
        # the mirror is plain HTTP, so dropping them was dropping the only
        # integrity data in the exchange.
        dsc, debian = _source_uris('bash', '5.2.37-2', run=self._run(SAMPLE_URIS))
        self.assertEqual(20, dsc.size)
        self.assertEqual('c', dsc.sha256)
        self.assertEqual(50, debian.size)
        self.assertEqual('b', debian.sha256)

    def test_source_uris_tolerates_a_line_without_integrity_data(self):
        line = "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37-2.dsc'\n"
        dsc, _ = _source_uris('bash', '5.2.37-2', run=self._run(line))
        self.assertIsNotNone(dsc)
        self.assertIsNone(dsc.size)
        self.assertIsNone(dsc.sha256)

    def test_source_uris_failure(self):
        self.assertEqual((None, None), _source_uris('bash', '5.2.37-2', run=self._run('', returncode=100)))

    def test_download_fetches_dsc_and_debian_tar_only(self):
        fetched = []

        def fetch(url, dest_path):
            fetched.append(url)
            with open(dest_path, 'wb') as handle:
                handle.write(_BODIES[os.path.basename(url)])

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ok = _download_source('bash', '5.2.37-2', tmp.name, run=self._run(_VERIFIABLE_URIS), fetch=fetch)
        self.assertTrue(ok)
        # The .dsc and .debian.tar.xz are fetched; the large .orig tarball is skipped.
        self.assertEqual(2, len(fetched))
        self.assertFalse(any('.orig.' in url for url in fetched))

    def test_download_refuses_a_substituted_body(self):
        def fetch(url, dest_path):
            with open(dest_path, 'wb') as handle:
                handle.write(_BODIES[os.path.basename(url)] + b'and a backdoor')

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        error = self.assertRaises(
            ValueError, _download_source, 'bash', '5.2.37-2', tmp.name,
            run=self._run(_VERIFIABLE_URIS), fetch=fetch)
        # Size is what a longer body trips first, and it names the file.
        self.assertIn('bash_5.2.37-2.dsc', str(error))

    def test_download_refuses_a_same_length_substitution(self):
        # The interesting case: a body the right length but the wrong content,
        # which only the digest catches.
        def fetch(url, dest_path):
            body = _BODIES[os.path.basename(url)]
            with open(dest_path, 'wb') as handle:
                handle.write(b'X' * len(body))

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        error = self.assertRaises(
            ValueError, _download_source, 'bash', '5.2.37-2', tmp.name,
            run=self._run(_VERIFIABLE_URIS), fetch=fetch)
        self.assertIn('sha256', str(error))

    def test_download_refuses_a_wrong_length_body_with_no_digest(self):
        # Where the size check earns its keep: a mirror or an apt that names a
        # size but no SHA256. With a digest present the digest subsumes it, so
        # this is the only shape that distinguishes the two checks.
        def fetch(url, dest_path):
            with open(dest_path, 'wb') as handle:
                handle.write(b'truncated')

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        line = "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37-2.dsc' bash_5.2.37-2.dsc 4096\n"
        error = self.assertRaises(
            ValueError, _download_source, 'bash', '5.2.37-2', tmp.name,
            run=self._run(line), fetch=fetch)
        self.assertIn('9 bytes, apt said 4096', str(error))

    def test_download_accepts_a_line_without_integrity_data(self):
        # No digest means no verification, not a refusal: that is where every
        # download stood before this check, and an unusual mirror stays usable.
        def fetch(url, dest_path):
            with open(dest_path, 'wb') as handle:
                handle.write(b'whatever')

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        line = "'http://deb.debian.org/debian/pool/main/b/bash/bash_5.2.37-2.dsc'\n"
        self.assertTrue(_download_source('bash', '5.2.37-2', tmp.name,
                                         run=self._run(line), fetch=fetch))


class DebSrcAvailableTestCase(testtools.TestCase):

    @staticmethod
    def _run(returncode, stdout):
        def run(args, cwd=None):
            return subprocess.CompletedProcess(args, returncode, stdout, '')
        return run

    def test_available_when_sources_present(self):
        self.assertTrue(deb_src_available(run=self._run(0, 'Packages\nSources\n')))

    def test_unavailable_when_no_sources(self):
        self.assertFalse(deb_src_available(run=self._run(0, 'Packages\n')))

    def test_unavailable_on_error(self):
        self.assertFalse(deb_src_available(run=self._run(100, '')))


class ChangelogDateTestCase(testtools.TestCase):

    def test_top_entry_date_is_normalised_to_iso(self):
        from divergulent.sources.apt_patches import _changelog_date
        text = (
            'pkg (3-1) unstable; urgency=medium\n\n  * x\n\n'
            ' -- Maint <m@e.org>  Wed, 20 May 2020 21:00:00 +0200\n\n'
            'pkg (2-1) unstable; urgency=low\n\n  * y\n\n'
            ' -- Maint <m@e.org>  Mon, 01 Jan 2018 00:00:00 +0000\n')
        # The FIRST (most recent) trailer wins.
        self.assertEqual('2020-05-20', _changelog_date(text))

    def test_no_trailer_is_none(self):
        from divergulent.sources.apt_patches import _changelog_date
        self.assertIsNone(_changelog_date('pkg (3-1) unstable; urgency=medium\n\n  * x\n'))

    def test_unparseable_date_is_none(self):
        from divergulent.sources.apt_patches import _changelog_date
        self.assertIsNone(_changelog_date(' -- Maint <m@e.org>  not-a-date\n'))


class ReadBinariesTestCase(testtools.TestCase):

    def _dest_with_dsc(self, body):
        import os
        import tempfile
        dest = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(dest, ignore_errors=True))
        if body is not None:
            with open(os.path.join(dest, 'pkg.dsc'), 'w') as handle:
                handle.write(body)
        return dest

    def test_comma_separated_binary_field(self):
        from divergulent.sources.apt_patches import _read_binaries
        dest = self._dest_with_dsc('Format: 3.0 (quilt)\nBinary: openssl, libssl3, libssl-dev\n')
        self.assertEqual(['openssl', 'libssl3', 'libssl-dev'], _read_binaries(dest))

    def test_folded_binary_field_across_lines(self):
        from divergulent.sources.apt_patches import _read_binaries
        # deb822 folds a continuation line (leading whitespace) into the value.
        dest = self._dest_with_dsc(
            'Format: 3.0 (quilt)\nBinary: openssl,\n libssl3,\n libssl-dev\n')
        self.assertEqual(['openssl', 'libssl3', 'libssl-dev'], _read_binaries(dest))

    def test_no_binary_field_is_empty(self):
        from divergulent.sources.apt_patches import _read_binaries
        self.assertEqual([], _read_binaries(self._dest_with_dsc('Format: 3.0 (quilt)\n')))

    def test_no_dsc_is_empty(self):
        from divergulent.sources.apt_patches import _read_binaries
        self.assertEqual([], _read_binaries(self._dest_with_dsc(None)))


CONTROL = (
    'Source: openssl\n'
    'Section: utils\n'
    'Priority: optional\n'
    '\n'
    'Package: libssl3\n'
    'Architecture: any\n'
    'Description: Secure Sockets Layer toolkit - shared libraries\n'
    ' This package is part of the OpenSSL project.\n'
    '\n'
    'Package: openssl\n'
    'Architecture: any\n'
    'Description: Secure Sockets Layer toolkit - cryptographic utility\n'
    ' The long description continues here and must not be captured.\n')


class ControlSynopsisTestCase(testtools.TestCase):

    def test_prefers_the_binary_named_like_the_source(self):
        from divergulent.sources.apt_patches import _control_synopsis
        # The matching stanza wins even though libssl3 comes first.
        self.assertEqual(
            'Secure Sockets Layer toolkit - cryptographic utility',
            _control_synopsis(CONTROL, 'openssl'))

    def test_falls_back_to_the_first_binary_stanza(self):
        from divergulent.sources.apt_patches import _control_synopsis
        # No binary is named like the source (e.g. src:expat -> libexpat1).
        self.assertEqual(
            'Secure Sockets Layer toolkit - shared libraries',
            _control_synopsis(CONTROL, 'openssl-source'))

    def test_only_the_synopsis_line_is_kept(self):
        from divergulent.sources.apt_patches import _control_synopsis
        self.assertNotIn('must not be captured', _control_synopsis(CONTROL, 'openssl'))

    def test_source_only_control_is_none(self):
        from divergulent.sources.apt_patches import _control_synopsis
        self.assertIsNone(_control_synopsis('Source: foo\nSection: utils\n', 'foo'))

    def test_blank_description_is_skipped(self):
        from divergulent.sources.apt_patches import _control_synopsis
        text = 'Package: foo\nDescription:\n\nPackage: bar\nDescription: a real synopsis\n'
        self.assertEqual('a real synopsis', _control_synopsis(text, 'foo'))


class ExtractDescriptionTestCase(testtools.TestCase):

    def _dest(self, control=CONTROL, with_debian_tar=True):
        dest = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(dest, ignore_errors=True))
        if with_debian_tar:
            with tarfile.open(os.path.join(dest, 'pkg.debian.tar.xz'), 'w:xz') as tar:
                if control is not None:
                    _add(tar, 'debian/control', control)
        return dest

    def test_reads_the_synopsis_from_the_debian_tar(self):
        from divergulent.sources.apt_patches import _extract_description
        self.assertEqual(
            'Secure Sockets Layer toolkit - cryptographic utility',
            _extract_description(self._dest(), 'openssl'))

    def test_no_control_file_is_none(self):
        from divergulent.sources.apt_patches import _extract_description
        self.assertIsNone(_extract_description(self._dest(control=None), 'openssl'))

    def test_no_debian_tar_is_none(self):
        from divergulent.sources.apt_patches import _extract_description
        self.assertIsNone(_extract_description(self._dest(with_debian_tar=False), 'openssl'))


class VerificationOnTheClientPathTestCase(testtools.TestCase):
    """A refused download is UNKNOWN to the client, never a traceback.

    A whole-machine ``--classify`` run walks every installed source package, so
    a single mirror-side mismatch has to degrade to the project's own "we do not
    know" rather than ending the run.
    """

    @staticmethod
    def _run(stdout, returncode=0):
        def run(args, cwd=None):
            return subprocess.CompletedProcess(args, returncode, stdout, '')
        return run

    def test_the_corpus_path_still_raises_so_the_run_records_it(self):
        # corpus.py's _process wraps the fetch and writes 'fetch-error: ...' into
        # packages.jsonl, where the stats line counts it as an acquisition
        # error. That accounting only happens if the mismatch reaches it, so the
        # curation seam must NOT swallow what details() swallows.
        def fetch(url, dest_path):
            with open(dest_path, 'wb') as handle:
                handle.write(b'substituted')

        def download(source_package, version, dest_dir):
            return _download_source(source_package, version, dest_dir,
                                    run=self._run(_VERIFIABLE_URIS), fetch=fetch)

        self.assertRaises(ValueError, fetch_source_details, 'bash', '5.2.37-2', download=download)

    def test_a_mismatched_download_reads_as_unknown(self):
        def fetch(url, dest_path):
            with open(dest_path, 'wb') as handle:
                handle.write(b'substituted')

        def download(source_package, version, dest_dir):
            return _download_source(source_package, version, dest_dir,
                                    run=self._run(_VERIFIABLE_URIS), fetch=fetch)

        package = AptSourcePatches(download=download).details('bash', '5.2.37-2')
        self.assertEqual(DivergenceState.UNKNOWN, package.state)
        self.assertEqual([], package.patches)
