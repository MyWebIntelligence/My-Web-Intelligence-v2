"""Defects closed before 2.0.0: media settings that had no effect, exports,
the cap on similarity pairs, and the deletion of a search query.
"""
import asyncio
import csv
import datetime
import glob
import gzip
import io
import json
import os
import zipfile

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image

from tests.second_connection import ON_POSTGRESQL

from mwi import core, trash
from mwi.media_analyzer import MediaAnalyzer

NOW = datetime.datetime(2026, 12, 19, 10, 0, 0)


def picture() -> bytes:
    image = Image.new('RGB', (64, 64))
    for x in range(64):
        for y in range(64):
            image.putpixel((x, y), (x * 4, y * 4, (x * y) % 256))
    out = io.BytesIO()
    image.save(out, 'PNG')
    return out.getvalue()


class Response:
    status = 200

    def __init__(self, body):
        self.body, self.content_length = body, len(body)

    @property
    def content(self):
        return self

    async def iter_chunked(self, _size):
        yield self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class Session:
    """Answers in turn what it was given: a body, or an error to raise."""

    def __init__(self, *answers):
        self.answers, self.timeouts = list(answers), []

    def get(self, _url, timeout=None):
        self.timeouts.append(timeout.total)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return Response(answer)


def analyze(session, **settings):
    return asyncio.run(
        MediaAnalyzer(session, settings).analyze_image('https://x.org/i.png'))


class TestMediaSettings:
    def test_the_size_limit_of_the_settings_applies(self):
        result = analyze(Session(picture()), max_file_size=10)
        assert 'Taille dépassée' in result['error']

    def test_the_number_of_colours_applies(self):
        result = analyze(Session(picture()), n_dominant_colors=2)
        assert result['error'] is None
        assert len(result['dominant_colors']) == 2

    def test_the_timeout_applies(self):
        session = Session(picture())
        analyze(session, download_timeout=7)
        assert session.timeouts == [7]

    def test_a_network_failure_is_tried_again(self):
        session = Session(aiohttp.ClientError('cut'), asyncio.TimeoutError(),
                          picture())
        result = analyze(session, max_retries=2)
        assert result['error'] is None
        assert len(session.timeouts) == 3

    def test_retries_stop_at_the_setting(self):
        session = Session(aiohttp.ClientError('cut'), picture())
        assert analyze(session, max_retries=0)['error'] == 'cut'
        assert len(session.timeouts) == 1

    def test_colours_and_exif_can_be_turned_off(self):
        result = analyze(Session(picture()), extract_colors=False)
        assert result['dominant_colors'] == []
        assert result['width'] == 64


