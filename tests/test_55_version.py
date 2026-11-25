"""The engine states one version: declared, printed, dated and cited alike.

- Declared. Seven places carry it: `pyproject.toml` (the reference),
  `uv.lock`, `CITATION.cff`, `codemeta.json`, `scripts/__init__.py`,
  `pyproject.example.toml` and `mwi/__init__.py`. Nothing generates one from
  another, so they drift the day someone edits one. The test fails on that
  day and names the file to fix.
- Printed. `mywi.py --version` reports it without loading the CLI; only the
  exact token is answered, wherever it sits on the line.
- Dated. The changelog keeps `[Unreleased]` on top and dates the section of
  the declared version, the only one of that version, right under it.
- Cited. `CITATION.cff` and `codemeta.json` carry that date and the same DOI;
  `codemeta.json` points at the archive of that version.

Files are read as text, with anchored regular expressions and `json`: no
`tomllib` (the support floor is Python 3.10) and no PyYAML (not a declared
dependency), as in `tests/test_01_installation.py`.

The test process must never import `settings`, directly or through `mwi.cli`,
`mwi.core`, `mwi.controller` or `mwi.model`: this file has to stay runnable
where no `settings.py` exists. Only child processes run `mywi.py`.
"""

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# `name` then `version` on two consecutive lines: the [project] table of both
# pyproject files, and the project's own [[package]] entry in uv.lock.
PACKAGE_VERSION_RE = re.compile(
    r'^name = "mywebintelligence"\nversion = "([^"\n]+)"$', re.MULTILINE)
# Top-level key only: `cff-version` does not start its line with `version`.
CFF_VERSION_RE = re.compile(r'^version: "?([^"\s]+)"?$', re.MULTILINE)
CFF_RELEASE_DATE_RE = re.compile(
    r'^date-released: "?(\d{4}-\d{2}-\d{2})"?$', re.MULTILINE)
# Top-level key only: the DOI of the cited article is indented.
CFF_DOI_RE = re.compile(r'^doi: "?([^"\s]+)"?$', re.MULTILINE)
DUNDER_VERSION_RE = re.compile(r'^__version__ = "([^"\n]+)"$', re.MULTILINE)
# `## [label]`, or `## [label] - YYYY-MM-DD` once the section is released.
CHANGELOG_SECTION_RE = re.compile(
    r'^## \[([^\]\n]+)\](?: - (\d{4}-\d{2}-\d{2}))?$', re.MULTILINE)


def _read(name):
    return (REPO_ROOT / name).read_text(encoding='utf-8')


def _match(name, pattern):
    """The one capture of `pattern` in the file `name`; a miss names the file."""
    found = pattern.findall(_read(name))
    assert len(found) == 1, ("%s: expected one line matching %s, found %d"
                             % (name, pattern.pattern, len(found)))
    return found[0]


def _codemeta(key):
    """One top-level value of codemeta.json; a miss names the file."""
    try:
        data = json.loads(_read('codemeta.json'))
    except ValueError as error:
        raise AssertionError("codemeta.json is not valid JSON: %s" % error)
    assert isinstance(data, dict) and key in data, (
        "codemeta.json has no `%s` key" % key)
    return data[key]


def _declared_version():
    """The reference: the version of the [project] table of pyproject.toml."""
    return _match('pyproject.toml', PACKAGE_VERSION_RE)


def _changelog_sections():
    """Level-2 headings of the changelog, in file order: (label, date or '')."""
    return CHANGELOG_SECTION_RE.findall(_read('CHANGELOG.md'))


def _release_date():
    """The date of the changelog section of the declared version, '' if none."""
    version = _declared_version()
    dates = [date for label, date in _changelog_sections() if label == version]
    return dates[0] if dates else ''


def _run_python(argv, data_dir):
    """Run the interpreter at the repository root, data folder set to `data_dir`.

    `settings.py` reads `MYWI_DATA_DIR`, and importing `mwi.core` creates
    `<data folder>/nltk_data`: a path that still does not exist afterwards
    shows that neither was loaded.
    """
    env = dict(os.environ, MYWI_DATA_DIR=str(data_dir))
    return subprocess.run([sys.executable] + argv, cwd=str(REPO_ROOT), env=env,
                          capture_output=True, text=True)


# Reports the modules loaded once `main()` has answered, even if it exits.
LOADED_MODULES_PROBE = """\
import sys
sys.argv = ['mywi.py', '--version']
import mywi
try:
    code = mywi.main()
finally:
    print('loaded=%s' % sorted(
        name for name in ('mwi.cli', 'mwi.core', 'settings')
        if name in sys.modules))
sys.exit(code)
"""


class TestVersionDeclarations:

    def test_all_declarations_agree(self):
        import mwi

        at_runtime = mwi.__version__
        declared = {
            'pyproject.toml': _declared_version(),
            'uv.lock': _match('uv.lock', PACKAGE_VERSION_RE),
            'CITATION.cff': _match('CITATION.cff', CFF_VERSION_RE),
            'codemeta.json': _codemeta('version'),
            'scripts/__init__.py': _match('scripts/__init__.py',
                                          DUNDER_VERSION_RE),
            'pyproject.example.toml': _match('pyproject.example.toml',
                                             PACKAGE_VERSION_RE),
            'mwi/__init__.py': _match('mwi/__init__.py', DUNDER_VERSION_RE),
        }
        # The literal is what the file states; the attribute is what a run
        # reports. They are the same thing only as long as nothing rebinds it.
        assert at_runtime == declared['mwi/__init__.py']

        reference = declared['pyproject.toml']
        differing = sorted(name for name, value in declared.items()
                           if value != reference)
        assert not differing, (
            "version declarations differ from pyproject.toml (%s): %s"
            % (reference, ", ".join("%s declares %s" % (name, declared[name])
                                    for name in differing)))


