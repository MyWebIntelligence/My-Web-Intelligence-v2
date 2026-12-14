"""Packaging contract: the build context, the image, the compose files.

Text checks on the files Docker reads, without Docker: neither the CI nor a
sandboxed run reaches a daemon. The build itself is checked on a real image
by `make image-check`.
"""
import fnmatch
import re
import shlex
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = REPO_ROOT / 'Dockerfile'
COMPOSE = REPO_ROOT / 'docker-compose.yml'
ENV_EXAMPLE = REPO_ROOT / '.env.example'
SEARXNG_DIR = REPO_ROOT / 'docker' / 'searxng'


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


def _uncommented(path):
    """Text of a file without its full-line comments."""
    return '\n'.join(line for line in path.read_text(encoding='utf-8').splitlines()
                     if not line.lstrip().startswith('#'))


def _yaml_lists(path):
    """{dotted key: [items]} of the block lists of a YAML file read as text.

    Without PyYAML, which the project does not declare: enough for the
    compose files of this repository (block mappings, lists of scalars,
    comments on their own line). `services.mwi.environment` holds the
    items of that list, quotes removed.
    """
    lists, stack = {}, []
    for raw in path.read_text(encoding='utf-8').splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = len(raw) - len(raw.lstrip(' '))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if stripped.startswith('- '):
            dotted = '.'.join(key for _, key in stack)
            lists.setdefault(dotted, []).append(stripped[2:].strip().strip('"\''))
            continue
        stack.append((indent, stripped.split(':', 1)[0].strip().strip('"\'')))
    return lists


def _env_example_keys():
    """Keys assigned in `.env.example`, in order."""
    keys = []
    for line in ENV_EXAMPLE.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            keys.append(line.split('=', 1)[0].strip())
    return keys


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


class TestComposeEnvironment:
    """What `.env.example` offers reaches the container.

    Its search router section sat under the title "Docker Compose
    Environment Configuration" while the compose relayed none of it.
    """

    SERVICES = ('mwi', 'mwi-run')

    # Read by the compose itself (build arguments, mount source, timezone).
    COMPOSE_ONLY = {
        'TZ', 'HOST_DATA_DIR', 'MYWI_WITH_ML', 'MYWI_WITH_PLAYWRIGHT_BROWSERS',
        'MYWI_UID',
    }

    # Set by the compose to a fixed value; `.env.example` says so.
    FIXED = {'MYWI_DATA_DIR': '/app/data'}

    def test_every_env_example_key_reaches_the_container(self):
        lists = _yaml_lists(COMPOSE)
        text = _uncommented(COMPOSE)
        missing = []
        for key in _env_example_keys():
            if key in self.COMPOSE_ONLY:
                if '${%s' % key not in text:
                    missing.append('%s (not used by the compose)' % key)
                continue
            for service in self.SERVICES:
                items = lists.get('services.%s.environment' % service, [])
                if key in self.FIXED:
                    found = '%s=%s' % (key, self.FIXED[key]) in items
                else:
                    found = any(i.startswith('%s=${%s:-' % (key, key)) for i in items)
                if not found:
                    missing.append('%s (service %s)' % (key, service))
        assert not missing, 'not relayed: %s' % missing

    def test_runtime_uid_is_a_build_argument(self):
        """`.env.example` -> build argument of the compose -> ARG of the image."""
        assert 'MYWI_UID' in _env_example_keys()
        args = _yaml_lists(COMPOSE).get('services.mwi.build.args', [])
        assert any(a.startswith('MYWI_UID=${MYWI_UID:-') for a in args), args
        assert [a for k, a in _instructions() if k == 'ARG'
                and a.split('=', 1)[0] == 'MYWI_UID'], 'no ARG MYWI_UID in the Dockerfile'


class TestSearxngCompose:
    """No key in a tracked file, no instance open to the network."""

    COMPOSE = SEARXNG_DIR / 'docker-compose.yml'
    SETTINGS = SEARXNG_DIR / 'settings.yml'

    def test_no_literal_secret_is_tracked(self):
        """Line numbers only in the message: a failure must not print the key."""
        lines = self.SETTINGS.read_text(encoding='utf-8').splitlines()
        offending = [n for n, line in enumerate(lines, 1)
                     if 'secret_key' in line and not line.lstrip().startswith('#')]
        assert not offending, 'settings.yml carries a secret_key at line(s) %s' % offending

    def test_secret_is_a_required_variable(self):
        """Compose stops with a message when SEARXNG_SECRET is not set."""
        items = _yaml_lists(self.COMPOSE).get('services.searxng.environment', [])
        required = [i for i in items
                    if re.fullmatch(r'SEARXNG_SECRET=\$\{SEARXNG_SECRET:\?[^}]+\}', i)]
        assert required, 'SEARXNG_SECRET is not required with a message: %s' % items

    def test_port_is_published_on_loopback(self):
        ports = _yaml_lists(self.COMPOSE).get('services.searxng.ports', [])
        assert ports, 'no published port'
        assert all(p.startswith('127.0.0.1:') for p in ports), ports


class TestMakefile:
    """The image has a build target and a check target.

    `make image-check` is the opt-in test on a real image: it needs Docker,
    so no pytest marker and no change to the selection of `make test`.
    """

    MAKEFILE = REPO_ROOT / 'Makefile'

    @pytest.mark.parametrize('target', ['image', 'image-check'])
    def test_image_targets_are_defined(self, target):
        text = self.MAKEFILE.read_text(encoding='utf-8')
        assert re.search(r'^%s:' % re.escape(target), text, re.MULTILINE), (
            'no `%s` target' % target)
        phony = re.search(r'^\.PHONY:(.*)$', text, re.MULTILINE)
        assert phony and target in phony.group(1).split(), '%s is not in .PHONY' % target
        # `make help` lists the targets that carry a `## ` description.
        assert re.search(r'^%s:.*?## \S' % re.escape(target), text, re.MULTILINE), (
            '%s has no `## ` description for `make help`' % target)