class TestSizeLimitWhileReading:
    """The limit stops the reading: a server that hides the size of a file, or
    compresses it, used to be read whole into memory before the check."""

    LIMIT = 100_000
    SENT = 20_000_000

    def _download(self, monkeypatch, handler):
        """Ask a real server; return the error and the most bytes ever held."""
        held = []
        whole_read = aiohttp.ClientResponse.read

        async def read(response):
            body = await whole_read(response)
            held.append(len(body))
            return body

        monkeypatch.setattr(aiohttp.ClientResponse, "read", read)

        async def run():
            app = web.Application()
            app.router.add_get("/i.png", handler)
            async with TestServer(app) as server, aiohttp.ClientSession() as session:
                analyzer = MediaAnalyzer(session, {"max_file_size": self.LIMIT})
                return await analyzer.analyze_image(str(server.make_url("/i.png")))

        return asyncio.run(run())["error"], max(held, default=0)

    def test_a_file_whose_size_is_not_announced(self, monkeypatch):
        sent = []

        async def handler(request):
            response = web.StreamResponse()
            response.enable_chunked_encoding()
            await response.prepare(request)
            for _ in range(self.SENT // 50_000):
                await response.write(b"x" * 50_000)
                sent.append(50_000)
            return response

        error, held = self._download(monkeypatch, handler)
        assert "Taille réelle dépassée" in error
        assert held <= self.LIMIT
        assert sum(sent) < self.SENT

    def test_a_small_compressed_file_that_grows(self, monkeypatch):
        packed = gzip.compress(b"x" * self.SENT)
        assert len(packed) < self.LIMIT

        async def handler(_request):
            return web.Response(body=packed, headers={"Content-Encoding": "gzip"})

        error, held = self._download(monkeypatch, handler)
        assert "Taille réelle dépassée" in error
        assert held <= self.LIMIT


def page(m, land, domain, number, **kw):
    return m.Expression.create(**{
        'land': land, 'domain': domain, 'url': 'https://x.org/%s' % number,
        'title': 'T%s' % number, 'readable': 'texte', 'depth': 0,
        'relevance': 1, **kw})


@pytest.fixture()
def linked(fresh_db):
    """Two relevant pages and one under the threshold, all three similar."""
    m = fresh_db['model']
    land = m.Land.create(name='l', description='d')
    domains = [m.Domain.create(name='%s.org' % n) for n in 'abc']
    pages = [page(m, land, domains[i], i, relevance=r)
             for i, r in enumerate((5, 5, 0))]
    paragraphs = [m.Paragraph.create(expression=p, domain=p.domain, para_index=0,
                                     text='p', text_hash='h%d' % p.id)
                  for p in pages]
    for a, b in ((0, 1), (0, 2)):
        m.ParagraphSimilarity.create(source_paragraph=paragraphs[a],
                                     target_paragraph=paragraphs[b],
                                     score=0.9, method='cosine')
    return fresh_db, land, pages


def exported(fresh_db, pattern):
    found = sorted(glob.glob(os.path.join(str(fresh_db['data_dir']), pattern)))
    assert len(found) == 1, found
    return found[0]


class TestExports:
    @pytest.mark.parametrize('kind', ['pseudolinks', 'pseudolinkspage',
                                      'pseudolinksdomain'])
    def test_the_threshold_holds_for_both_ends(self, linked, kind):
        env, _land, _pages = linked
        assert env['controller'].LandController.export(
            core.Namespace(name='l', type=kind, minrel=1)) == 1
        with open(exported(env, '*_%s_*' % kind), encoding='utf-8') as file:
            assert len(list(csv.DictReader(file))) == 1

    def test_an_unknown_link_profile_is_refused(self, linked, capsys):
        env, _land, _pages = linked
        assert env['controller'].LandController.export(core.Namespace(
            name='l', type='nodelinkcsv', minrel=0, link_profile='citatoin')) == 0
        assert 'Unknown link profile "citatoin"' in capsys.readouterr().out
        assert not glob.glob(os.path.join(str(env['data_dir']), '*nodelinkcsv*'))

    def test_the_corpus_header_has_the_date_and_stands_a_quote(self, fresh_db):
        m = fresh_db['model']
        land = m.Land.create(name='l', description='d')
        page(m, land, m.Domain.create(name='x.org'), 1,
             title='Dire "non"', description='deux\nlignes',
             published_at=datetime.datetime(2025, 3, 4, 12, 0))
        assert fresh_db['controller'].LandController.export(
            core.Namespace(name='l', type='corpus', minrel=0)) == 1
        with zipfile.ZipFile(exported(fresh_db, '*_corpus_*.zip')) as archive:
            text = archive.read(archive.namelist()[0]).decode()
        _, header, body = text.split('---\n')
        fields = {name: json.loads(value) for name, value in
                  (line.split(': ', 1) for line in header.splitlines())}
        assert fields['Title'] == 'Dire "non"'
        assert fields['Description'] == 'deux\nlignes'
        assert fields['Date'] == '2025-03-04'
        assert body == 'texte'


class TestBestPairs:
    """--maxpairs keeps the best pairs, wherever their paragraphs stand."""

    @pytest.fixture()
    def land(self, fresh_db):
        m = fresh_db['model']
        land = m.Land.create(name='l', description='d')
        domain = m.Domain.create(name='x.org')
        # 1 and 2 are close, 3 and 4 much closer: the best pair comes last.
        for number, vector in enumerate(([1, 0, 0], [0.8, 0.6, 0],
                                         [0, 0, 1], [0, 0.01, 1])):
            owner = page(m, land, domain, number)
            paragraph = m.Paragraph.create(
                expression=owner, domain=domain, para_index=0,
                text='p%d' % number, text_hash='h%d' % number)
            m.ParagraphEmbedding.create(paragraph=paragraph, model_name='e',
                                        embedding=json.dumps(vector))
        return land

    def stored(self, m):
        return [(s.source_paragraph_id, s.target_paragraph_id)
                for s in m.ParagraphSimilarity.select()]

    def test_cosine(self, fresh_db, land):
        from mwi import embedding_pipeline
        total = embedding_pipeline.compute_paragraph_similarities(
            land, threshold=0.5, method='cosine', max_pairs=1)
        assert total == 1
        assert self.stored(fresh_db['model']) == [(3, 4)]

    def test_lsh_keeps_the_best_of_all_its_buckets(self, fresh_db, land):
        from mwi import embedding_pipeline
        embedding_pipeline.compute_paragraph_similarities(
            land, threshold=0.5, method='cosine_lsh', lsh_bits=1, max_pairs=1)
        assert self.stored(fresh_db['model']) == [(3, 4)]

    def test_nli(self, fresh_db, land, monkeypatch):
        from mwi import semantic_pipeline
        monkeypatch.setattr(semantic_pipeline, '_nli_backend', 'test')
        monkeypatch.setattr(semantic_pipeline, '_get_nli_predictor',
                            lambda: lambda pairs: [(1, 0.9) for _ in pairs])
        semantic_pipeline.run_semantic_similarity(
            land, backend='bruteforce', top_k=1, max_pairs=1)
        assert self.stored(fresh_db['model']) == [(3, 4)]


class TestDeleteQuery:
    @pytest.fixture()
    def found(self, fresh_db):
        """Pages 1 and 2 brought by query `q`, 2 by `other` as well."""
        m = fresh_db['model']
        land = m.Land.create(name='l', description='d')
        domain = m.Domain.create(name='x.org')
        pages = [page(m, land, domain, n) for n in (1, 2)]
        queries = [m.SearchQuery.create(land=land, query=q, strategy='s')
                   for q in ('other', 'q')]
        for p, q in ((pages[0], 1), (pages[1], 1), (pages[1], 0)):
            m.ExpressionQuery.create(expression=p, searchquery=queries[q], depth=0,
                                     found_at='2026-12-01 10:00:00.000000')
            m.SearchResultLog.create(search_query=queries[q], url=p.url,
                                     providers='p', expression=p)
        return fresh_db, pages, queries

    def run(self, env, query_id, land='l'):
        return env['controller'].SearchController.delete(core.Namespace(
            land=land, query_id=query_id, by='u1', by_name='Ana'))

    def test_the_pages_stay_and_say_where_they_came_from(self, found, capsys):
        env, pages, queries = found
        m = env['model']
        assert self.run(env, queries[1].id) == 1
        assert 'Pages kept: 2' in capsys.readouterr().out
        assert [q.query for q in m.SearchQuery.select()] == ['other']
        assert m.Expression.select().count() == 2
        assert m.ExpressionQuery.select().count() == 1
        assert m.SearchResultLog.select().count() == 1
        kept = list(m.Journal.select().where(m.Journal.action == 'origin.keep'))
        assert [k.entity_id for k in kept] == [p.id for p in pages]
        assert {k.actor_name for k in kept} == {'Ana'}
        assert json.loads(kept[0].detail)['query'] == 'q'
        act = m.Journal.get(m.Journal.action == 'query.remove')
        assert (act.entity, act.entity_label) == ('query', 'q')
        assert json.loads(act.detail)['pages'] == 2

    def test_a_page_in_the_trash_never_joins_another_query(self, found):
        env, pages, queries = found
        m = env['model']
        con = m.DB.connection()
        ids = str(pages[0].id)
        land = m.Land.get()
        seal = trash.fingerprint(trash.impact(con, land.id, [pages[0].id]))
        ask = core.Namespace(name='l', ids=ids, expect=seal, by=None, by_name=None)
        assert trash.remove(ask, NOW) == 1
        assert self.run(env, queries[1].id) == 1
        # SQLite gives the freed number to the next query, PostgreSQL never.
        again = m.SearchQuery.create(land=land, query='new', strategy='s')
        assert ON_POSTGRESQL or again.id == queries[1].id
        entry = m.RemovedExpression.get().id
        assert trash.restore(core.Namespace(name='l', ids=str(entry), by=None,
                                            by_name=None), NOW) == 1
        assert m.ExpressionQuery.select().where(
            m.ExpressionQuery.searchquery == again).count() == 0
        assert m.Journal.select().where(
            m.Journal.action == 'origin.keep').count() == 2

    @pytest.mark.parametrize('land, number', [('l', 99), ('absent', 1)])
    def test_an_unknown_query_or_land_writes_nothing(self, found, land, number):
        env, _pages, _queries = found
        assert self.run(env, number, land) == 0
        assert env['model'].SearchQuery.select().count() == 2
        assert env['model'].Journal.select().count() == 0


def test_a_page_back_under_an_old_form_refuses_the_restoration(
        fresh_db, monkeypatch, capsys):
    """The rules changed while the page was in the trash: the land holds the
    raw form, the trash the normalized one."""
    from mwi import url_normalizer
    m = fresh_db['model']
    land = m.Land.create(name='l', description='d')
    domain = m.Domain.create(name='x.org')
    old = page(m, land, domain, 'p', url='https://x.org/p')
    seal = trash.fingerprint(trash.impact(m.DB.connection(), land.id, [old.id]))
    assert trash.remove(core.Namespace(name='l', ids=str(old.id), expect=seal,
                                       by=None, by_name=None), NOW) == 1
    raw = 'https://x.org/p?utm_source=lettre'
    assert url_normalizer.normalize_url(raw) == 'https://x.org/p'
    page(m, land, domain, 'p', url=raw,
         created_at=NOW + datetime.timedelta(days=1))
    entry = m.RemovedExpression.get().id
    assert trash.restore(core.Namespace(name='l', ids=str(entry), by=None,
                                        by_name=None), NOW) == 0
    assert 'already in the land, as %s' % raw in capsys.readouterr().out