class TestVersionOption:
    """`mywi.py --version` answers before the CLI and the settings are loaded.

    Declared in argparse, the option would cost the import of `mwi.cli`, hence
    a `settings.py` and the creation of the data folder, for a question that
    needs neither.
    """

    def test_prints_one_line_and_exits_zero(self, tmp_path):
        data_dir = tmp_path / 'never_created'
        expected = 'mywebintelligence %s\n' % _declared_version()

        # Alone, first, last and in between (a driver may always append
        # `--db`): the token is answered wherever it sits.
        db = ['--db', str(tmp_path / 'absent.db')]
        for line in (['--version'],
                     ['--version'] + db,
                     ['land', 'list', '--version'],
                     ['land', 'list', '--version'] + db):
            proc = _run_python(['mywi.py'] + line, data_dir)

            assert proc.returncode == 0, (line, proc.stderr)
            assert proc.stdout == expected, line
            assert not data_dir.exists(), line

    def test_a_near_miss_is_not_answered(self, tmp_path):
        """`--versions`, `--version=1` and `-V`, three examples of a near miss.

        They are left to the CLI. What the CLI answers needs a `settings.py`
        and is pinned in `tests/test_45_exit_code.py`. Only a non-zero exit
        and the absence of the version line are checked here: where no
        `settings.py` exists the import of the CLI fails, which is enough to
        show that nothing answered ahead of it.
        """
        for token in ('--versions', '--version=1', '-V'):
            proc = _run_python(
                ['mywi.py', 'land', 'list', token,
                 '--db', str(tmp_path / 'absent.db')],
                tmp_path / 'data')

            assert proc.returncode != 0, token
            assert 'mywebintelligence' not in proc.stdout, token

    def test_loads_neither_the_cli_nor_settings(self, tmp_path):
        proc = _run_python(['-c', LOADED_MODULES_PROBE],
                           tmp_path / 'never_created')

        assert proc.stdout.splitlines()[-1:] == ['loaded=[]'], proc.stderr
        assert proc.returncode == 0, proc.stderr


class TestReleaseNotes:

    def test_changelog_dates_the_declared_version(self):
        text = _read('CHANGELOG.md')
        sections = _changelog_sections()
        version = _declared_version()

        headings = re.findall(r'^## .*$', text, re.MULTILINE)
        assert len(headings) == len(sections), (
            "CHANGELOG.md has a level-2 heading that is neither `## [label]` "
            "nor `## [label] - YYYY-MM-DD`: %s" % headings)
        assert sections[:1] == [('Unreleased', '')], (
            "CHANGELOG.md must open on an undated `## [Unreleased]` section")
        assert [label for label, _ in sections].count(version) <= 1, (
            "CHANGELOG.md has more than one `## [%s]` section" % version)
        date = _release_date()
        assert date, (
            "CHANGELOG.md has no `## [%s] - YYYY-MM-DD` section" % version)
        # The declared version is the latest release: its section comes right
        # under [Unreleased], and it holds the entries of that release.
        assert sections[1][0] == version, (
            "CHANGELOG.md: expected `## [%s]` right under [Unreleased], "
            "found `## [%s]`" % (version, sections[1][0]))
        body = text.split('## [%s] - %s\n' % (version, date), 1)[1]
        body = re.split(r'^## ', body, maxsplit=1, flags=re.MULTILINE)[0]
        assert re.search(r'^### ', body, re.MULTILINE), (
            "CHANGELOG.md: the `## [%s]` section holds no `### ` entry"
            % version)


class TestCitationMetadata:
    """`CITATION.cff` and `codemeta.json` describe the release the changelog dates.

    The date is written when the version is closed, before the archive is
    deposited. If the deposit happens on another day, the three places named
    by `test_release_date_is_shared` move together.
    """

    def test_release_date_is_shared(self):
        dates = {
            'CHANGELOG.md (section of the declared version)': _release_date(),
            'CITATION.cff (date-released)': _match('CITATION.cff',
                                                   CFF_RELEASE_DATE_RE),
            'codemeta.json (datePublished)': _codemeta('datePublished'),
        }

        assert len(set(dates.values())) == 1, (
            "release dates differ: %s"
            % ", ".join("%s is %s" % item for item in sorted(dates.items())))
        shared = dates['CITATION.cff (date-released)']
        try:
            datetime.date.fromisoformat(shared)
        except ValueError:
            raise AssertionError(
                "the shared release date %s is not a calendar date" % shared)

    def test_download_url_targets_the_version_tag(self):
        url = _codemeta('downloadUrl')
        expected = '%s/archive/refs/tags/v%s.zip' % (
            _codemeta('codeRepository'), _declared_version())

        assert url == expected, (
            "codemeta.json downloadUrl is %s, expected %s" % (url, expected))

    def test_codemeta_carries_the_citation_doi(self):
        doi = _match('CITATION.cff', CFF_DOI_RE)
        identifier = _codemeta('identifier')
        entries = identifier if isinstance(identifier, list) else [identifier]

        dois = [entry.get('value') for entry in entries
                if isinstance(entry, dict) and entry.get('propertyID') == 'doi']
        assert doi in dois, (
            "codemeta.json identifier %r does not carry the DOI %s of "
            "CITATION.cff" % (identifier, doi))
