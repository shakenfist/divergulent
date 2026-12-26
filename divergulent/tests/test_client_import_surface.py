"""What a client command is allowed to import.

``triage.py`` states of itself that no client command imports it -- it shells
out to an LLM backend -- and ``risk.py`` says the same of the whole of
``classify/``. The client CLI does legitimately import one piece of
``classify/``: ``classification_bundle``, to read published verdicts. That
import reached ``risk`` (for the ledger's risk levels) and ``risk`` imported
``triage`` at module level, so the invariant was false while reading as true.

The check runs in a subprocess because an import surface is a property of a
fresh interpreter: by the time this test module is collected, the whole test
suite's imports are already in ``sys.modules``.
"""
import subprocess
import sys

import testtools


# Imported by nothing on the client path. triage reaches a subprocess backend;
# flask serves the review UI; anthropic and sigstore are optional extras a base
# install does not have.
_FORBIDDEN = ('divergulent.classify.triage', 'divergulent.classify.triage_driver',
              'divergulent.classify.review_web', 'flask', 'anthropic', 'sigstore')


class ClientImportSurfaceTestCase(testtools.TestCase):

    def _modules_after_importing(self, module):
        script = (
            'import sys\n'
            'import %s\n'
            'print("\\n".join(sorted(sys.modules)))\n' % module)
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        return set(result.stdout.split())

    def test_the_client_cli_does_not_import_the_llm_tier(self):
        loaded = self._modules_after_importing('divergulent.cli')
        for name in _FORBIDDEN:
            self.assertNotIn(name, loaded)

    def test_the_client_cli_does_reach_the_bundle_reader(self):
        # The guard above is only meaningful while the import it guards exists:
        # if classification_bundle stopped being imported, every assertion would
        # pass for the wrong reason.
        loaded = self._modules_after_importing('divergulent.cli')
        self.assertIn('divergulent.classify.classification_bundle', loaded)
        self.assertIn('divergulent.classify.risk', loaded)
