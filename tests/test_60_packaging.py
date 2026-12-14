"""Packaging contract: the build context, the image, the compose files.

Text checks on the files Docker reads, without Docker: neither the CI nor a
sandboxed run reaches a daemon. The build itself is checked on a real image
by `make image-check`.
"""
import fnmatch
import re
import shlex
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = REPO_ROOT / 'Dockerfile'


def _rules(path):
    """Effective lines of an ignore file: neither blank nor comment."""
    return [line.strip() for line in path.read_text(encoding='utf-8').splitlines()
            if line.strip() and not line.strip().startswith('#')]


def _excluded(rules, name):
    """Whether the top-level entry `name` stays out of the build context.

    As Docker reads `.dockerignore`: the last rule that matches decides, a
    `!` rule readmits, and `**/` also matches at the root.
    """
    excluded = False
    for rule in rules:
        negated = rule.startswith('!')
        pattern = rule[1:] if negated else rule
        if pattern.startswith('**/'):
            pattern = pattern[3:]
        if fnmatch.fnmatchcase(name, pattern.rstrip('/')):
            excluded = not negated
    return excluded


def _instructions(path=DOCKERFILE):
    """(KEYWORD, arguments) of each Dockerfile instruction, in order.

    Continuation lines are joined; comment lines are dropped, inside a
    continuation as well.
    """
    instructions, current = [], ''
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        current = (current + ' ' + line) if current else line
        if current.endswith('\\'):
            current = current[:-1].rstrip()
            continue
        keyword, _, arguments = current.partition(' ')
        instructions.append((keyword.upper(), arguments.strip()))
        current = ''
    return instructions


def _env_vars(instructions):
    """Variables set by the ENV instructions, the last value winning."""
    values = {}
    for keyword, arguments in instructions:
        if keyword != 'ENV':
            continue
        tokens = shlex.split(arguments)
        if tokens and '=' not in tokens[0]:  # legacy form: ENV KEY value
            values[tokens[0]] = ' '.join(tokens[1:])
            continue
        for token in tokens:
            key, _, value = token.partition('=')
            values[key] = value
    return values


def _last_user(instructions):
    """Index of the last USER instruction, or None."""
    users = [i for i, (keyword, _) in enumerate(instructions) if keyword == 'USER']
    return users[-1] if users else None


class TestBuildContext:
    """The context holds the code and nothing of the machine.

    `COPY . .` copied whatever the allow-by-default `.dockerignore` let
    through: `settings.py`, `.env` and every local folder of the working
    tree. Deny by default, then readmit the runtime entries by name.
    """

    IGNORE = REPO_ROOT / '.dockerignore'

    RUNTIME = {
        'mywi.py', 'mwi', 'migrations', 'scripts', 'install_playwright.py',
        'settings-example.py', 'pyproject.toml', 'uv.lock', '.python-version',
    }

    # Local by nature, present or not in this tree.
    LOCAL = (
        'settings.py', '.env', 'data', '.git', 'objectif.md', 'todo.md',
        'memory.md',
    )

    # Excluded again inside the readmitted folders.
    CACHES = ('**/__pycache__', '**/*.pyc', '**/.DS_Store', '**/*.db*', '**/.env*')

    def _readmitted(self):
        return [rule[1:] for rule in _rules(self.IGNORE) if rule.startswith('!')]

    def test_context_is_denied_by_default(self):
        rules = _rules(self.IGNORE)
        assert rules and rules[0] == '*', (
            'the first rule must be `*` (deny by default), found %r'
            % (rules[0] if rules else None))

    def test_only_runtime_files_are_readmitted(self):
        assert set(self._readmitted()) == self.RUNTIME
        rules = _rules(self.IGNORE)
        assert not [n for n in sorted(self.RUNTIME) if _excluded(rules, n)]

    def test_no_local_file_can_enter(self):
        """No local name, and no other entry of this tree, enters the context.

        The entries actually present at the root are checked too: on a
        working tree they include the local folders of each machine, which
        no list here can name in advance.
        """
        rules = _rules(self.IGNORE)
        present = {p.name for p in REPO_ROOT.iterdir()} - self.RUNTIME
        entering = sorted(n for n in set(self.LOCAL) | present if not _excluded(rules, n))
        assert not entering, 'these entries enter the build context: %s' % entering

        last_readmission = max(
            (i for i, rule in enumerate(rules) if rule.startswith('!')), default=-1)
        for cache in self.CACHES:
            assert cache in rules[last_readmission + 1:], (
                '%s must be excluded again after the readmissions' % cache)


