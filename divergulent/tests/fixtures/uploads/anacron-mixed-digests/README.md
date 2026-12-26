# Upload fixtures: anacron, across the archive's checksum change

The `.dsc` files of two consecutive anacron uploads, `2.3-13.1` and `2.3-13.2`,
whose upstream tarball did not change. They are here for one property: the
older of the two records its checksums in `Files` alone, as an MD5, while the
newer one records a SHA-1 and a SHA-256 as well. A comparison that takes each
upload's strongest checksum compares an MD5 against a SHA-256, finds them
unalike, and reports an upstream release that never happened -- discarding the
packaging-only increment that the pair actually is.

They sit apart from the ten-upload capture in `../anacron/` because the tests
there enumerate that directory by glob and reconstruct every upload they find
in it; these two uploads' tarballs are deliberately not kept, since the pair is
settled from the `.dsc` files alone.

Each file's provenance and SHA-256 live in the sibling
`<filename>.provenance.json`. Both are ordinary signed index files from 2008,
with no executable content. This directory is pruned from the sdist along with
the rest of `fixtures/uploads` (`MANIFEST.in`), so the tests run from a
checkout.
