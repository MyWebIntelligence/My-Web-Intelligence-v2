"""Trash of a land: `land remove`, `land restore`, `land purge`.

A removed page is archived with every row that depends on it, by column
name, then deleted, in one transaction; it comes back with its excerpts,
paragraphs, media, state, text record, provenance and links, under new
numbers when its own are taken. A link whose other end is in the trash
waits for it. After the retention the archive is refused, then purged; the
address stays excluded from the land.
"""
import datetime
import os
import re
import sqlite3

import pytest

from tests.second_connection import ON_POSTGRESQL

from mwi import controller, core, trash, url_normalizer

NOW = datetime.datetime(2026, 12, 17, 10, 0, 0)


def args(**kw):
    return core.Namespace(**{'name': 'l', 'ids': None, 'expect': None,
                             'by': None, 'by_name': None, **kw})


@pytest.fixture()
def corpus(fresh_db):
    """Three pages A, B, C of land `l`: A coded, corrected, assigned, found
    by a search, with media, two paragraphs (one embedded, one similar to a
    paragraph of B); links A->B, B->A, C->A."""
    m = fresh_db['model']
    land = m.Land.create(name='l', description='d')
    dom = m.Domain.create(name='x.org')
    pages = {}
    for key in 'ABC':
        pages[key] = m.Expression.create(
            land=land, domain=dom, url='https://x.org/%s' % key,
            title='Titre %s' % key, readable='texte %s complet' % key,
            depth=0, relevance=1)
    a, b, c = pages['A'], pages['B'], pages['C']
    tag = m.Tag.create(land=land, name='t', sorting=0, color='#000000')
    m.TaggedContent.create(tag=tag, expression=a, text='texte',
                           from_char=0, to_char=5, created_by_name='Ana')
    m.ExpressionText.create(expression=a, revision=2,
                            corrected_at='2026-12-01 10:00:00.000000')
    m.ExpressionState.create(expression=a, assigned_to='u2')
    query = m.SearchQuery.create(land=land, query='q', strategy='s')
    m.ExpressionQuery.create(expression=a, searchquery=query, depth=0,
                             found_at='2026-12-01 10:00:00.000000')
    m.SearchResultLog.create(search_query=query, url=a.url, providers='p',
                             expression=a)
    m.Media.create(expression=a, url='https://x.org/i.png', type='img')
    pa = m.Paragraph.create(expression=a, domain=dom, para_index=0,
                            text='un', text_hash='h1')
    m.Paragraph.create(expression=a, domain=dom, para_index=1, text='deux',
                       text_hash='h2')
    pb = m.Paragraph.create(expression=b, domain=dom, para_index=0,
                            text='trois', text_hash='h3')
    m.ParagraphEmbedding.create(paragraph=pa, embedding='[1]', model_name='e')
    m.ParagraphSimilarity.create(source_paragraph=pa, target_paragraph=pb,
                                 score=0.9)
    for source, target in ((a, b), (b, a), (c, a)):
        m.ExpressionLink.create(source=source, target=target)
    return m, land, pages


def graph(m):
    """Pages and dependencies with numbers replaced by addresses."""
    url = {e.id: e.url for e in m.Expression.select()}
    para = {p.id: (url[p.expression_id], p.text_hash)
            for p in m.Paragraph.select()}
    return {
        'pages': sorted(url.values()),
        'links': sorted((url[x.source_id], url[x.target_id])
                        for x in m.ExpressionLink.select()),
        'similar': sorted((para[s.source_paragraph_id],
                           para[s.target_paragraph_id])
                          for s in m.ParagraphSimilarity.select()),
        'tagged': sorted((url[t.expression_id], t.text, t.tag_id)
                         for t in m.TaggedContent.select()),
        'paragraphs': sorted(para.values()),
        'embedded': sorted(para[e.paragraph_id]
                           for e in m.ParagraphEmbedding.select()),
        'media': sorted((url[x.expression_id], x.url)
                        for x in m.Media.select()),
        'text': sorted((url[t.expression_id], t.revision, str(t.corrected_at))
                       for t in m.ExpressionText.select()),
        'state': sorted((url[s.expression_id], s.assigned_to)
                        for s in m.ExpressionState.select()),
        'query': sorted((url[q.expression_id], q.searchquery_id)
                        for q in m.ExpressionQuery.select()),
        'logs': sorted((r.url, url.get(r.expression_id))
                       for r in m.SearchResultLog.select()),
    }


