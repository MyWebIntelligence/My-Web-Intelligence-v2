"""Crawl one search query to a target depth (C4d, Y2 to Y9).

`land crawl --query-id N [--max-depth D]` reads the pages of one query only:
its seeds (`expressionquery.depth = 0`) and the pages reached from them along
the stored links of the land, level by level up to D, in one run. The
provenance of a query is the closure of its seeds over `expressionlink`,
smallest depth kept, never deleted. `searchquery.crawl_depth` is written at
launch, `crawled_at` (UTC) at the end, when the queue of the query is empty.
A corpus crawl refreshes the closure of every query already crawled. A page
protected during its fetch keeps its links and media; a page marked before
its first fetch is fetched; links refused towards a removed address are
counted. No network: `fetch_html` serves a fixed graph of pages.
"""
import asyncio
import datetime
import os
import re
import sys
import time

import pytest


HOST = "https://qc.example"

# name -> names of the pages it links to, in its body text.
GRAPH = {
    'a1': ('a2', 's'),
    'a2': ('a3',),
    'a3': ('a4',),
    'a4': (),
    'b1': ('b2', 's'),
    'b2': (),
    's': ('s1',),
    's1': (),
}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _url(name):
    return "%s/%s" % (HOST, name)


def _name(url):
    return str(url).rstrip('/').rsplit('/', 1)[-1]


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _html(name, links=(), image=None):
    """A French page long enough to be kept, citing `links` in its body."""
    cited = ''.join(
        '<p>Le paragraphe %d de la page %s cite <a href="%s">la page %s</a>'
        ' au fil du texte.</p>' % (i, name, url, i)
        for i, url in enumerate(links))
    picture = ('<p><img src="%s" alt="photo"> Une image dans le texte.</p>'
               % image if image else '')
    return (
        '<!DOCTYPE html><html lang="fr"><head><title>Page %s</title></head>'
        '<body><article>'
        '<p>Premier paragraphe de prose de la page %s, assez long pour que l'
        ' extraction le retienne comme du contenu principal et non comme du'
        ' gabarit de navigation.</p>'
        '<p>Second paragraphe, encore de la prose pour depasser'
        ' confortablement le seuil des cent caracteres exige avant d accepter'
        ' une extraction locale.</p>%s%s</article></body></html>'
        % (name, name, picture, cited))


def _serve(core, monkeypatch, pages=None, during=None):
    """Make the crawl fetch the pages of `pages` (name -> html) without any
    network; return the list of the names fetched, in order. `during`, when
    given, is called with the name before the page is returned."""
    from mwi.fetcher import FetchResult
    pages = pages if pages is not None else {
        name: _html(name, [_url(t) for t in targets])
        for name, targets in GRAPH.items()}
    fetched = []

    async def fake_fetch(url, session=None, **kwargs):
        name = _name(url)
        fetched.append(name)
        if during is not None:
            during(name)
        return FetchResult(url=url, status_code='200', html=pages[name],
                           method_used='aiohttp')

    monkeypatch.setattr(core, "fetch_html", fake_fetch)
    return fetched


@pytest.fixture()
def qland(fresh_db, monkeypatch):
    """A land whose dictionary matches the pages: every page is relevant.

    The LLM gate and the browser are switched off on every live settings
    object once the modules are imported: the autouse guard of conftest
    runs before the first import of a session and can find none."""
    core, controller = fresh_db["core"], fresh_db["controller"]
    m = fresh_db["model"]
    from mwi import llm_openrouter
    for obj in {id(o): o for o in (core.settings, llm_openrouter.settings,
                                   sys.modules.get("settings"))
                if o is not None}.values():
        monkeypatch.setattr(obj, 'openrouter_enabled', False, raising=False)
        monkeypatch.setattr(obj, 'dynamic_media_extraction', False,
                            raising=False)
        monkeypatch.setattr(obj, 'crawl_fallback_playwright', False,
                            raising=False)
    land = m.Land.create(name="qc", description="d", lang="fr")
    controller.LandController.addterm(
        core.Namespace(land="qc", terms="paragraphe"))
    return {**fresh_db, "land": m.Land.get_by_id(land.id)}


