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
from divergulent.sources.repology import StalenessResult, StalenessState


def _pkg(binary, source, source_version, arch='amd64'):
    return InstalledPackage(
        binary_name=binary,
        binary_version=debversion.parse('1-1'),
        source_name=source,
        source_version=debversion.parse(source_version),
        architecture=arch)


def _stale(name, state):
    newest = '2.0' if state == StalenessState.BEHIND else None
    return StalenessResult(name, debversion.parse('1.0-1'), newest, state)


def _sum(name, total, state=DivergenceState.PATCHED, shape=PatchSeriesShape.UNKNOWN):
    return DivergenceSummary(name, '1.0-1', '3.0 (quilt)', total, state, shape)


class FakeRepology:
    def __init__(self, by_name):
        self.by_name = by_name
        self.calls = []

    def staleness(self, name, version):
        self.calls.append(name)
        return self.by_name[name]


class FakePatches:
    def __init__(self, by_name):
        self.by_name = by_name
        self.calls = []

    def summary(self, name, version):
        self.calls.append(name)
        return self.by_name[name]


class GatherTestCase(testtools.TestCase):

    def test_dedups_and_queries_both_axes_once_per_source(self):
        packages = [
            _pkg('libc6', 'glibc', '2.36-9'),
            _pkg('libc-bin', 'glibc', '2.36-9'),
            _pkg('bash', 'bash', '5.2-1'),
        ]
        repology = FakeRepology({
            'glibc': _stale('glibc', StalenessState.BEHIND),
            'bash': _stale('bash', StalenessState.CURRENT),
        })
        patches = FakePatches({
            'glibc': _sum('glibc', 1),
            'bash': _sum('bash', 0, DivergenceState.CLEAN),
        })
        drifts = cli._gather_score(repology, patches, packages)
        self.assertEqual(2, len(drifts))
        self.assertEqual(['bash', 'glibc'], sorted(repology.calls))
        self.assertEqual(['bash', 'glibc'], sorted(patches.calls))

    def test_limit(self):
        packages = [_pkg('a', 'a', '1-1'), _pkg('b', 'b', '1-1'), _pkg('c', 'c', '1-1')]
        repology = FakeRepology({n: _stale(n, StalenessState.CURRENT) for n in 'abc'})
        patches = FakePatches({n: _sum(n, 0, DivergenceState.CLEAN) for n in 'abc'})
        cli._gather_score(repology, patches, packages, limit=2)
        self.assertEqual(2, len(repology.calls))


class SelectTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.drifts = [
            cli.score.combine(_stale('low', StalenessState.BEHIND), _sum('low', 0, DivergenceState.CLEAN)),
            cli.score.combine(_stale('high', StalenessState.BEHIND), _sum('high', 5)),
            cli.score.combine(_stale('clean', StalenessState.CURRENT), _sum('clean', 0, DivergenceState.CLEAN)),
        ]

    def test_default_hides_zero_and_ranks_by_score(self):
        selected = cli._select_score(self.drifts, show_all=False)
        self.assertEqual(['high', 'low'], [d.source_package for d in selected])

    def test_all_includes_zero(self):
        selected = cli._select_score(self.drifts, show_all=True)
        self.assertIn('clean', [d.source_package for d in selected])


class ScoreCommandTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        # Isolate the cache dir so a real stored bundle on the operator's machine
        # is never auto-discovered by cli.main (default args -> default_cache_dir).
        cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cache_dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'DIVERGULENT_CACHE_DIR': cache_dir})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.packages = [_pkg('bash', 'bash', '5.2-1'), _pkg('libc6', 'glibc', '2.36-9')]
        self.repology = FakeRepology({
            'bash': _stale('bash', StalenessState.BEHIND),
            'glibc': _stale('glibc', StalenessState.CURRENT),
        })
        self.patches = FakePatches({
            'bash': _sum('bash', 2),
            'glibc': _sum('glibc', 0, DivergenceState.CLEAN),
        })

    def _run(self, argv):
        out = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli._repology', return_value=self.repology), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=self.patches), \
                contextlib.redirect_stdout(out):
            rc = cli.main(argv)
        return rc, out.getvalue()

    def test_json_default_hides_clean(self):
        rc, output = self._run(['score', '--json'])
        self.assertEqual(0, rc)
        data = json.loads(output)
        self.assertEqual(1, len(data))
        self.assertEqual('bash', data[0]['source'])
        # behind (W_BEHIND) + 2 carried patches (2 * W_PATCH)
        self.assertEqual(cli.score.W_BEHIND + 2 * cli.score.W_PATCH, data[0]['score'])
        self.assertEqual(2, data[0]['total_patches'])

    def test_all_table_includes_clean(self):
        rc, output = self._run(['score', '--all'])
        self.assertEqual(0, rc)
        self.assertIn('bash', output)
        self.assertIn('glibc', output)

    def _run_shape(self, argv, shape):
        self.packages = [_pkg('bash', 'bash', '5.2-1')]
        self.patches.by_name['bash'] = _sum('bash', 1, shape=shape)
        rc, output = self._run(argv)
        self.assertEqual(0, rc)
        return output

    def test_json_carries_every_shape(self):
        for shape in PatchSeriesShape:
            data = json.loads(self._run_shape(['score', '--json'], shape))
            self.assertEqual(shape.value, data[0]['shape'])

    def test_blob_rows_are_marked(self):
        for shape in (PatchSeriesShape.SINGLE_BLOB, PatchSeriesShape.CARRIES_BLOB):
            self.assertEqual(
                'SOURCE  VERSION  STALENESS  NEWEST  PATCHES  SCORE\n'
                'bash    1.0-1    behind     2.0     1        3  opaque\n',
                self._run_shape(['score'], shape))

    def test_no_blob_and_unknown_rows_unchanged(self):
        for shape in (PatchSeriesShape.NO_BLOB, PatchSeriesShape.UNKNOWN):
            self.assertEqual(
                'SOURCE  VERSION  STALENESS  NEWEST  PATCHES  SCORE\n'
                'bash    1.0-1    behind     2.0     1        3\n',
                self._run_shape(['score'], shape))

    def _run_capturing_stderr(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli._repology', return_value=self.repology), \
                mock.patch('divergulent.cli.DebianPatchesSource', return_value=self.patches), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cli.main(argv)
        return out.getvalue(), err.getvalue()

    def test_progress_on_stderr_not_stdout(self):
        out, err = self._run_capturing_stderr(['score', '--json'])
        self.assertIn('[2/2]', err)        # progress went to stderr
        self.assertNotIn('[2/2]', out)     # stdout stays clean
        json.loads(out)                    # ...and is still valid JSON

    def test_quiet_suppresses_progress(self):
        _out, err = self._run_capturing_stderr(['score', '--quiet'])
        self.assertNotIn('[2/2]', err)     # no progress
        self.assertIn('assessed', err)     # but the summary still prints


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


class ScoreClassifyTestCase(testtools.TestCase):

    def setUp(self):
        super().setUp()
        self.packages = [_pkg('bash', 'bash', '5.2-1')]
        self.repology = FakeRepology({'bash': _stale('bash', StalenessState.BEHIND)})
        self.apt = FakeApt({
            'bash': _pp('bash', [PatchClass.DEBIAN_ONLY, PatchClass.DEBIAN_ONLY, PatchClass.UNKNOWN]),
        })

    def test_classify_weights_debian_only(self):
        out = io.StringIO()
        with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                mock.patch('divergulent.cli._repology', return_value=self.repology), \
                mock.patch('divergulent.cli.AptSourcePatches', return_value=self.apt), \
                contextlib.redirect_stdout(out):
            rc = cli.main(['score', '--classify', '--json'])
        self.assertEqual(0, rc)
        data = json.loads(out.getvalue())
        self.assertEqual(1, len(data))
        expected = cli.score.W_BEHIND + 2 * cli.score.W_DEBIAN_ONLY + 1 * cli.score.W_UNKNOWN_PATCH
        self.assertEqual(expected, data[0]['score'])
        self.assertEqual(2, data[0]['debian_only'])

    def test_classify_reports_and_marks_a_blob(self):
        self.apt.by_name['bash'] = PackagePatches(
            'bash', '1.0-1', '3.0 (quilt)', DivergenceState.PATCHED,
            [PatchDetail('debian-changes', PatchClass.DEBIAN_ONLY, None, None, []),
             PatchDetail('fix.patch', PatchClass.DEBIAN_ONLY, None, None, [])])
        for argv in (['score', '--classify', '--json'], ['score', '--classify']):
            out = io.StringIO()
            with mock.patch('divergulent.cli.inventory.list_installed', return_value=self.packages), \
                    mock.patch('divergulent.cli._repology', return_value=self.repology), \
                    mock.patch('divergulent.cli.AptSourcePatches', return_value=self.apt), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(0, cli.main(argv))
            if '--json' in argv:
                self.assertEqual('carries-blob', json.loads(out.getvalue())[0]['shape'])
            else:
                self.assertTrue(out.getvalue().rstrip().endswith('  opaque'))