def remove(m, land, *pages, by=None):
    ids = [p.id for p in pages]
    expect = trash.fingerprint(trash.impact(m.DB.connection(), land.id, ids))
    return trash.remove(args(ids=','.join(map(str, ids)), expect=expect,
                             by=by, by_name=by and 'Ana'), now=NOW)


def entries(m):
    return list(m.RemovedExpression.select().order_by(m.RemovedExpression.id))


class TestFingerprint:

    def test_witness_value_shared_with_the_api(self):
        # The same rows give the same value in MyWebAPI
        # (tests/unit/test_trash_rules.py): both sides compute it alone.
        rows = [{'id': 2, 'url': 'https://x.org/B', 'excerpts': 0,
                 'paragraphs': 1, 'media': 0, 'links': 2},
                {'id': 1, 'url': 'https://x.org/A', 'excerpts': 1,
                 'paragraphs': 2, 'media': 1, 'links': 3}]
        assert trash.fingerprint(rows) == 'eae328489c892046'

    def test_impact_counts_each_dependency(self, corpus):
        m, land, p = corpus
        rows = trash.impact(m.DB.connection(), land.id, [p['A'].id])
        assert rows == [{'id': p['A'].id, 'url': 'https://x.org/A',
                         'excerpts': 1, 'paragraphs': 2, 'media': 1,
                         'links': 3}]


class TestRemove:

    def test_archives_then_deletes_in_one_go(self, corpus):
        m, land, p = corpus
        assert remove(m, land, p['A'], by='7') == 1
        assert not m.Expression.select().where(
            m.Expression.url == 'https://x.org/A').exists()
        (entry,) = entries(m)
        assert (entry.url, entry.original_id, entry.title) == (
            'https://x.org/A', p['A'].id, 'Titre A')
        assert (entry.removed_by, entry.removed_by_name) == ('7', 'Ana')
        assert entry.expires_at - entry.removed_at == datetime.timedelta(30)
        assert entry.schema_level.startswith('018')
        # The three links of A wait for their other end, by address.
        assert m.RemovedLink.select().count() == 4  # 3 links + 1 similarity
        assert m.SearchResultLog.get().expression_id is None
        journal = m.Journal.get()
        assert (journal.action, journal.origin, journal.entity_id,
                journal.entity_label) == ('remove', 'cli', p['A'].id,
                                          'https://x.org/A')
        assert 'texte' not in (journal.detail or '')

    def test_a_changed_perimeter_refuses_everything(self, corpus):
        m, land, p = corpus
        stale = trash.fingerprint(
            trash.impact(m.DB.connection(), land.id, [p['A'].id]))
        m.Media.create(expression=p['A'], url='https://x.org/j.png',
                       type='img')
        ret = trash.remove(args(ids=str(p['A'].id), expect=stale), now=NOW)
        assert ret == 0
        assert m.Expression.select().count() == 3 and not entries(m)

    def test_an_unknown_number_refuses_everything(self, corpus):
        m, land, p = corpus
        ret = trash.remove(args(ids='%d,999' % p['A'].id, expect='x'),
                           now=NOW)
        assert ret == 0 and m.Expression.select().count() == 3

    @pytest.mark.sqlite_only
    def test_a_base_without_cascades_is_refused(self, corpus):
        m, land, p = corpus
        con = m.DB.connection()
        con.execute('PRAGMA foreign_keys=OFF')
        con.executescript(
            'CREATE TABLE media2 AS SELECT * FROM media; DROP TABLE media;'
            ' ALTER TABLE media2 RENAME TO media;')
        con.execute('PRAGMA foreign_keys=ON')
        assert remove(m, land, p['A']) == 0
        assert m.Expression.select().count() == 3

    def test_a_key_outside_the_archive_is_refused(self, corpus):
        m, land, p = corpus
        m.DB.execute_sql(
            'CREATE TABLE note(id INTEGER PRIMARY KEY, expression_id INTEGER'
            ' REFERENCES expression(id) ON DELETE CASCADE)')
        assert remove(m, land, p['A']) == 0

    def test_the_address_cannot_come_back(self, corpus):
        m, land, p = corpus
        remove(m, land, p['A'])
        assert core.add_expression(land, 'https://x.org/A') is False