def _page(env, name, depth=0, **fields):
    m, core = env["model"], env["core"]
    expr = core.add_expression(env["land"], _url(name), depth)
    if fields:
        m.Expression.update(**fields).where(
            m.Expression.id == expr.id).execute()
    return m.Expression.get_by_id(expr.id)


def _query(env, text, seeds, crawl_depth=None, land=None):
    m = env["model"]
    sq = m.SearchQuery.create(land=land or env["land"], query=text,
                              strategy='fallback', crawl_depth=crawl_depth)
    for name in seeds:
        m.ExpressionQuery.create(expression=_page(env, name), searchquery=sq,
                                 depth=0, found_at=_utc_now())
    return sq


def _rows(env, sq):
    """name -> depth of the provenance rows of `sq`."""
    m = env["model"]
    return {_name(row.expression.url): row.depth for row in
            m.ExpressionQuery.select().where(m.ExpressionQuery.searchquery == sq)}


def _crawl(env, **kwargs):
    args = dict(name="qc", limit=0, http=None, depth=None)
    args.update(kwargs)
    return env["controller"].LandController.crawl(env["core"].Namespace(**args))


def _fetched_at(env, name):
    m = env["model"]
    return m.Expression.get(m.Expression.url == _url(name)).fetched_at


# ---------------------------------------------------------------------------
# Y3: the closure of the seeds over the stored links
# ---------------------------------------------------------------------------

class TestClosure:

    @pytest.fixture()
    def chain(self, qland):
        """a -> b -> c, and a query seeded on a."""
        m = qland["model"]
        a, b, c = (_page(qland, n) for n in ('ca', 'cb', 'cc'))
        m.ExpressionLink.create(source=a, target=b)
        m.ExpressionLink.create(source=b, target=c)
        return qland, _query(qland, 'q', ['ca'])

    def test_a_chain_is_followed_to_the_depth_asked(self, chain):
        env, sq = chain
        core = env["core"]

        assert core.propagate_query_provenance(sq, 1) == 1
        assert _rows(env, sq) == {'ca': 0, 'cb': 1}
        assert core.propagate_query_provenance(sq, 2) == 1
        assert _rows(env, sq) == {'ca': 0, 'cb': 1, 'cc': 2}

    def test_a_second_call_changes_nothing(self, chain):
        env, sq = chain
        core = env["core"]
        core.propagate_query_provenance(sq, 2)
        before = {(r.expression_id, r.depth, r.found_at) for r in
                  env["model"].ExpressionQuery.select()}

        assert core.propagate_query_provenance(sq, 2) == 0
        assert {(r.expression_id, r.depth, r.found_at) for r in
                env["model"].ExpressionQuery.select()} == before

    def test_a_cycle_inserts_nothing_again(self, qland):
        m, core = qland["model"], qland["core"]
        a, b = _page(qland, 'ya'), _page(qland, 'yb')
        m.ExpressionLink.create(source=a, target=b)
        m.ExpressionLink.create(source=b, target=a)
        sq = _query(qland, 'q', ['ya'])

        assert core.propagate_query_provenance(sq, 3) == 1
        assert _rows(qland, sq) == {'ya': 0, 'yb': 1}

    def test_the_shortest_of_two_paths_wins(self, qland):
        m, core = qland["model"], qland["core"]
        a, b, x = (_page(qland, n) for n in ('pa', 'pb', 'px'))
        m.ExpressionLink.create(source=a, target=b)
        m.ExpressionLink.create(source=b, target=x)
        m.ExpressionLink.create(source=a, target=x)
        sq = _query(qland, 'q', ['pa'])

        core.propagate_query_provenance(sq, 2)

        assert _rows(qland, sq) == {'pa': 0, 'pb': 1, 'px': 1}

    def test_a_shorter_path_found_later_lowers_the_depth(self, qland):
        m, core = qland["model"], qland["core"]
        a, b, x = (_page(qland, n) for n in ('la', 'lb', 'lx'))
        m.ExpressionLink.create(source=a, target=b)
        m.ExpressionLink.create(source=b, target=x)
        sq = _query(qland, 'q', ['la'])
        core.propagate_query_provenance(sq, 2)
        first = m.ExpressionQuery.get(m.ExpressionQuery.expression == x)
        m.ExpressionLink.create(source=a, target=x)

        assert core.propagate_query_provenance(sq, 2) == 1
        lowered = m.ExpressionQuery.get(m.ExpressionQuery.expression == x)
        assert (lowered.depth, lowered.found_at) == (1, first.found_at)

    def test_a_link_to_another_land_is_ignored(self, qland):
        m, core = qland["model"], qland["core"]
        other = m.Land.create(name="other", description="d", lang="fr")
        a = _page(qland, 'oa')
        foreign = core.add_expression(other, "https://elsewhere.example/x", 0)
        m.ExpressionLink.create(source=a, target=foreign)
        sq = _query(qland, 'q', ['oa'])

        assert core.propagate_query_provenance(sq, 2) == 0
        assert _rows(qland, sq) == {'oa': 0}

    def test_a_page_reached_by_two_queries_has_one_row_each(self, qland):
        m, core = qland["model"], qland["core"]
        a, b, s = (_page(qland, n) for n in ('ta', 'tb', 'ts'))
        m.ExpressionLink.create(source=a, target=s)
        m.ExpressionLink.create(source=b, target=s)
        qa, qb = _query(qland, 'a', ['ta']), _query(qland, 'b', ['tb'])

        core.propagate_query_provenance(qa, 1)
        core.propagate_query_provenance(qb, 1)

        assert m.ExpressionQuery.select().where(
            m.ExpressionQuery.expression == s).count() == 2
        assert _rows(qland, qa) == {'ta': 0, 'ts': 1}
        assert _rows(qland, qb) == {'tb': 0, 'ts': 1}

    def test_depth_zero_writes_nothing(self, chain):
        env, sq = chain

        assert env["core"].propagate_query_provenance(sq, 0) == 0
        assert _rows(env, sq) == {'ca': 0}


