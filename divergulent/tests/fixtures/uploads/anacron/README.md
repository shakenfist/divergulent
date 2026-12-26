# Upload fixtures: anacron

The source files of ten consecutive Debian uploads of anacron, 2.3-45 to
2.3-53.1: each upload's `.dsc` and `debian.tar.xz`, plus the one orig tarball
they all share. They are stored byte-exact, because `dpkg-source` checks each
file against the checksums in the `.dsc`. Each file's provenance and SHA-256
live in the sibling `<filename>.provenance.json`.

**These archives contain real malicious code.** `2.3-46` adds a root backdoor
(CVE-2026-159651) to the source, the uploads after it up to `2.3-53` still carry
it, and `2.3-53.1` is Debian's revert. All of it is inert text already public in
the Debian archive. Tests may unpack these archives, but nothing may build or
run what is in them.

This directory is pruned from the sdist (`MANIFEST.in`), so the archives are not
published to PyPI; the tests run from a checkout.