class TestRemoveAList:
    """`--path`: a list too long for an argument, by short transactions; the
    protected pages are spared."""

    @pytest.fixture()
    def many(self, corpus):
        m, land, p = corpus
        dom = m.Domain.get()
        for i in range(5):
            p[i] = m.Expression.create(
                land=land, domain=dom, url='https://x.org/%d' % i,
                title='T%d' % i, readable='t', depth=1, relevance=0)
            m.ExpressionLink.create(source=p['B'], target=p[i])
        m.ExpressionLink.create(source=p[0], target=p[4])
        return m, land, p

    @staticmethod
    def listed(tmp_path, pages, **kw):
        path = tmp_path / 'pages.txt'
        path.write_text(''.join('%s\n' % getattr(p, 'id', p) for p in pages))
        return args(**{'path': str(path), 'expect': str(len(pages)), **kw})

    @staticmethod
    def two_by_two(monkeypatch):
        for name, value in (('STEP', 2), ('HOLD', 0), ('PAUSE', 0)):
            monkeypatch.setattr(trash, name, value)

    def test_a_transaction_goes_on_while_it_is_short(
            self, many, tmp_path, monkeypatch, capsys):
        m, land, p = many
        self.two_by_two(monkeypatch)
        monkeypatch.setattr(trash, 'HOLD', 60)
        assert trash.remove(self.listed(tmp_path, [p[i] for i in range(5)]),
                            now=NOW) == 1
        assert capsys.readouterr().out.count('progress') == 1

    def test_removes_by_batches_and_tells_where_it_is(
            self, many, tmp_path, monkeypatch, capsys):
        m, land, p = many
        self.two_by_two(monkeypatch)
        chosen = self.listed(tmp_path, [p[i] for i in range(5)], by_name='Ana')
        assert trash.remove(chosen, now=NOW) == 1
        out = capsys.readouterr().out
        assert [line for line in out.splitlines() if 'progress' in line] == [
            'Removal progress: 2/5 pages', 'Removal progress: 4/5 pages',
            'Removal progress: 5/5 pages']
        assert 'Removed: 5' in out and 'Spared: 0' in out
        assert len(entries(m)) == 5
        assert m.Expression.select().count() == 3
        # A link between two removed pages waits once, whatever their batches.
        assert m.RemovedLink.select().count() == 6

    def test_a_protected_page_is_spared(self, many, tmp_path, capsys):
        m, land, p = many
        m.ExpressionState.create(expression=p[1], to_review=1)
        chosen = self.listed(tmp_path, [p['A'], p[0], p[1]])
        assert trash.remove(chosen, now=NOW) == 1
        out = capsys.readouterr().out
        assert 'Removed: 1' in out and 'Spared: 2' in out
        assert {e.original_id for e in entries(m)} == {p[0].id}

    def test_a_page_above_the_threshold_since_is_spared(self, many, tmp_path, capsys):
        m, land, p = many
        m.Expression.update(relevance=3).where(m.Expression.id == p[0].id).execute()
        chosen = self.listed(tmp_path, [p[0], p[1]], maxrel=0)
        assert trash.remove(chosen, now=NOW) == 1
        assert 'Spared: 1' in capsys.readouterr().out
        assert {e.original_id for e in entries(m)} == {p[1].id}

    def test_a_page_gone_since_is_counted(self, many, tmp_path, capsys):
        m, land, p = many
        assert trash.remove(self.listed(tmp_path, [p[0], 999999]), now=NOW) == 1
        out = capsys.readouterr().out
        assert 'Removed: 1' in out and 'Already gone: 1' in out

    def test_a_stop_keeps_the_batches_done_and_loses_no_page(
            self, many, tmp_path, monkeypatch):
        m, land, p = many
        self.two_by_two(monkeypatch)
        archive, seen = trash._archive, []

        def stopped(con, a, land_id, page, *rest):
            if len(seen) == 3:
                raise KeyboardInterrupt
            seen.append(page['id'])
            archive(con, a, land_id, page, *rest)
        monkeypatch.setattr(trash, '_archive', stopped)
        with pytest.raises(KeyboardInterrupt):
            trash.remove(self.listed(tmp_path, [p[i] for i in range(5)]), now=NOW)
        assert {e.original_id for e in entries(m)} == {p[0].id, p[1].id}
        assert m.Expression.select().count() == 6

    def test_another_count_than_the_one_seen_is_refused(self, many, tmp_path, capsys):
        m, land, p = many
        for expect in ('3', None):
            chosen = self.listed(tmp_path, [p[0], p[1]], expect=expect)
            assert trash.remove(chosen, now=NOW) == 0
            assert 'Refused: ' in capsys.readouterr().out
        assert not entries(m)

    def test_ids_and_a_list_are_refused_together(self, many, tmp_path, capsys):
        m, land, p = many
        assert trash.remove(self.listed(tmp_path, [p[0]], ids='1'), now=NOW) == 0
        assert 'not both' in capsys.readouterr().out and not entries(m)