# ---------------------------------------------------------------------------
# Y2: the options of land crawl, refused before any write
# ---------------------------------------------------------------------------

class TestOptions:

    def _argv(self, env, monkeypatch, *extra):
        monkeypatch.setattr(sys, "argv",
                            ["mywi.py", "land", "crawl", "--name=qc", *extra])
        return env["cli"].command_input()

    @pytest.mark.parametrize('extra,message', [
        (('--query-id={qa}', '--depth=1', '--max-depth=1'),
         '--depth cannot be combined'),
        (('--query-id={qa}', '--depth=4'), '--depth must be between'),
        (('--query-id={qa}', '--depth=-1'), '--depth must be between'),
        (('--max-depth=1',), '--max-depth requires --query-id'),
        (('--query-id={qa}', '--max-depth=4'), '--max-depth must be between'),
        (('--query-id={qa}', '--max-depth=-1'), '--max-depth must be between'),
        (('--query-id={qx}',), 'not found in land'),
        (('--query-id=999',), 'not found in land'),
    ], ids=['both-depths', 'depth-above-three', 'negative-depth',
            'max-depth-alone', 'above-three', 'negative', 'other-land', 'unknown'])
    def test_a_refusal_reads_and_writes_nothing(self, qland, monkeypatch,
                                                capsys, extra, message):
        m = qland["model"]
        qa = _query(qland, 'a', ['a1'])
        other = m.Land.create(name="other", description="d", lang="fr")
        qx = m.SearchQuery.create(land=other, query='x', strategy='fallback')
        fetched = _serve(qland["core"], monkeypatch)
        rows_before = m.ExpressionQuery.select().count()

        code = self._argv(qland, monkeypatch,
                          *[e.format(qa=qa.id, qx=qx.id) for e in extra])

        assert code == 0
        assert message in capsys.readouterr().out
        assert fetched == []
        assert m.ExpressionQuery.select().count() == rows_before
        stored = m.SearchQuery.get_by_id(qa.id)
        assert (stored.crawl_depth, stored.crawled_at) == (None, None)
        assert _fetched_at(qland, 'a1') is None

    def test_the_depth_defaults_to_one(self, qland, monkeypatch, capsys):
        qa = _query(qland, 'a', ['a1'])
        _serve(qland["core"], monkeypatch)

        assert self._argv(qland, monkeypatch, '--query-id=%d' % qa.id) == 1

        out = capsys.readouterr().out
        assert '[crawl] query id=%d depth 1/1:' % qa.id in out
        assert qland["model"].SearchQuery.get_by_id(qa.id).crawl_depth == 1

    def test_the_depth_defaults_to_the_stored_one(self, qland, monkeypatch,
                                                  capsys):
        qa = _query(qland, 'a', ['a1'], crawl_depth=2)
        _serve(qland["core"], monkeypatch)

        assert self._argv(qland, monkeypatch, '--query-id=%d' % qa.id) == 1

        out = capsys.readouterr().out
        assert '[crawl] query id=%d depth 2/2:' % qa.id in out
        assert '[crawl] query id=%d depth 3/' % qa.id not in out


