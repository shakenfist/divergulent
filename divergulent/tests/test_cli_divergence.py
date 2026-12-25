import contextlib
import io
import json
import os
import shutil
import tempfile
from unittest import mock

import testtools

from divergulent import cli
from divergulent import debversion
from divergulent.dep3 import PatchClass
from divergulent.inventory import InstalledPackage
from divergulent.sources.debian_patches import (
    DivergenceState, DivergenceSummary, PackagePatches, PatchDetail, PatchSeriesShape)


def _pkg(binary, source, source_version, arch='amd64'):
    return InstalledPackage(
        binary_name=binary,
        binary_version=debversion.parse('1-1'),
        source_name=source,
        source_version=debversion.parse(source_version),
        architecture=arch)


def _sum(name, version, total, state=DivergenceState.PATCHED, shape=PatchSeriesShape.UNKNOWN):
    return DivergenceSummary(name, version, '3.0 (quilt)', total, state, shape)


class FakeSource:
    def __init__(self, by_name):
        self.by_name = by_name
        self.calls = []

    def summary(self, name, version):
        self.calls.append(name)
        return self.by_name[name]


class GatherTestCase(testtools.TestCase):

    def test_dedups_by_source(self):
        packages = [
            _pkg('libc6', 'glibc', '2.36-9'),
            _pkg('libc-bin', 'glibc', '2.36-9'),
            _pkg('bash', 'bash', '5.2-1'),
        ]
        source = FakeSource({
            'glibc': _sum('glibc', '2.36-9', 3),
            'bash': _sum('bash', '5.2-1', 0, DivergenceState.CLEAN),
        })
        results = cli._gather_divergence(source, packages)
        self.assertEqual(2, len(results))
        self.assertEqual(['bash', 'glibc'], sorted(source.calls))

    def test_limit_caps_sources(self):
        packages = [_pkg('a', 'a', '1-1'), _pkg('b', 'b', '1-1'), _pkg('c', 'c', '1-1')]
        source = FakeSource({n: _sum(n, '1-1', 0, DivergenceState.CLEAN) for n in 'abc'})
        cli._gather_divergence(source, packages, limit=2)
        self.assertEqual(2, len(source.calls))


class SelectTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.results = [
            _sum('few', '1', 2),
            _sum('many', '1', 5),
            _sum('clean', '1', 0, DivergenceState.CLEAN),
        ]

    def test_default_only_carrying_ranked(self):
        selected = cli._select_divergence(self.results, show_all=False)
        self.assertEqual(['many', 'few'], [r.source_package for r in selected])

    def test_all_includes_clean(self):
        selected = cli._select_divergence(self.results, show_all=True)
        self.assertIn('clean', [r.source_package for r in selected])


class DivergenceCommandTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.packages = [_pkg('bash', 'bash', '5.2-1'), _pkg('libc6', 'glibc', '2.36-9')]
        self.source = FakeSource({
            'bash': _sum('bash', '5.2-1', 2),
            'glibc': _sum('glibc', '2.36-9', 0, DivergenceState.CLEAN),
        })

    def _run(self, argv):
        out = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=self.source), \
                contextlib.redirect_stdout(out):
            rc = cli.main(argv)
        return rc, out.getvalue()

    def test_json_default_only_carrying(self):
        rc, output = self._run(['divergence', '--json'])
        self.assertEqual(0, rc)
        data = json.loads(output)
        self.assertEqual(1, len(data))
        self.assertEqual('bash', data[0]['source'])
        self.assertEqual(2, data[0]['total'])

    def test_all_table_includes_clean(self):
        rc, output = self._run(['divergence', '--all'])
        self.assertEqual(0, rc)
        self.assertIn('bash', output)
        self.assertIn('glibc', output)


class DivergenceShapeTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cache_dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'DIVERGULENT_CACHE_DIR': cache_dir})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, argv, shapes):
        packages = [_pkg(name, name, '1-1') for name in shapes]
        source = FakeSource({name: _sum(name, '1-1', 1, shape=shape) for name, shape in shapes.items()})
        out = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=packages), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=source), \
                contextlib.redirect_stdout(out):
            self.assertEqual(0, cli.main(argv))
        return out.getvalue()

    def test_json_carries_every_shape(self):
        shapes = {'pkg%d' % i: shape for i, shape in enumerate(PatchSeriesShape)}
        data = json.loads(self._run(['divergence', '--json'], shapes))
        self.assertEqual(
            {name: shape.value for name, shape in shapes.items()},
            {row['source']: row['shape'] for row in data})

    def test_blob_rows_are_marked(self):
        for shape in (PatchSeriesShape.SINGLE_BLOB, PatchSeriesShape.CARRIES_BLOB):
            output = self._run(['divergence'], {'anacron': shape})
            self.assertEqual(
                'SOURCE   VERSION  PATCHES  STATE\n'
                'anacron  1-1      1        patched  opaque\n', output)

    def test_no_blob_and_unknown_rows_unchanged(self):
        for shape in (PatchSeriesShape.NO_BLOB, PatchSeriesShape.UNKNOWN):
            output = self._run(['divergence'], {'anacron': shape})
            self.assertEqual(
                'SOURCE   VERSION  PATCHES  STATE\n'
                'anacron  1-1      1        patched\n', output)

    def test_marked_row_leaves_neighbours_unchanged(self):
        output = self._run(['divergence'], {
            'anacron': PatchSeriesShape.SINGLE_BLOB, 'bash': PatchSeriesShape.NO_BLOB})
        self.assertEqual(
            'SOURCE   VERSION  PATCHES  STATE\n'
            'anacron  1-1      1        patched  opaque\n'
            'bash     1-1      1        patched\n', output)


def _pp(name, classes, state=DivergenceState.PATCHED):
    patches = [PatchDetail('p%d.patch' % i, c, None, None, []) for i, c in enumerate(classes)]
    return PackagePatches(name, '1.0-1', '3.0 (quilt)', state, patches)


class FakeApt:
    def __init__(self, by_name, available=True):
        self.by_name = by_name
        self._available = available

    def available(self):
        return self._available

    def details(self, name, version):
        return self.by_name[name]


class DivergenceClassifyTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.packages = [_pkg('bash', 'bash', '5.2-1'), _pkg('libc6', 'glibc', '2.36-9')]
        self.apt = FakeApt({
            'bash': _pp('bash', [PatchClass.DEBIAN_ONLY, PatchClass.DEBIAN_ONLY, PatchClass.UNKNOWN]),
            'glibc': _pp('glibc', [PatchClass.FORWARDED]),
        })

    def test_classify_json_breakdown_and_default_filter(self):
        out = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli.AptSourcePatches', return_value=self.apt), \
                contextlib.redirect_stdout(out):
            rc = cli.main(['divergence', '--classify', '--json'])
        self.assertEqual(0, rc)
        data = json.loads(out.getvalue())
        # glibc has 0 Debian-only patches, so it is filtered out by default.
        self.assertEqual(1, len(data))
        self.assertEqual('bash', data[0]['source'])
        self.assertEqual(2, data[0]['debian_only'])
        self.assertEqual(1, data[0]['unknown'])

    def test_classify_falls_back_when_unavailable(self):
        apt = FakeApt({}, available=False)
        tier1 = FakeSource({
            'bash': _sum('bash', '5.2-1', 2),
            'glibc': _sum('glibc', '2.36-9', 0, DivergenceState.CLEAN),
        })
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli.AptSourcePatches', return_value=apt), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=tier1), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(['divergence', '--classify'])
        self.assertEqual(0, rc)
        self.assertIn('deb-src', err.getvalue())
        # Fell back to the Tier 1 count view (bash carries 2 patches).
        self.assertIn('bash', out.getvalue())

    def test_classify_reports_and_marks_a_blob(self):
        self.apt.by_name['bash'] = PackagePatches(
            'bash', '5.2-1', '3.0 (quilt)', DivergenceState.PATCHED,
            [PatchDetail('debian-changes', PatchClass.DEBIAN_ONLY, None, None, []),
             PatchDetail('fix.patch', PatchClass.DEBIAN_ONLY, None, None, [])])
        for argv in (['divergence', '--classify', '--json'], ['divergence', '--classify']):
            out = io.StringIO()
            with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                    mock.patch('divergulent.cli.AptSourcePatches', return_value=self.apt), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(0, cli.main(argv))
            if '--json' in argv:
                self.assertEqual('carries-blob', json.loads(out.getvalue())[0]['shape'])
            else:
                self.assertIn('patched  opaque', out.getvalue())


class HttpClientFactoryTestCase(testtools.TestCase):

    def test_sources_debian_interval_override(self):
        client = cli._http_client()
        self.assertEqual(cli.SOURCES_DEBIAN_INTERVAL, client._host_intervals['sources.debian.org'])
        # Repology is not overridden; it keeps the conservative default.
        self.assertNotIn('repology.org', client._host_intervals)