class TestVariantOfARemovedAddress:
    """The trash keeps the address as it was stored; the rules that
    normalize the addresses coming in may have changed since."""

    OLD = 'http://www.t.example/gone/'
    NEW = 'https://t.example/gone'

    @pytest.fixture()
    def removed(self, corpus, monkeypatch):
        """Page OLD removed from land `l`, then rules that give NEW."""
        m, land, _ = corpus
        self.rules(monkeypatch)
        page = core.add_expression(land, self.OLD)
        assert page.url == self.OLD
        assert remove(m, land, page) == 1
        self.canonical(monkeypatch)
        return m, land

    @staticmethod
    def rules(monkeypatch, **rules):
        monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                            rules, raising=False)

    def canonical(self, monkeypatch):
        self.rules(monkeypatch, force_https=True, strip_www=True,
                   trailing_slash='strip')

    @pytest.mark.parametrize('address', [
        NEW, OLD, 'http://t.example/gone', 'https://www.t.example/gone/#a'])
    def test_every_form_is_refused(self, removed, address):
        m, land = removed
        assert core.add_expression(land, address) is False
        assert not m.Expression.select().where(
            m.Expression.url.contains('t.example')).exists()
        assert not m.Domain.select().where(
            m.Domain.name == 't.example').exists()

    def test_the_purge_keeps_the_refusal(self, removed):
        m, land = removed
        assert trash.purge(args(ids=str(entries(m)[0].id)), now=NOW) == 1
        assert core.add_expression(land, self.NEW) is False

    def test_another_land_and_another_address_are_free(self, removed):
        m, land = removed
        other = m.Land.create(name='o', description='d')
        assert core.add_expression(other, self.NEW).url == self.NEW
        assert core.add_expression(land, self.NEW + '/more')

    def test_a_restoration_lifts_the_refusal(self, removed):
        m, land = removed
        assert core.add_expression(land, self.NEW) is False
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 1
        assert core.add_expression(land, self.NEW).url == self.NEW

    @staticmethod
    def present(m, land, created_at):
        """The page at NEW, put in the land at that (local) time."""
        return m.Expression.create(
            land=land, domain=m.Domain.get(m.Domain.name == 'x.org'),
            url=TestVariantOfARemovedAddress.NEW, created_at=created_at)

    @staticmethod
    def local(moment):
        """`created_at` is in local time, the dates of the trash in UTC."""
        return moment.replace(tzinfo=datetime.timezone.utc) \
            .astimezone().replace(tzinfo=None)

    def test_a_page_come_back_since_refuses_the_restoration(self, removed,
                                                            capsys):
        m, land = removed
        since = NOW + datetime.timedelta(minutes=1)
        page = self.present(m, land, self.local(since))
        entry = entries(m)[0]
        assert trash.restore(args(ids=str(entry.id)), now=since) == 0
        assert ('Refused #%d: the address is already in the land, as %s'
                % (entry.id, self.NEW)) in capsys.readouterr().out
        assert entries(m)[0].payload is not None
        assert [e.id for e in m.Expression.select().where(
            m.Expression.url.contains('t.example'))] == [page.id]
        # The way out: remove the page come back, then restore.
        remove(m, land, page)
        assert trash.restore(args(ids=str(entry.id)), now=since) == 1

    def test_two_forms_held_together_before_can_be_undone(self, removed):
        # A removal made by mistake stays reversible: the land had both.
        m, land = removed
        self.present(m, land, self.local(NOW - datetime.timedelta(minutes=1)))
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 1
        assert m.Expression.select().where(
            m.Expression.url.contains('t.example')).count() == 2

    def test_the_page_of_another_land_does_not_refuse(self, removed):
        m, land = removed
        other = m.Land.create(name='o', description='d')
        self.present(m, other, self.local(NOW + datetime.timedelta(minutes=1)))
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 1

    def test_a_removal_after_a_first_read_is_seen(self, corpus, monkeypatch):
        m, land, p = corpus
        self.rules(monkeypatch)
        pages = [core.add_expression(land, 'http://www.t.example/%d/' % n)
                 for n in range(2)]
        self.canonical(monkeypatch)
        for n, page in enumerate(pages):
            remove(m, land, page)
            assert core.add_expression(
                land, 'https://t.example/%d' % n) is False

    def test_rules_changed_after_a_first_read_are_seen(self, corpus,
                                                       monkeypatch):
        m, land, _ = corpus
        self.rules(monkeypatch)
        remove(m, land, core.add_expression(land, self.OLD))
        assert core.add_expression(land, 'https://t.example/other')
        self.canonical(monkeypatch)
        assert core.add_expression(land, self.NEW) is False

    def test_a_removed_duplicate_keeps_the_page_present(self, corpus,
                                                        monkeypatch):
        m, land, _ = corpus
        self.rules(monkeypatch)
        kept = core.add_expression(land, self.NEW)
        remove(m, land, core.add_expression(land, self.OLD))
        self.canonical(monkeypatch)
        assert core.add_expression(land, self.OLD).id == kept.id

    def test_a_link_to_a_variant_is_counted_as_removed(self, removed):
        m, land = removed
        source = m.Expression.get(m.Expression.url == 'https://x.org/B')
        seen = []
        token = core._REMOVED_LINK_SINK.set(seen.append)
        try:
            assert core.link_expression(land, source, self.NEW) is False
        finally:
            core._REMOVED_LINK_SINK.reset(token)
        assert seen == [self.NEW]

    def test_addurl_names_the_reason(self, removed, capsys):
        controller.LandController.addurl(
            core.Namespace(land='l', urls=self.NEW, path=None))
        assert 'Refused URL: %s (removed from this land)' % self.NEW \
            in capsys.readouterr().out

    def test_each_address_of_the_trash_is_normalized_once(self, corpus,
                                                          monkeypatch):
        # A crawl adds thousands of links: the trash is not normalized again
        # for each of them.
        m, land, _ = corpus
        self.rules(monkeypatch)
        pages = [core.add_expression(land, 'http://www.t.example/%d/' % n)
                 for n in range(20)]
        remove(m, land, *pages)
        self.canonical(monkeypatch)
        calls = []
        normalize = url_normalizer.normalize_url
        monkeypatch.setattr(url_normalizer, 'normalize_url',
                            lambda url: calls.append(url) or normalize(url))
        for n in range(30):
            assert core.add_expression(land, 'https://free.example/%d' % n)
        assert len(calls) == 20 + 30