class TestDockerfile:
    """The image runs as an account and carries its settings."""

    def test_last_user_is_not_root(self):
        instructions = _instructions()
        last = _last_user(instructions)
        assert last is not None, 'no USER instruction: the container runs as root'
        user = instructions[last][1].split(':')[0]
        assert user not in ('root', '0'), 'the last USER is %r' % user
        after = [arguments for keyword, arguments in instructions[last + 1:]
                 if keyword == 'RUN']
        assert not after, 'RUN after the last USER, as the runtime account: %s' % after

    def test_settings_comes_from_the_template_at_build(self):
        instructions = _instructions()
        copy_all = instructions.index(('COPY', '. .'))
        template = re.compile(
            r'(?:COPY (?:--\S+ )*|RUN cp )settings-example\.py (?:\./|/app/)?settings\.py')
        made = [i for i, (keyword, arguments) in enumerate(instructions)
                if template.fullmatch('%s %s' % (keyword, arguments))]
        assert made, 'no instruction makes settings.py from settings-example.py'
        assert made[-1] > copy_all, 'settings.py must be made after `COPY . .`'

    def test_shared_data_live_outside_root_home(self):
        """NLTK data and browsers are read by the account, not by root alone."""
        instructions = _instructions()
        env = _env_vars(instructions)
        for name in ('NLTK_DATA', 'PLAYWRIGHT_BROWSERS_PATH'):
            assert env.get(name), '%s is not set by ENV' % name
            assert env[name].startswith('/') and not env[name].startswith('/root'), (
                '%s=%r is not a shared absolute path' % (name, env[name]))
        downloads = [call for keyword, arguments in instructions if keyword == 'RUN'
                     for call in re.findall(r'nltk\.download\(([^)]*)\)', arguments)]
        assert downloads, 'the NLTK tokenizers are not downloaded at build'
        targets = {"'$NLTK_DATA'", '"$NLTK_DATA"', "'%s'" % env['NLTK_DATA']}
        dirs = [re.search(r"download_dir\s*=\s*('[^']*'|\"[^\"]*\")", call)
                for call in downloads]
        assert all(d and d.group(1) in targets for d in dirs), (
            'an nltk.download() does not write to NLTK_DATA: %s' % downloads)

    def test_code_stays_owned_by_root(self):
        """The account owns /app/data only: the code is not writable at run time."""
        instructions = _instructions()
        chowns = [c.strip() for keyword, arguments in instructions if keyword == 'RUN'
                  for c in re.findall(r'chown\s+([^&;]*)', arguments)]
        assert chowns, 'no chown: /app/data is not given to the account'
        assert all(c.split()[-1] == '/app/data' and '-R' not in c.split()
                   for c in chowns), 'chown beyond /app/data: %s' % chowns
        assert not [a for k, a in instructions if k in ('COPY', 'ADD') and '--chown' in a]

    def test_chromium_comes_with_its_system_dependencies(self):
        """Under WITH_PLAYWRIGHT_BROWSERS=1, Chromium and its libraries, as root.

        `install_playwright.py` ran `playwright install chromium` without the
        system libraries, which the documentation then had root install by
        `apt-get` inside the container: the runtime account cannot.
        """
        instructions = _instructions()
        installs = [i for i, (keyword, arguments) in enumerate(instructions)
                    if keyword == 'RUN'
                    and 'playwright install --with-deps chromium' in arguments]
        assert installs, 'no `playwright install --with-deps chromium` in a RUN'
        keyword, arguments = instructions[installs[-1]]
        assert re.search(r'"\$WITH_PLAYWRIGHT_BROWSERS" = "1"', arguments), arguments
        last = _last_user(instructions)
        assert last is not None and installs[-1] < last, 'Chromium must install before USER'
        assert not [a for _, a in instructions if 'install_playwright.py' in a]
