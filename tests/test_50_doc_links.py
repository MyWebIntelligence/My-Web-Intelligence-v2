"""R01 - every relative link in the READMEs must resolve to a versioned file.

The commit `c60246c` (2026-06-24, "drop legacy docs") moved eight user guides
into a hidden directory that `.gitignore` excludes: `git ls-tree -r HEAD docs/`
listed two files while the READMEs pointed at guides nobody cloning the
repository — or downloading the Zenodo archive — could ever open. 13 of 17
relative links were dead. No test covered it.

Scope: the two READMEs only. They are the entry point, the JOSS reviewer's
first read, and the one place where a dead link costs credibility.

Two rules, both of which have bitten this project:

1. the target must exist **by exact name**. APFS is case-insensitive, so a
   `Docs/Guide.md` link resolves happily here and 404s for a reviewer on Linux;
2. no path segment may start with a dot. The `.gitignore` rule is encoded
   statically rather than shelled out to `git check-ignore`, so this test still
   means something inside a Zenodo tarball that has no `.git/` at all.
"""

import os
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
READMES = ['README.md', 'README_fr.md']

# [label](target) — the label may itself contain brackets (badges).
LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
SKIP_PREFIXES = ('http://', 'https://', 'mailto:', '#', 'data:')


def _relative_links(path):
    text = path.read_text(encoding='utf-8')
    for target in LINK_RE.findall(text):
        if target.startswith(SKIP_PREFIXES) or '://' in target:
            continue
        yield target.split('#', 1)[0]


def _cases():
    out = []
    for name in READMES:
        path = REPO_ROOT / name
        if not path.is_file():
            continue
        for target in _relative_links(path):
            if target:
                out.append(pytest.param(name, target,
                                        id="%s::%s" % (name, target)))
    return out


CASES = _cases()


def test_there_is_something_to_check():
    """Guard: a regex that silently matches nothing would make this file green."""
    assert len(CASES) >= 10


@pytest.mark.parametrize('readme,target', CASES)
def test_relative_link_points_at_a_versioned_file(readme, target):
    resolved = (REPO_ROOT / target).resolve()

    parts = Path(target).parts
    hidden = [p for p in parts if p.startswith('.') and p not in ('.', '..')]
    assert not hidden, (
        "%s links to %s, under a dot-directory that .gitignore excludes: a "
        "reader who clones the repo or downloads the Zenodo archive cannot "
        "open it" % (readme, target))

    parent = resolved.parent
    assert parent.is_dir(), "%s links to %s: no such directory" % (readme,
                                                                   target)
    # Exact-name check: APFS is case-insensitive, a Linux reviewer is not.
    assert resolved.name in os.listdir(parent), (
        "%s links to %s, which does not exist under that exact name"
        % (readme, target))


# The subprocess call contract: its heading, and the words a row uses when no
# test guards its rule.
CONTRACT_SECTIONS = {
    'README.md': ('## Subprocess call contract', 'not guarded'),
    'README_fr.md': ("## Contrat d'appel par sous-processus", 'non gardée'),
}
TEST_REF_RE = re.compile(r'tests/([\w/]+\.py)((?:::\w+)+)')


def _cited_tests(rows):
    return {'tests/%s%s' % ref for row in rows for ref in TEST_REF_RE.findall(row)}


def _contract_rows(readme):
    """Rows of the table of the call contract, header and separator left out."""
    heading, _ = CONTRACT_SECTIONS[readme]
    lines = (REPO_ROOT / readme).read_text(encoding='utf-8').splitlines()
    assert heading in lines, '%s has no "%s" section' % (readme, heading)
    rows = []
    for line in lines[lines.index(heading) + 1:]:
        if re.match(r'#{1,2} ', line):
            break
        if line.startswith('|'):
            rows.append(line)
    return rows[2:]


@pytest.mark.parametrize('readme', sorted(CONTRACT_SECTIONS))
def test_call_contract_cites_existing_tests(readme):
    """Each rule of the contract names the test that guards it, or says none does.

    A cited test must exist under that name in that file: a contract that
    points at a test nobody can run guards nothing. The French contract
    cites the same tests as the English one.
    """
    _, unguarded = CONTRACT_SECTIONS[readme]
    rows = _contract_rows(readme)
    assert rows, '%s: the call contract has no table' % readme
    problems = []
    for row in rows:
        refs = TEST_REF_RE.findall(row)
        if not refs and unguarded not in row:
            problems.append('neither a test nor "%s": %s' % (unguarded, row[:60]))
        for path, names in refs:
            source = REPO_ROOT / 'tests' / path
            text = source.read_text(encoding='utf-8') if source.is_file() else ''
            for name in names.strip(':').split('::'):
                if not re.search(r'^\s*(?:class|def)\s+%s\b' % name, text, re.MULTILINE):
                    problems.append('tests/%s has no %s' % (path, name))
    assert not problems, problems
    cited = _cited_tests(rows)
    assert cited, '%s: the call contract cites no test' % readme
    if readme != 'README.md':
        assert cited == _cited_tests(_contract_rows('README.md')), (
            '%s and README.md cite different tests' % readme)