class TestRestore:

    def test_one_page_comes_back_whole(self, corpus):
        m, land, p = corpus
        before = graph(m)
        remove(m, land, p['A'])
        assert trash.restore(args(ids=str(entries(m)[0].id)),
                             now=NOW + datetime.timedelta(29)) == 1
        assert graph(m) == before
        assert not entries(m) and m.RemovedLink.select().count() == 0
        assert m.Journal.select().where(m.Journal.action == 'restore').count() == 1

    def test_two_linked_pages_removed_apart_keep_their_link(self, corpus):
        m, land, p = corpus
        before = graph(m)
        remove(m, land, p['A'])
        remove(m, land, p['B'])
        first, second = entries(m)
        assert trash.restore(args(ids=str(second.id)), now=NOW) == 1
        # B is back, A still in the trash: A<->B waits, nothing is lost.
        assert m.ExpressionLink.select().count() == 0
        assert trash.restore(args(ids=str(first.id)), now=NOW) == 1
        assert graph(m) == before

    def test_a_taken_number_is_renumbered(self, corpus):
        m, land, p = corpus
        before = graph(m)
        remove(m, land, p['A'])
        old = p['A'].id
        m.Expression.create(id=old, land=land, domain=p['B'].domain_id,
                            url='https://x.org/D', depth=0)
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 1
        back = m.Expression.get(m.Expression.url == 'https://x.org/A')
        assert back.id != old
        after = graph(m)
        after['pages'].remove('https://x.org/D')
        assert after == before

    def test_expired_entries_are_refused_and_kept(self, corpus):
        m, land, p = corpus
        remove(m, land, p['A'])
        ret = trash.restore(args(ids=str(entries(m)[0].id)),
                            now=NOW + datetime.timedelta(30))
        assert ret == 0 and entries(m)[0].payload is not None

    def test_a_renamed_tag_refuses_and_keeps_the_archive(self, corpus):
        m, land, p = corpus
        remove(m, land, p['A'])
        m.Tag.update(name='u').execute()
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 0
        assert entries(m)[0].payload is not None
        assert not m.Expression.select().where(
            m.Expression.url == 'https://x.org/A').exists()

    def test_an_unknown_archived_column_refuses(self, corpus):
        m, land, p = corpus
        m.DB.execute_sql('ALTER TABLE media ADD COLUMN extra TEXT')
        remove(m, land, p['A'])
        m.DB.execute_sql('ALTER TABLE media DROP COLUMN extra')
        assert trash.restore(args(ids=str(entries(m)[0].id)), now=NOW) == 0

    def test_one_refusal_does_not_stop_the_others(self, corpus, capsys):
        m, land, p = corpus
        remove(m, land, p['A'])
        remove(m, land, p['C'])
        first, second = entries(m)
        m.Tag.update(name='u').execute()
        ret = trash.restore(args(ids='%d,%d' % (first.id, second.id)),
                            now=NOW)
        out = capsys.readouterr().out
        assert ret == 1
        assert 'Restored: 1' in out and 'Refused: 1' in out

    @pytest.mark.sqlite_only
    def test_undecodable_text_comes_back_byte_for_byte(self, corpus):
        m, land, p = corpus
        m.DB.execute_sql("UPDATE expression SET readable = CAST(X'C3' AS TEXT)"
                         ' WHERE id = ?', (p['A'].id,))
        remove(m, land, p['A'])
        trash.restore(args(ids=str(entries(m)[0].id)), now=NOW)
        raw = m.DB.execute_sql(
            "SELECT CAST(readable AS BLOB) FROM expression WHERE url = ?",
            ('https://x.org/A',)).fetchone()[0]
        assert raw == b'\xc3'