# ---------------------------------------------------------------------------
# Y5, Y6: the crawl of one query
# ---------------------------------------------------------------------------

class TestQueryCrawl:

    def test_the_crawl_of_a_never_reads_a_page_of_b_alone(self, qland,
                                                          monkeypatch):
        """Counter-proof: two queries with distinct seeds and a shared page.
        The crawl of A reads A's pages and the shared one, never a page of B
        alone; the shared page is read once and counts in both."""
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'])
        qb = _query(qland, 'b', ['b1'])
        fetched = _serve(core, monkeypatch)

        assert _crawl(qland, query_id=qa.id, max_depth=1) == 1

        assert sorted(fetched) == ['a1', 'a2', 's']
        assert _rows(qland, qa) == {'a1': 0, 'a2': 1, 's': 1}
        assert _rows(qland, qb) == {'b1': 0}
        stored_b = m.SearchQuery.get_by_id(qb.id)
        assert (stored_b.crawl_depth, stored_b.crawled_at) == (None, None)
        assert _fetched_at(qland, 'b1') is None

        assert _crawl(qland, query_id=qb.id, max_depth=1) == 1

        assert sorted(fetched) == ['a1', 'a2', 'b1', 'b2', 's']
        assert fetched.count('s') == 1
        assert _rows(qland, qb) == {'b1': 0, 'b2': 1, 's': 1}
        assert _rows(qland, qa) == {'a1': 0, 'a2': 1, 's': 1}
        assert m.SearchQuery.get_by_id(qb.id).crawled_at is not None

    def test_a_page_the_corpus_read_is_tied_without_a_new_fetch(
            self, qland, monkeypatch):
        """a1 was read by a corpus crawl: the crawl of the query ties its
        descendants through the stored links and reaches depth 2 in one
        run."""
        core = qland["core"]
        qa = _query(qland, 'a', ['a1'])
        fetched = _serve(core, monkeypatch)
        assert _crawl(qland) == 1
        assert fetched == ['a1']
        assert _rows(qland, qa) == {'a1': 0}

        assert _crawl(qland, query_id=qa.id, max_depth=2) == 1

        assert fetched.count('a1') == 1
        assert sorted(fetched[1:]) == ['a2', 'a3', 's', 's1']
        assert _rows(qland, qa) == {'a1': 0, 'a2': 1, 's': 1,
                                    'a3': 2, 's1': 2}
        assert qland["model"].Expression.get_or_none(
            qland["model"].Expression.url == _url('a4')) is None

    def test_depth_zero_reads_the_seeds_only(self, qland, monkeypatch):
        core = qland["core"]
        qa = _query(qland, 'a', ['a1'])
        fetched = _serve(core, monkeypatch)

        assert _crawl(qland, query_id=qa.id, max_depth=0) == 1

        assert fetched == ['a1']
        assert _rows(qland, qa) == {'a1': 0}
        stored = qland["model"].SearchQuery.get_by_id(qa.id)
        assert stored.crawl_depth == 0 and stored.crawled_at is not None

    def test_the_depths_are_read_one_after_the_other(self, qland, monkeypatch):
        """`--depth` with a query reads that depth alone, and stops there."""
        core = qland["core"]
        fetched = _serve(core, monkeypatch)
        qa = _query(qland, 'a', ['a1'])
        for depth, names in ((0, {'a1'}), (1, {'a2', 's'}), (2, {'a3', 's1'})):
            fetched.clear()
            assert _crawl(qland, query_id=qa.id, depth=depth) == 1
            assert set(fetched) == names
            qa = qland["model"].SearchQuery.get_by_id(qa.id)
            assert qa.crawl_depth == depth
            assert qa.crawled_at is not None

    def test_a_depth_alone_leaves_the_depths_above_it_unread(
            self, qland, monkeypatch, capsys):
        core = qland["core"]
        fetched = _serve(core, monkeypatch)
        qa = _query(qland, 'a', ['a1', 'b1'])
        assert _crawl(qland, query_id=qa.id, depth=0, limit=1) == 1
        assert fetched == ['a1']
        fetched.clear()
        capsys.readouterr()
        assert _crawl(qland, query_id=qa.id, depth=1) == 1
        assert set(fetched) == {'a2', 's'}
        # The queue printed is the one of the depth asked; the query is not
        # complete while a result is left to read.
        out = capsys.readouterr().out
        assert f"[crawl] query id={qa.id} queue: 0 page(s) left" in out
        assert "depth 0/1: 1 page(s) to fetch" not in out
        assert qland["model"].SearchQuery.get_by_id(qa.id).crawled_at is None

    def test_the_lines_of_a_query_crawl(self, qland, monkeypatch, capsys):
        core = qland["core"]
        qa = _query(qland, 'a', ['a1'])
        _serve(core, monkeypatch)

        _crawl(qland, query_id=qa.id, max_depth=2)

        out = capsys.readouterr().out
        assert re.findall(r"^\[crawl\] query id=(\d+) depth (\d+)/(\d+): "
                          r"(\d+) page\(s\) to fetch$", out, re.M) == [
            (str(qa.id), '0', '2', '1'), (str(qa.id), '1', '2', '2'),
            (str(qa.id), '2', '2', '2')]
        assert re.findall(r"\bBatch (\d+) for depth (\d+)", out) == [
            ('1', '0'), ('1', '1'), ('1', '2')]
        assert re.findall(r"^\[crawl\] query id=(\d+) queue: (\d+) "
                          r"page\(s\) left$", out, re.M) == [(str(qa.id), '0')]
        assert re.findall(r"(\d+) expressions processed \((\d+) errors\)",
                          out) == [('5', '0')]
        assert "Processing depth" not in out

    def test_the_limit_counts_the_pages_of_every_level(self, qland,
                                                       monkeypatch, capsys):
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'])
        fetched = _serve(core, monkeypatch)

        assert _crawl(qland, query_id=qa.id, max_depth=2, limit=2) == 1

        assert len(fetched) == 2
        stored = m.SearchQuery.get_by_id(qa.id)
        assert (stored.crawl_depth, stored.crawled_at) == (2, None)
        left = re.findall(r"^\[crawl\] query id=\d+ queue: (\d+) page\(s\)"
                          r" left$", capsys.readouterr().out, re.M)
        assert left and int(left[0]) > 0


