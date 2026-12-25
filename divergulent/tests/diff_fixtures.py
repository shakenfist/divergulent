"""Unified-diff fixture builders shared by the product and tooling test suites.

``test-tooling-separation`` keeps tests of our own machinery apart from tests of what
we ship, so a helper both suites need sits above the two rather than being reached for
across the boundary.
"""


def file_diff(path, body_lines):
    """A one-hunk diff on ``path`` whose hunk body is ``body_lines`` verbatim.

    Each entry already carries its diff prefix (``' '``, ``'+'`` or ``'-'``); the hunk
    header's counts are derived so the fixture is a well-formed unified diff.
    """
    added = sum(1 for line in body_lines if line.startswith('+'))
    removed = sum(1 for line in body_lines if line.startswith('-'))
    context = len(body_lines) - added - removed
    body = ''.join('%s\n' % line for line in body_lines)
    return ('--- a/%s\n+++ b/%s\n@@ -1,%d +1,%d @@\n%s'
            % (path, path, context + removed, context + added, body))