class TestPurge:

    def test_only_expired_entries_without_ids(self, corpus):
        m, land, p = corpus
        remove(m, land, p['A'])
        assert trash.purge(args(), now=NOW + datetime.timedelta(29)) == 1
        assert entries(m)[0].payload is not None
        assert trash.purge(args(), now=NOW + datetime.timedelta(30)) == 1
        (entry,) = entries(m)
        assert entry.payload is None and entry.purged_at is not None
        assert m.RemovedLink.select().count() == 0
        assert core.add_expression(land, 'https://x.org/A') is False
        assert trash.restore(args(ids=str(entry.id)), now=NOW) == 0

    def test_ids_purge_before_the_end(self, corpus):
        m, land, p = corpus
        remove(m, land, p['A'])
        assert trash.purge(args(ids=str(entries(m)[0].id)), now=NOW) == 1
        assert entries(m)[0].payload is None
        assert m.Journal.select().where(m.Journal.action == 'purge').count() == 1


class TestEmptyTheTrash:
    """`land purge --all`: every archive, then the file given back its room."""

    @staticmethod
    def whole(expect, **kw):
        return args(**{'all': True, 'expect': str(expect), 'vacuum': False, **kw})

    @pytest.fixture()
    def full(self, corpus, monkeypatch):
        m, land, p = corpus
        remove(m, land, p['A'])
        remove(m, land, p['C'])
        for name, value in (('STEP', 1), ('HOLD', 0), ('PAUSE', 0)):
            monkeypatch.setattr(trash, name, value)
        return m, land, p

    def test_every_archive_goes_and_no_address_comes_back(self, full, capsys):
        m, land, p = full
        assert trash.purge(self.whole(2), now=NOW) == 1
        out = capsys.readouterr().out
        assert 'Purged: 2' in out
        assert [x for x in out.splitlines() if 'progress' in x] == [
            'Purge progress: 1/2 archives', 'Purge progress: 2/2 archives']
        assert all(e.payload is None and e.purged_at for e in entries(m))
        assert m.RemovedLink.select().count() == 0
        for key in 'AC':
            assert core.add_expression(land, 'https://x.org/%s' % key) is False

    def test_the_trash_of_another_land_is_kept(self, full):
        m, land, p = full
        other = m.Land.create(name='o', description='d')
        page = m.Expression.create(land=other, domain=m.Domain.get(),
                                   url='https://x.org/z', depth=0)
        ids = str(page.id)
        expect = trash.fingerprint(
            trash.impact(m.DB.connection(), other.id, [page.id]))
        trash.remove(args(name='o', ids=ids, expect=expect), now=NOW)
        assert trash.purge(self.whole(2), now=NOW) == 1
        assert [e.payload is None for e in entries(m)] == [True, True, False]

    @pytest.mark.parametrize('expect', ['3', None])
    def test_another_count_than_the_one_seen_is_refused(self, full, expect, capsys):
        m, land, p = full
        assert trash.purge(args(all=True, expect=expect), now=NOW) == 0
        assert 'Refused: ' in capsys.readouterr().out
        assert all(e.payload for e in entries(m))

    def test_all_and_ids_are_refused_together(self, full):
        m, land, p = full
        assert trash.purge(self.whole(2, ids='1'), now=NOW) == 0
        assert all(e.payload for e in entries(m))

    def test_the_file_shrinks_and_says_by_how_much(self, full, capsys):
        m, land, p = full
        for entry in entries(m):    # Bytes no engine can shorten.
            entry.payload = os.urandom(3_000_000)
            entry.save()
        assert trash.purge(self.whole(2, vacuum=True), now=NOW) == 1
        before, after = re.search(r'^Size: (\d+) -> (\d+)$', capsys.readouterr().out,
                                  re.MULTILINE).groups()
        assert int(before) > 6_000_000 > 2_000_000 > int(after)
        if ON_POSTGRESQL:
            return
        assert m.DB.execute_sql('PRAGMA freelist_count').fetchone()[0] == 0
        assert m.DB.execute_sql('PRAGMA integrity_check').fetchone()[0] == 'ok'

    @pytest.mark.sqlite_only
    @pytest.mark.parametrize("since", [None, "before", "after"])
    def test_a_file_that_keeps_its_size_says_why(self, full, capsys, monkeypatch, since):
        """A program that reads the state of before holds it, not one that came later."""
        m, land, p = full
        for entry in entries(m):
            entry.payload = os.urandom(300_000)
            entry.save()
        m.DB.execute_sql('PRAGMA busy_timeout = 100')
        other = sqlite3.connect(m.DB.database, isolation_level=None)

        def read():
            other.execute('BEGIN')
            other.execute('SELECT COUNT(*) FROM land').fetchone()

        class Watched:
            """The connection; the other program comes just after the VACUUM."""

            def __init__(self, con):
                self.con = con

            def __getattr__(self, name):
                return getattr(self.con, name)

            def execute(self, statement, *values):
                done = self.con.execute(statement, *values)
                if statement == 'VACUUM' and since == 'after':
                    read()
                return done

        compact = trash._compact
        monkeypatch.setattr(trash, '_compact', lambda con: compact(Watched(con)))
        m.DB.execute_sql('PRAGMA wal_checkpoint(TRUNCATE)')  # The file has its whole size.
        if since == 'before':
            read()
        assert trash.purge(self.whole(2, vacuum=True), now=NOW) == 1
        other.close()
        said = capsys.readouterr().out
        before, after = map(int, re.search(r'^Size: (\d+) -> (\d+)$', said, re.MULTILINE).groups())
        assert ('keeps its size' in said) == (since == 'before') == (after >= before)

    @pytest.mark.sqlite_only
    def test_the_text_index_is_merged_before_the_file_is_rewritten(self, full):
        # Removed pages stay in the index as deletions until its parts merge.
        m, land, p = full
        parts = 'SELECT COUNT(DISTINCT segid) FROM expression_fts_idx'
        assert m.DB.execute_sql(parts).fetchone()[0] > 1
        assert trash.purge(self.whole(2, vacuum=True), now=NOW) == 1
        assert m.DB.execute_sql(parts).fetchone()[0] == 1

    def test_a_base_without_text_index_is_compacted(self, full, capsys):
        m, land, p = full
        for trigger in ('ai', 'ad', 'au'):
            m.DB.execute_sql('DROP TRIGGER IF EXISTS expression_fts_' + trigger
                             + (' ON expression' if ON_POSTGRESQL else ''))
        m.DB.execute_sql('DROP TABLE expression_fts')
        assert trash.purge(self.whole(2, vacuum=True), now=NOW) == 1
        assert 'Size: ' in capsys.readouterr().out

    @pytest.mark.sqlite_only
    def test_without_room_to_compact_nothing_is_purged(self, full, monkeypatch, capsys):
        m, land, p = full
        usage = trash.shutil.disk_usage('.')
        monkeypatch.setattr(trash.shutil, 'disk_usage',
                            lambda _: usage._replace(free=1000))
        assert trash.purge(self.whole(2, vacuum=True), now=NOW) == 0
        assert 'free' in capsys.readouterr().out
        assert all(e.payload for e in entries(m))


