import contextlib
import io
import json
from unittest import mock

import testtools

from divergulent import cli
from divergulent import debversion
from divergulent.dep3 import BugRef, PatchClass
from divergulent.inventory import InstalledPackage
from divergulent.sources.debian_patches import (
    SERIES_RENDER_CAP, DivergenceState, DivergenceSummary, PackagePatches, PatchDetail,
    PatchSeriesShape, series_shape)
from divergulent.sources.repology import StalenessResult, StalenessState


def _pkg(binary, source, source_version, arch='amd64'):
    return InstalledPackage(
        binary_name=binary,
        binary_version=debversion.parse('1-1'),
        source_name=source,
        source_version=debversion.parse(source_version),
        architecture=arch)


PACKAGES = [_pkg('bash', 'bash', '5.2-1'), _pkg('libfoo1', 'foo', '3.0-2')]


class FakeRepology:
    def __init__(self, result):
        self.result = result

    def staleness(self, name, version):
        return self.result


class FakePatches:
    def __init__(self, package, api_count=None):
        self.package = package
        self.api_count = api_count

    def details(self, name, version):
        return self.package

    def summary(self, name, version):
        # Mirrors DebianPatchesSource.summary(): the shape sees the API's own count.
        if self.package.state == DivergenceState.UNKNOWN:
            shape = PatchSeriesShape.UNKNOWN
        elif self.package.state == DivergenceState.PATCHED:
            shape = series_shape([p.name for p in self.package.patches], self.api_count)
        else:
            shape = PatchSeriesShape.NO_BLOB
        return DivergenceSummary(
            name, version, self.package.source_format, len(self.package.patches), self.package.state, shape)


class ResolveTestCase(testtools.TestCase):

    def test_resolves_binary_name(self):
        self.assertEqual('bash', cli._resolve_package('bash', PACKAGES)[0])

    def test_resolves_source_name(self):
        # 'foo' is the source of binary 'libfoo1'.
        self.assertEqual('foo', cli._resolve_package('foo', PACKAGES)[0])

    def test_unknown_returns_none(self):
        self.assertIsNone(cli._resolve_package('nope', PACKAGES))


class BugLinkTestCase(testtools.TestCase):

    def test_debian_number_linkified(self):
        self.assertEqual('https://bugs.debian.org/123', cli._bug_link(BugRef('debian', '123')))

    def test_debian_hash_number_linkified(self):
        self.assertEqual('https://bugs.debian.org/123', cli._bug_link(BugRef('debian', '#123')))

    def test_url_passes_through(self):
        self.assertEqual('https://up/9', cli._bug_link(BugRef('upstream', 'https://up/9')))


class ShowCommandTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.staleness = StalenessResult('bash', debversion.parse('5.2-1'), '5.3', StalenessState.BEHIND)
        self.api_count = None
        self.package = PackagePatches(
            'bash', '5.2-1', '3.0 (quilt)', DivergenceState.PATCHED,
            [
                PatchDetail('deb-config.diff', PatchClass.DEBIAN_ONLY, 'configure for Debian', None,
                            [BugRef('debian', '123')]),
                PatchDetail('misc.diff', PatchClass.UNKNOWN, None, None, []),
            ])

    def _run(self, argv):
        out = io.StringIO()
        fake = FakePatches(self.package, self.api_count)
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=PACKAGES), \
                mock.patch('divergulent.cli.RepologySource', return_value=FakeRepology(self.staleness)), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=fake), \
                contextlib.redirect_stdout(out):
            rc = cli.main(argv)
        return rc, out.getvalue()

    def test_not_installed_errors(self):
        err = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=PACKAGES), \
                contextlib.redirect_stderr(err):
            rc = cli.main(['show', 'nope'])
        self.assertEqual(1, rc)
        self.assertIn('not an installed package', err.getvalue())

    def test_text_output_has_bug_link_and_none_declared(self):
        rc, output = self._run(['show', 'bash'])
        self.assertEqual(0, rc)
        self.assertIn('https://bugs.debian.org/123', output)
        self.assertIn('none declared', output)
        self.assertIn('deb-config.diff', output)

    def test_json_output(self):
        rc, output = self._run(['show', 'bash', '--json'])
        self.assertEqual(0, rc)
        data = json.loads(output)
        self.assertEqual('bash', data['source'])
        self.assertEqual(2, len(data['patches']))
        self.assertEqual('https://bugs.debian.org/123', data['patches'][0]['bugs'][0]['url'])
        self.assertEqual(1, data['divergence']['debian_only'])

    def _set_patches(self, *names, state=DivergenceState.PATCHED):
        self.package = PackagePatches(
            'bash', '5.2-1', '3.0 (quilt)', state,
            [PatchDetail(name, PatchClass.UNKNOWN, None, None, []) for name in names])

    def _shape_and_patch_line(self):
        _rc, output = self._run(['show', 'bash', '--json'])
        shape = json.loads(output)['divergence']['shape']
        _rc, text = self._run(['show', 'bash'])
        return shape, [line for line in text.splitlines() if line.startswith('  patches:')][0]

    def test_single_blob_reported_and_marked(self):
        self._set_patches('debian-changes')
        self.assertEqual(
            ('single-blob', '  patches: 1 total (0 Debian-only, 0 forwarded, 1 unknown), opaque'),
            self._shape_and_patch_line())

    def test_carried_blob_reported_and_marked(self):
        self._set_patches('fix.patch', 'debian-changes')
        self.assertEqual(
            ('carries-blob', '  patches: 2 total (0 Debian-only, 0 forwarded, 2 unknown), opaque'),
            self._shape_and_patch_line())

    def test_no_blob_patch_line_unchanged(self):
        self._set_patches('fix.patch')
        self.assertEqual(
            ('no-blob', '  patches: 1 total (0 Debian-only, 0 forwarded, 1 unknown)'),
            self._shape_and_patch_line())

    def test_series_at_render_cap_is_unknown_and_unmarked(self):
        self._set_patches(*['p%d.patch' % i for i in range(SERIES_RENDER_CAP)])
        self.assertEqual(
            ('unknown', '  patches: %d total (0 Debian-only, 0 forwarded, %d unknown)' % (
                SERIES_RENDER_CAP, SERIES_RENDER_CAP)),
            self._shape_and_patch_line())

    def test_series_rendered_short_of_api_count_below_cap_is_unknown(self):
        self._set_patches('a.patch', 'b.patch', 'c.patch', 'd.patch')
        self.api_count = 5
        self.assertEqual(
            ('unknown', '  patches: 4 total (0 Debian-only, 0 forwarded, 4 unknown)'),
            self._shape_and_patch_line())

    def test_unresolved_package_is_unknown(self):
        self._set_patches(state=DivergenceState.UNKNOWN)
        self.assertEqual(
            ('unknown', '  patches: could not assess patches'),
            self._shape_and_patch_line())