def _links_of(env, name):
    """Names of the stored link targets of the page `name`."""
    m = env["model"]
    source = m.Expression.get(m.Expression.url == _url(name))
    return sorted(_name(link.target.url) for link in m.ExpressionLink.select()
                  .where(m.ExpressionLink.source == source))


class TestLastLevel:
    """A page read at the last level of a query (d = D) follows no link."""

    def test_a_deeper_query_rebuilds_the_links_of_a_page_read_at_the_last_level(
            self, qland, monkeypatch, capsys):
        """Y17: s is read by A at its last level and stores no link; B, two
        levels deep, rebuilds the links of s from its stored text, without
        a new fetch, and reaches s1."""
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'])
        qb = _query(qland, 'b', ['b1'])
        fetched = _serve(core, monkeypatch)
        assert _crawl(qland, query_id=qa.id, max_depth=1) == 1
        assert _links_of(qland, 's') == []

        assert _crawl(qland, query_id=qb.id, max_depth=2) == 1

        assert fetched.count('s') == 1
        assert sorted(fetched) == ['a1', 'a2', 'b1', 'b2', 's', 's1']
        assert _rows(qland, qb) == {'b1': 0, 'b2': 1, 's': 1, 's1': 2}
        assert _links_of(qland, 's') == ['s1']
        assert m.SearchQuery.get_by_id(qb.id).crawled_at is not None
        assert re.findall(r"^\[crawl\] query id=(\d+) depth (\d+)/(\d+): "
                          r"(\d+) page\(s\) relinked from their stored text$",
                          capsys.readouterr().out, re.M) == [
            (str(qb.id), '1', '2', '1')]

    def test_a_seed_the_corpus_read_beyond_its_ceiling_is_relinked(
            self, qland, monkeypatch):
        """The corpus crawl follows no link from a page at depth 3: a query
        seeded on it rebuilds its links before reading its first level."""
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'])
        m.Expression.update(depth=3).where(
            m.Expression.url == _url('a1')).execute()
        fetched = _serve(core, monkeypatch)
        assert _crawl(qland) == 1
        assert (fetched, _links_of(qland, 'a1')) == (['a1'], [])

        assert _crawl(qland, query_id=qa.id, max_depth=1) == 1

        assert fetched.count('a1') == 1
        assert sorted(fetched[1:]) == ['a2', 's']
        assert _rows(qland, qa) == {'a1': 0, 'a2': 1, 's': 1}
        assert m.SearchQuery.get_by_id(qa.id).crawled_at is not None

    def test_a_refetch_at_the_last_level_keeps_the_stored_links(
            self, qland, monkeypatch):
        """A query crawl with --http fetches its seed again at D = 0: the
        links the corpus stored from it stay (the next levels of the other
        queries pass through them)."""
        core = qland["core"]
        qa = _query(qland, 'a', ['a1'])
        fetched = _serve(core, monkeypatch)
        assert _crawl(qland) == 1
        assert _links_of(qland, 'a1') == ['a2', 's']

        assert _crawl(qland, query_id=qa.id, max_depth=0, http='200') == 1

        assert fetched == ['a1', 'a1']
        assert _links_of(qland, 'a1') == ['a2', 's']

    def test_a_corpus_refetch_still_replaces_the_links(self, qland,
                                                       monkeypatch):
        """Witness: the corpus crawl rewrites the links of a page it reads
        again from its new text, as before C4d."""
        core = qland["core"]
        _page(qland, 'a1')
        _serve(core, monkeypatch)
        assert _crawl(qland) == 1
        pages = {'a1': _html('a1', [_url('b2')])}
        _serve(core, monkeypatch, pages=pages)

        assert _crawl(qland, http='200', depth=0) == 1

        assert _links_of(qland, 'a1') == ['b2']


