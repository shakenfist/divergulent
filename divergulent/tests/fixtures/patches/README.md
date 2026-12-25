# Patch fixtures

Each `<name>.patch` is a real patch body, stored byte-exact: do not let an
editor normalise whitespace or line endings, because the tests check its SHA-256
and its fingerprint. Its provenance and expected classifier outcomes live in the
sibling `<name>.provenance.json`.

**Bodies here may contain real malicious code**, for example the anacron 2.3-46
`debian-changes` patch, which carries a root backdoor (CVE-2026-159651). They
are inert text already public in the Debian archive. Nothing in the suite
applies, executes or extracts them; they are read as text and classified.

This directory is pruned from the sdist (`MANIFEST.in`), so the bodies are not
published to PyPI; the tests run from a checkout.
