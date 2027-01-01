"""Every relative link in the README must resolve to a versioned file.

The README is the entry point and the only document published with the code.

Two rules:

1. the target must exist **by exact name**. APFS is case-insensitive, so a
   `License` link resolves happily on macOS and breaks on Linux;
2. no path segment may start with a dot. The `.gitignore` rule is encoded
   statically rather than shelled out to `git check-ignore`, so this test still
   means something inside a source archive that has no `.git/` at all.
"""

import os
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
README = 'README.md'

# [label](target) — the label may itself contain brackets (badges).
LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
SKIP_PREFIXES = ('http://', 'https://', 'mailto:', '#', 'data:')


def _relative_links(path):
    text = path.read_text(encoding='utf-8')
    for target in LINK_RE.findall(text):
        if target.startswith(SKIP_PREFIXES) or '://' in target:
            continue
        yield target.split('#', 1)[0]


CASES = [pytest.param(target, id=target)
         for target in _relative_links(REPO_ROOT / README) if target]


def test_there_is_something_to_check():
    """Guard: a regex that silently matches nothing would make this file green."""
    assert CASES


@pytest.mark.parametrize('target', CASES)
def test_relative_link_points_at_a_versioned_file(target):
    resolved = (REPO_ROOT / target).resolve()

    parts = Path(target).parts
    hidden = [p for p in parts if p.startswith('.') and p not in ('.', '..')]
    assert not hidden, (
        "%s links to %s, under a dot-directory that .gitignore excludes: a "
        "reader who clones the repository cannot open it" % (README, target))

    parent = resolved.parent
    assert parent.is_dir(), "%s links to %s: no such directory" % (README,
                                                                   target)
    # Exact-name check: APFS is case-insensitive, Linux is not.
    assert resolved.name in os.listdir(parent), (
        "%s links to %s, which does not exist under that exact name"
        % (README, target))


# The subprocess call contract: its heading, and the words a row uses when no
# test guards its rule.
CONTRACT_HEADING = '## Subprocess call contract'
UNGUARDED = 'not guarded'
TEST_REF_RE = re.compile(r'tests/([\w/]+\.py)((?:::\w+)+)')


def _contract_rows():
    """Rows of the table of the call contract, header and separator left out."""
    lines = (REPO_ROOT / README).read_text(encoding='utf-8').splitlines()
    assert CONTRACT_HEADING in lines, '%s has no "%s" section' % (README, CONTRACT_HEADING)
    rows = []
    for line in lines[lines.index(CONTRACT_HEADING) + 1:]:
        if re.match(r'#{1,2} ', line):
            break
        if line.startswith('|'):
            rows.append(line)
    return rows[2:]


def test_call_contract_cites_existing_tests():
    """Each rule of the contract names the test that guards it, or says none does.

    A cited test must exist under that name in that file: a contract that
    points at a test nobody can run guards nothing.
    """
    rows = _contract_rows()
    assert rows, '%s: the call contract has no table' % README
    problems = []
    cited = 0
    for row in rows:
        refs = TEST_REF_RE.findall(row)
        cited += len(refs)
        if not refs and UNGUARDED not in row:
            problems.append('neither a test nor "%s": %s' % (UNGUARDED, row[:60]))
        for path, names in refs:
            source = REPO_ROOT / 'tests' / path
            text = source.read_text(encoding='utf-8') if source.is_file() else ''
            for name in names.strip(':').split('::'):
                if not re.search(r'^\s*(?:class|def)\s+%s\b' % name, text, re.MULTILINE):
                    problems.append('tests/%s has no %s' % (path, name))
    assert not problems, problems
    assert cited, '%s: the call contract cites no test' % README