# ---------------------------------------------------------------------------
# Y7: crawl_depth at launch, crawled_at at the end of a complete crawl
# ---------------------------------------------------------------------------

@pytest.fixture()
def far_time_zone():
    """Run the test in a zone 14 hours ahead of UTC, then restore the zone."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = "Pacific/Kiritimati"
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = before
        time.tzset()


class TestCrawledAt:

    def test_launch_resets_and_a_complete_crawl_sets(self, qland,
                                                     monkeypatch):
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'], crawl_depth=3)
        m.SearchQuery.update(crawled_at=datetime.datetime(2026, 1, 1)).where(
            m.SearchQuery.id == qa.id).execute()
        seen = []

        def during(name):
            stored = m.SearchQuery.get_by_id(qa.id)
            seen.append((stored.crawl_depth, stored.crawled_at))

        _serve(core, monkeypatch, during=during)

        _crawl(qland, query_id=qa.id, max_depth=1)

        assert seen[0] == (1, None)
        stored = m.SearchQuery.get_by_id(qa.id)
        assert stored.crawl_depth == 1
        assert abs((stored.crawled_at - _utc_now()).total_seconds()) < 60

    def test_an_interrupted_crawl_leaves_it_null_and_resumes(
            self, qland, monkeypatch):
        m, core = qland["model"], qland["core"]
        monkeypatch.setattr(core.settings, 'parallel_connections', 1,
                            raising=False)
        qa = _query(qland, 'a', ['a1'])
        fetched = _serve(core, monkeypatch)
        real_worker = core.crawl_expression_with_media_analysis
        calls = []

        def interrupted_after_two(expr, *args, **kwargs):
            """A hard stop of the run after two pages, outside the gather
            that counts page errors (the shape of a killed process)."""
            calls.append(expr.id)
            if len(calls) > 2:
                raise RuntimeError("interrupted")
            return real_worker(expr, *args, **kwargs)

        monkeypatch.setattr(core, 'crawl_expression_with_media_analysis',
                            interrupted_after_two)
        with pytest.raises(RuntimeError):
            run(core.crawl_land(qland["land"], query=qa, max_depth=1))

        stored = m.SearchQuery.get_by_id(qa.id)
        assert (stored.crawl_depth, stored.crawled_at) == (1, None)
        assert len(fetched) == 2

        monkeypatch.setattr(core, 'crawl_expression_with_media_analysis',
                            real_worker)
        assert _crawl(qland, query_id=qa.id, max_depth=1) == 1

        assert sorted(fetched) == ['a1', 'a2', 's']
        assert m.SearchQuery.get_by_id(qa.id).crawled_at is not None

    def test_dates_are_utc(self, qland, monkeypatch, far_time_zone):
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1'])
        _serve(core, monkeypatch)

        _crawl(qland, query_id=qa.id, max_depth=1)

        assert abs((datetime.datetime.now() - _utc_now()).total_seconds()) > 3600
        stored = m.SearchQuery.get_by_id(qa.id)
        assert abs((stored.crawled_at - _utc_now()).total_seconds()) < 60
        rows = list(m.ExpressionQuery.select().where(
            m.ExpressionQuery.depth > 0))
        assert rows
        for row in rows:
            assert abs((row.found_at - _utc_now()).total_seconds()) < 60


# ---------------------------------------------------------------------------
# Y4: a corpus crawl refreshes the queries already crawled
# ---------------------------------------------------------------------------

class TestCorpusCrawl:

    def test_a_corpus_crawl_ties_what_it_finds_to_a_crawled_query(
            self, qland, monkeypatch):
        core = qland["core"]
        qa = _query(qland, 'a', ['a1'], crawl_depth=1)
        qb = _query(qland, 'b', ['b1'])
        fetched = _serve(core, monkeypatch)

        assert _crawl(qland) == 1

        assert sorted(fetched) == ['a1', 'b1']
        assert _rows(qland, qa) == {'a1': 0, 'a2': 1, 's': 1}
        assert _rows(qland, qb) == {'b1': 0}


# ---------------------------------------------------------------------------
# Y8: protected texts (K6, K7)
# ---------------------------------------------------------------------------

class TestProtection:

    def test_a_page_protected_during_its_fetch_keeps_links_and_media(
            self, qland, monkeypatch):
        m, core = qland["model"], qland["core"]
        page = _page(qland, 'kp', http_status='200', readable='ancien texte',
                     fetched_at=datetime.datetime(2026, 1, 1))
        old = _page(qland, 'kold', depth=1)
        m.ExpressionLink.create(source=page, target=old)
        m.Media.create(expression=page, url=HOST + '/old.jpg', type='img')

        def assign(name):
            m.ExpressionState.create(expression=page.id, assigned_to='u1')

        _serve(core, monkeypatch, pages={'kp': _html(
            'kp', [_url('knew')], image=HOST + '/new.jpg')}, during=assign)

        _crawl(qland, http='200')

        stored = m.Expression.get_by_id(page.id)
        assert stored.readable == 'ancien texte'
        assert [_name(link.target.url) for link in m.ExpressionLink.select()
                .where(m.ExpressionLink.source == page.id)] == ['kold']
        assert [str(media.url) for media in m.Media.select().where(
            m.Media.expression == page.id)] == [HOST + '/old.jpg']
        assert m.Expression.get_or_none(
            m.Expression.url == _url('knew')) is None

    def test_a_page_kept_as_is_still_writes_links_and_media(self, qland,
                                                            monkeypatch):
        """The witness of the test above: unprotected, the same page gets
        the links and media of its new text."""
        m, core = qland["model"], qland["core"]
        page = _page(qland, 'kp', http_status='200', readable='ancien texte',
                     fetched_at=datetime.datetime(2026, 1, 1))
        _serve(core, monkeypatch, pages={'kp': _html(
            'kp', [_url('knew')], image=HOST + '/new.jpg')})

        _crawl(qland, http='200')

        assert [_name(link.target.url) for link in m.ExpressionLink.select()
                .where(m.ExpressionLink.source == page.id)] == ['knew']
        assert HOST + '/new.jpg' in [str(media.url).lower() for media in
                                     m.Media.select().where(
                                         m.Media.expression == page.id)]

    def test_a_page_marked_before_its_first_fetch_is_fetched(self, qland,
                                                             monkeypatch):
        m, core = qland["model"], qland["core"]
        page = _page(qland, 'a1')
        m.ExpressionState.create(expression=page.id, to_review=1)
        fetched = _serve(core, monkeypatch)

        assert _crawl(qland) == 1

        assert fetched == ['a1']
        stored = m.Expression.get_by_id(page.id)
        assert stored.fetched_at is not None
        assert 'Premier paragraphe' in (stored.readable or '')
        assert m.ExpressionState.get_by_id(page.id).to_review == 1
        assert m.ExpressionLink.select().where(
            m.ExpressionLink.source == page.id).count() == 2

    @pytest.mark.parametrize('mode', [
        {}, {'http': '403'}, {'retry_status': '403'}],
        ids=['default', 'http', 'retry-status'])
    def test_a_protected_page_with_a_text_is_never_read(self, qland,
                                                        monkeypatch, capsys,
                                                        mode):
        m, core = qland["model"], qland["core"]
        status = {'http_status': '403'} if mode else {}
        with_text = _page(qland, 'a1', readable='texte gardé', **status)
        without = _page(qland, 'b1', **status)
        for page in (with_text, without):
            m.ExpressionState.create(expression=page.id, to_review=1)
        fetched = _serve(core, monkeypatch)

        _crawl(qland, **mode)

        assert fetched == ['b1']
        assert "1 protected page(s) skipped" in capsys.readouterr().out
        assert m.Expression.get_by_id(with_text.id).readable == 'texte gardé'

    def test_a_query_crawl_skips_a_protected_page_with_a_text(
            self, qland, monkeypatch):
        m, core = qland["model"], qland["core"]
        qa = _query(qland, 'a', ['a1', 'b1'])
        m.Expression.update(readable='texte gardé').where(
            m.Expression.url == _url('a1')).execute()
        for name in ('a1', 'b1'):
            page = m.Expression.get(m.Expression.url == _url(name))
            m.ExpressionState.create(expression=page.id, to_review=1)
        fetched = _serve(core, monkeypatch)

        _crawl(qland, query_id=qa.id, max_depth=0)

        assert fetched == ['b1']


# ---------------------------------------------------------------------------
# Y9: links refused towards a removed address
# ---------------------------------------------------------------------------

class TestRemovedAddresses:

    def _remove(self, env, name):
        m = env["model"]
        m.RemovedExpression.create(
            land=env["land"], url=_url(name), original_id=999,
            removed_at=_utc_now(), expires_at=_utc_now(), schema_level='018')

    def test_the_refused_links_are_counted_after_the_summary(
            self, qland, monkeypatch, capsys):
        core = qland["core"]
        _page(qland, 'a1')
        self._remove(qland, 's')
        _serve(core, monkeypatch)

        _crawl(qland)

        out = capsys.readouterr().out
        assert "[crawl] 1 link(s) to removed addresses" in out
        assert (out.index("1 expressions processed (0 errors)")
                < out.index("[crawl] 1 link(s) to removed addresses"))
        assert qland["model"].Expression.get_or_none(
            qland["model"].Expression.url == _url('s')) is None

    def test_no_line_without_a_refused_link(self, qland, monkeypatch,
                                            capsys):
        _page(qland, 'a1')
        _serve(qland["core"], monkeypatch)

        _crawl(qland)

        assert "removed addresses" not in capsys.readouterr().out