@pytest.mark.sqlite_only
class TestWaitingLinksAreFoundByAddress:
    """A land had 1.2 million waiting links, read whole for each archive: the
    planner, without statistics on a young table, kept the index of the land."""

    @pytest.mark.parametrize('act', ['purge', 'restore'])
    def test_no_statement_reads_every_link_of_the_land(self, corpus, act):
        m, land, p = corpus
        remove(m, land, p['A'])
        con = m.DB.connection()
        seen: list = []
        con.set_trace_callback(seen.append)
        try:
            wanted = args(ids=str(entries(m)[0].id))
            assert getattr(trash, act)(wanted, now=NOW) == 1
        finally:
            con.set_trace_callback(None)
        steps = [row[3] for sql in seen
                 if 'removedlink' in sql and re.match('SELECT|DELETE', sql)
                 for row in con.execute('EXPLAIN QUERY PLAN ' + sql)]
        assert any('removedlink_source' in step for step in steps), steps
        assert any('removedlink_target' in step for step in steps), steps
        assert not [step for step in steps
                    if 'SCAN removedlink' in step
                    or 'removedlink_land_id' in step], steps


class TestCommandLine:

    def test_the_three_verbs_are_dispatched(self, corpus):
        from mwi import cli
        m, land, p = corpus
        expect = trash.fingerprint(
            trash.impact(m.DB.connection(), land.id, [p['C'].id]))
        base = {'object': 'land', 'name': 'l', 'by': None, 'by_name': None,
                'expect': expect}
        assert cli.command_run({**base, 'verb': 'remove',
                                'ids': str(p['C'].id)}) == 1
        entry = entries(m)[0].id
        assert cli.command_run({**base, 'verb': 'restore',
                                'ids': str(entry)}) == 1
        assert cli.command_run({**base, 'verb': 'purge', 'ids': None}) == 1

    def test_without_ids_remove_is_refused(self, corpus, capsys):
        assert trash.remove(args()) == 0
        assert '--ids' in capsys.readouterr().out
