"""land normalize: id mapping, deterministic plan order, --limit semantics.

Sprint body-links, T1'. This ticket is NEUTRAL on the benchmark by design: it
merges duplicate NODES, which the resolution ladder already absorbed at lookup
time. Its deliverables are graph quality and a migration mapping for consumers
who reference internal ids.

The module had no direct unit test before this file: its seven private
functions were only exercised through the controller and a real database.
"""
import csv
import sqlite3

import pytest

from tests.second_connection import ON_POSTGRESQL, write

from mwi import normalize_pipeline


def _land_with_variants(fresh_db, urls, rules=None):
    """A land holding one expression per URL, plus the dedup rules."""
    model = fresh_db['model']
    core = fresh_db['core']
    controller = fresh_db['controller']
    controller.LandController.create(
        core.Namespace(name='L', desc='d', lang=['fr']))
    land = model.Land.get(model.Land.name == 'L')
    domain, _ = model.Domain.get_or_create(name='a.eu')
    made = []
    for url in urls:
        made.append(model.Expression.create(land=land, domain=domain, url=url,
                                            depth=0, relevance=1))
    return land, made


@pytest.fixture
def dedup_rules(monkeypatch):
    """force_https + strip_www + strip: the classic collision configuration."""
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                        {'force_https': True, 'strip_www': True,
                         'trailing_slash': 'strip'}, raising=False)


class TestMappingExport:

    def test_merges_are_reported_to_the_sink(self, fresh_db, dedup_rules):
        land, made = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        rows = []

        normalize_pipeline.normalize_land(land, mapping_sink=rows.append)

        assert rows, 'no mapping row emitted'
        old_ids = {r[0] for r in rows}
        assert made[1].id in old_ids or made[0].id in old_ids

    def test_a_rename_is_reported_with_equal_ids(self, fresh_db, dedup_rules):
        """old_id == new_id marks a renaming, not a merge."""
        land, made = _land_with_variants(fresh_db, ['http://www.a.eu/solo'])
        rows = []

        normalize_pipeline.normalize_land(land, mapping_sink=rows.append)

        assert rows == [(made[0].id, made[0].id, 'http://www.a.eu/solo',
                         'https://a.eu/solo')]

    def test_the_mapping_is_produced_in_dry_run(self, fresh_db, dedup_rules):
        """Its highest-value use: deciding whether to apply at all."""
        land, _ = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        rows = []

        normalize_pipeline.normalize_land(land, dry_run=True,
                                          mapping_sink=rows.append)

        assert rows

    def test_the_return_type_is_unchanged(self, fresh_db, dedup_rules):
        """Callers read counters by name; the signature must stay Dict[str,int]."""
        land, _ = _land_with_variants(fresh_db, ['http://www.a.eu/p'])

        totals = normalize_pipeline.normalize_land(land)

        assert isinstance(totals, dict)
        assert all(isinstance(v, int) for v in totals.values())

    def test_merge_rows_are_transitively_closed(self, fresh_db, dedup_rules):
        """A -> B -> C must be flattened to A -> C, never A -> B."""
        land, _ = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p', 'http://a.eu/p'])
        rows = []

        normalize_pipeline.normalize_land(land, mapping_sink=rows.append)

        merges = [r for r in rows if r[0] != r[1]]
        merged_away = {r[0] for r in merges}
        assert not merged_away & {r[1] for r in merges}


class TestDeterministicOrder:

    def test_the_plan_is_sorted_by_id(self, fresh_db, dedup_rules):
        """_collect_pairs iterates dicts; without a sort the order is a plan
        detail of SQLite, which the sprint forbids as an output dependency."""
        land, _ = _land_with_variants(
            fresh_db, ['http://www.a.eu/p{}'.format(i) for i in range(6)])

        to_rename, to_merge, _ = normalize_pipeline._collect_pairs(land)

        assert [r[0] for r in to_rename] == sorted(r[0] for r in to_rename)
        assert [m[0] for m in to_merge] == sorted(m[0] for m in to_merge)

    def test_two_runs_emit_the_same_mapping(self, fresh_db, dedup_rules):
        land, _ = _land_with_variants(
            fresh_db, ['http://www.a.eu/p{}'.format(i) for i in range(5)])
        first = []
        normalize_pipeline.normalize_land(land, dry_run=True,
                                          mapping_sink=first.append)
        second = []
        normalize_pipeline.normalize_land(land, dry_run=True,
                                          mapping_sink=second.append)

        assert first == second


class TestLimitSemantics:

    def test_limit_caps_groups_not_operations(self, fresh_db, dedup_rules):
        """Two collision groups, limit=1 -> one group fully handled."""
        land, _ = _land_with_variants(
            fresh_db, ['https://a.eu/x', 'http://www.a.eu/x',
                       'https://a.eu/y', 'http://www.a.eu/y'])

        totals = normalize_pipeline.normalize_land(land, limit=1)

        assert totals['merged'] == 1

    def test_limit_reaches_merges_even_when_renames_are_pending(
            self, fresh_db, dedup_rules):
        """The defect: renames consumed the whole budget, so the risky half of
        the pipeline -- edge remapping, backfill, cascading delete -- was
        unreachable on a slice."""
        land, _ = _land_with_variants(
            fresh_db, ['http://www.a.eu/r1', 'http://www.a.eu/r2',
                       'http://www.a.eu/r3',
                       'https://a.eu/m', 'http://www.a.eu/m'])

        totals = normalize_pipeline.normalize_land(land, limit=4)

        assert totals['merged'] >= 1

    def test_limit_zero_processes_everything(self, fresh_db, dedup_rules):
        land, _ = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p',
                       'http://www.a.eu/q'])

        totals = normalize_pipeline.normalize_land(land, limit=0)

        assert totals['merged'] + totals['renamed'] + totals['promoted'] >= 2

    def test_limit_is_not_spent_on_annotated_duplicates(self, fresh_db,
                                                        dedup_rules, capsys):
        """An annotated duplicate is kept on every run. Counted in the
        slice, as many of them at the head of the plan as `limit` took the
        whole budget each time: no merge ran and reruns never converged."""
        model = fresh_db['model']
        land, made = _land_with_variants(
            fresh_db, ['https://a.eu/a', 'http://www.a.eu/a',
                       'https://a.eu/b', 'http://www.a.eu/b',
                       'https://a.eu/c', 'http://www.a.eu/c'])
        _annotate(model, land, made[1])
        _annotate(model, land, made[3])
        capsys.readouterr()

        first = normalize_pipeline.normalize_land(land, limit=2)
        plan = capsys.readouterr().out
        second = normalize_pipeline.normalize_land(land, limit=2)

        assert (first['merged'], first['annotated_kept']) == (1, 2)
        assert (second['merged'], second['annotated_kept']) == (0, 2)
        assert [row.id for row in model.Expression.select().order_by(
            model.Expression.id)] == [row.id for row in made[:5]]
        # The plan line tells the merges that can run from the rows kept.
        assert ('  0 URLs to rename, 1 duplicates to merge'
                ' (0 collision groups), 2 annotated duplicates kept.\n'
                ) in plan


class TestControllerWiring:

    def test_mapping_out_writes_a_csv(self, fresh_db, dedup_rules, tmp_path):
        controller = fresh_db['controller']
        core = fresh_db['core']
        _land_with_variants(fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        out = str(tmp_path / 'mapping.csv')

        ret = controller.LandController.normalize(core.Namespace(
            force=True,
            name='L', dry_run=None, reset_status=None, verbose=None,
            limit=0, mapping_out=out))

        assert ret == 1
        with open(out, encoding='utf-8') as handle:
            rows = list(csv.reader(handle))
        assert rows[0] == ['old_id', 'new_id', 'old_url', 'canonical_url']
        assert len(rows) > 1

    def test_an_unwritable_path_fails_before_touching_the_database(
            self, fresh_db, dedup_rules, tmp_path):
        """A typo must cost a second, not forty minutes of merges."""
        controller = fresh_db['controller']
        core = fresh_db['core']
        model = fresh_db['model']
        _land_with_variants(fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        before = model.Expression.select().count()

        ret = controller.LandController.normalize(core.Namespace(
            force=True,
            name='L', dry_run=None, reset_status=None, verbose=None,
            limit=0, mapping_out=str(tmp_path / 'nope' / 'x.csv')))

        assert ret == 0
        assert model.Expression.select().count() == before

    def test_absent_flag_keeps_the_previous_behaviour(self, fresh_db,
                                                      dedup_rules):
        """Namespaces built without mapping_out must keep working."""
        controller = fresh_db['controller']
        core = fresh_db['core']
        _land_with_variants(fresh_db, ['http://www.a.eu/p'])

        ret = controller.LandController.normalize(core.Namespace(
            force=True,
            name='L', dry_run=None, reset_status=None, verbose=None, limit=0))

        assert ret == 1


CASCADE_KEYS = ('media_lost', 'paragraphs_lost', 'tagged_lost')


def _duplicates_with_children(fresh_db):
    """Two collision groups under `dedup_rules`, one duplicate each.

    The duplicate of `/p` carries two Media and one Paragraph, the duplicate
    of `/q` one tagged excerpt. Two duplicates on purpose: what happens to an
    annotated duplicate must not decide the Media and Paragraph counts. Two
    Media against one Paragraph on purpose too: a count taken on the wrong
    table shows.
    Returns (land, plain duplicate, annotated duplicate).
    """
    model = fresh_db['model']
    land, made = _land_with_variants(
        fresh_db, ['https://a.eu/p', 'http://www.a.eu/p',
                   'https://a.eu/q', 'http://www.a.eu/q'])
    plain, annotated = made[1], made[3]
    model.Media.create(expression=plain, url='https://a.eu/i.png', type='img')
    model.Media.create(expression=plain, url='https://a.eu/j.png', type='img')
    model.Paragraph.create(expression=plain, domain=plain.domain,
                           para_index=0, text='x', text_hash='hash_x')
    _annotate(model, land, annotated)
    return land, plain, annotated


def _annotate(model, land, expression):
    """One tagged excerpt on `expression`."""
    tag = model.Tag.create(land=land, name='t', sorting=0, color='#000000')
    return model.TaggedContent.create(tag=tag, expression=expression,
                                      text='x', from_char=0, to_char=1)


def _row_counts(model):
    return {table.__name__: table.select().count()
            for table in (model.Expression, model.ExpressionLink, model.Media,
                          model.Paragraph, model.TaggedContent)}


def _simulate(fresh_db, capsys):
    """Output of `land normalize --dry-run` on land `L`, and its return."""
    capsys.readouterr()
    ret = fresh_db['controller'].LandController.normalize(
        fresh_db['core'].Namespace(name='L', dry_run='TRUE'))
    return capsys.readouterr().out, ret


class TestDryRunCascadeCounts:
    """A simulation left the three cascade counters at 0 and printed them:
    the operator read "Cascade-deleted Media: 0" on a land whose real run
    then deleted media. The simulation follows the real run: the annotated
    duplicate is kept by both (see TestAnnotatedDuplicates), so no tagged
    excerpt is lost and none is announced."""

    def test_dry_run_counts_what_the_merge_would_delete(self, fresh_db,
                                                        dedup_rules):
        land, _, _ = _duplicates_with_children(fresh_db)

        simulated = normalize_pipeline.normalize_land(land, dry_run=True)
        applied = normalize_pipeline.normalize_land(land)

        assert [simulated[k] for k in CASCADE_KEYS] == [2, 1, 0]
        assert [applied[k] for k in CASCADE_KEYS] == [2, 1, 0]
        assert simulated['annotated_kept'] == applied['annotated_kept'] == 1

    def test_controller_prints_the_counts(self, fresh_db, dedup_rules,
                                          capsys):
        _duplicates_with_children(fresh_db)

        out, ret = _simulate(fresh_db, capsys)

        assert ret == 1, out
        assert 'Would renamed: 0, merged: 1' in out
        assert '  Cascade-deleted Media: 2\n' in out
        assert '  Cascade-deleted Paragraph: 1\n' in out
        assert '  Cascade-deleted TaggedContent: 0\n' in out

    def test_dry_run_does_not_print_link_counts_it_did_not_compute(
            self, fresh_db, dedup_rules, capsys):
        """The remapping is not simulated: four lines at 0 said it was."""
        model = fresh_db['model']
        _, plain, _ = _duplicates_with_children(fresh_db)
        other = model.Expression.get(model.Expression.url == 'https://a.eu/q')
        model.ExpressionLink.create(source=other, target=plain)

        out, _ = _simulate(fresh_db, capsys)

        assert 'Links remapped' not in out
        assert 'Links dropped' not in out
        assert 'not simulated' in out

    def test_a_real_run_still_prints_the_link_counts(self, fresh_db,
                                                     dedup_rules, capsys):
        """Guard, green before and after: the four link lines of a real run
        are not touched."""
        model = fresh_db['model']
        _, plain, _ = _duplicates_with_children(fresh_db)
        other = model.Expression.get(model.Expression.url == 'https://a.eu/q')
        model.ExpressionLink.create(source=other, target=plain)
        capsys.readouterr()

        ret = fresh_db['controller'].LandController.normalize(
            fresh_db['core'].Namespace(force=True, name='L'))

        out = capsys.readouterr().out
        assert ret == 1, out
        assert '  Links remapped (incoming): 1\n' in out
        assert '  Links dropped  (incoming): 0\n' in out
        assert '  Links remapped (outgoing): 0\n' in out
        assert '  Links dropped  (outgoing): 0\n' in out
        assert 'not simulated' not in out

    def test_dry_run_deletes_nothing(self, fresh_db, dedup_rules):
        """Guard, green before and after: counting is a read."""
        model = fresh_db['model']
        land, _, _ = _duplicates_with_children(fresh_db)
        before = _row_counts(model)

        normalize_pipeline.normalize_land(land, dry_run=True)

        assert _row_counts(model) == before
        assert before['Expression'] == 4


class TestAnnotatedDuplicates:
    """A merge deleted the duplicate and, by CASCADE, its tagged excerpts:
    manual annotations that nothing recomputes. A duplicate that carries one
    is left as it is, in both modes, and counted."""

    def test_an_annotated_duplicate_is_kept_and_counted(self, fresh_db,
                                                        dedup_rules):
        model = fresh_db['model']
        land, plain, annotated = _duplicates_with_children(fresh_db)
        holder = model.Expression.get(model.Expression.url == 'https://a.eu/q')
        other = model.Expression.get(model.Expression.url == 'https://a.eu/p')
        # A merge would drop the first as a self-loop and remap the second.
        model.ExpressionLink.create(source=holder, target=annotated)
        model.ExpressionLink.create(source=annotated, target=other)

        totals = normalize_pipeline.normalize_land(land)

        assert [excerpt.expression_id
                for excerpt in model.TaggedContent.select()] == [annotated.id]
        kept = model.Expression.get_or_none(
            model.Expression.id == annotated.id)
        assert kept is not None
        assert kept.url == 'http://www.a.eu/q'
        assert sorted((link.source_id, link.target_id)
                      for link in model.ExpressionLink.select()) == sorted(
            [(holder.id, annotated.id), (annotated.id, other.id)])
        assert totals['annotated_kept'] == 1
        assert totals['tagged_lost'] == 0
        # The other duplicate, which carries no excerpt, is merged as before.
        assert totals['merged'] == 1
        assert model.Expression.get_or_none(
            model.Expression.id == plain.id) is None

    def test_an_excerpt_written_after_the_plan_stops_the_merge(
            self, fresh_db, dedup_rules, monkeypatch):
        """Another writer stores an excerpt on the duplicate between the
        plan and the merge. The merge counts again before it writes
        anything: the row, its link and the new excerpt stay."""
        model = fresh_db['model']
        land, made = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p',
                       'https://a.eu/s'])
        duplicate, citing = made[1], made[2]
        model.ExpressionLink.create(source=citing, target=duplicate)
        tag = model.Tag.create(land=land, name='t', sorting=0,
                               color='#000000')

        real_atomic = model.DB.atomic
        written = []

        def atomic_after_another_writer(*args, **kwargs):
            """Between the plan and the transaction of the merge."""
            if not written:
                written.append(1)
                write(model.DB.database,
                      "INSERT INTO taggedcontent (tag_id, expression_id, text,"
                      " from_char, to_char) VALUES (?, ?, 'x', 0, 1)",
                      (tag.id, duplicate.id))
            return real_atomic(*args, **kwargs)

        monkeypatch.setattr(model.DB, "atomic", atomic_after_another_writer)
        totals = normalize_pipeline.normalize_land(land)

        assert [excerpt.expression_id
                for excerpt in model.TaggedContent.select()] == [duplicate.id]
        assert model.Expression.get_or_none(
            model.Expression.id == duplicate.id) is not None
        assert [(link.source_id, link.target_id)
                for link in model.ExpressionLink.select()] == [
            (citing.id, duplicate.id)]
        assert (totals['merged'], totals['annotated_kept'],
                totals['tagged_lost'], totals['skipped']) == (0, 1, 0, 0)

    def test_an_excerpt_written_during_the_merge_fails_it(
            self, fresh_db, dedup_rules, monkeypatch):
        """Guard: the count is a read of the merge transaction itself. Once
        it is taken, an excerpt committed by another writer makes SQLite
        refuse the delete: the merge fails on a lock error. PostgreSQL makes
        that writer wait from the start of the merge, which goes through.
        Neither loses an excerpt that was written."""
        model = fresh_db['model']
        land, made = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        duplicate = made[1]
        tag = model.Tag.create(land=land, name='t', sorting=0,
                               color='#000000')
        refused = []
        real_backfill = normalize_pipeline._backfill_if_empty

        def backfill_after_another_writer(*args, **kwargs):
            """Called after the count and before the delete."""
            try:
                write(model.DB.database,
                      "INSERT INTO taggedcontent (tag_id, expression_id, text,"
                      " from_char, to_char) VALUES (?, ?, 'x', 0, 1)",
                      (tag.id, duplicate.id), timeout=0.2)
            except sqlite3.OperationalError as exc:
                refused.append(str(exc))
            return real_backfill(*args, **kwargs)

        monkeypatch.setattr(normalize_pipeline, '_backfill_if_empty',
                            backfill_after_another_writer)

        totals = normalize_pipeline.normalize_land(land)

        if ON_POSTGRESQL:
            assert len(refused) == 1 and "locked" in refused[0]
            assert model.TaggedContent.select().count() == 0
            assert (totals['merged'], totals['skipped'],
                    totals['lock_errors']) == (1, 0, 0)
            return
        assert refused == []
        assert [excerpt.expression_id
                for excerpt in model.TaggedContent.select()] == [duplicate.id]
        assert model.Expression.get_or_none(
            model.Expression.id == duplicate.id) is not None
        assert (totals['merged'], totals['skipped'],
                totals['lock_errors']) == (0, 1, 1)

    def test_dry_run_announces_the_skip(self, fresh_db, dedup_rules, capsys):
        land, _, _ = _duplicates_with_children(fresh_db)

        out, ret = _simulate(fresh_db, capsys)
        simulated = normalize_pipeline.normalize_land(land, dry_run=True)

        assert ret == 1, out
        assert '  Merges skipped (annotated duplicate): 1\n' in out
        assert 'Would renamed: 0, merged: 1' in out
        assert simulated['annotated_kept'] == 1
        assert simulated['merged'] == 1

    def test_a_real_run_prints_the_skip_line_and_succeeds(
            self, fresh_db, dedup_rules, capsys):
        """A kept duplicate is an outcome, not a failure: the command keeps
        its success code."""
        _duplicates_with_children(fresh_db)
        capsys.readouterr()

        ret = fresh_db['controller'].LandController.normalize(
            fresh_db['core'].Namespace(force=True, name='L'))

        out = capsys.readouterr().out
        assert '  Merges skipped (annotated duplicate): 1\n' in out
        assert 'Done. renamed: 0, merged: 1' in out
        assert ret == 1, out

    @pytest.mark.parametrize('dry_run', [True, False])
    def test_the_mapping_omits_a_skipped_merge(self, fresh_db, dedup_rules,
                                               dry_run):
        """The mapping tells a consumer which ids went away: a row for a
        merge that does not happen would send it to the wrong node."""
        land, plain, _ = _duplicates_with_children(fresh_db)
        rows = []

        normalize_pipeline.normalize_land(land, dry_run=dry_run,
                                          mapping_sink=rows.append)

        assert [row[0] for row in rows] == [plain.id]

    @pytest.mark.parametrize('dry_run', [True, False])
    def test_verbose_names_the_kept_duplicate(self, fresh_db, dedup_rules,
                                              capsys, dry_run):
        """A count alone does not say which row to look at."""
        land, _, _ = _duplicates_with_children(fresh_db)
        capsys.readouterr()

        normalize_pipeline.normalize_land(land, dry_run=dry_run, verbose=True)

        out = capsys.readouterr().out
        assert '  KEEP http://www.a.eu/q' in out
        assert 'MERGE http://www.a.eu/q' not in out
        assert 'MERGE http://www.a.eu/p' in out

    def test_a_promoted_group_keeps_its_annotated_variant(self, fresh_db,
                                                          dedup_rules):
        """No row holds the canonical URL: the winner (smallest id, all else
        equal) is renamed to it and the annotated variant keeps its URL."""
        model = fresh_db['model']
        land, made = _land_with_variants(
            fresh_db, ['http://www.a.eu/p', 'http://a.eu/p'])
        _annotate(model, land, made[1])

        totals = normalize_pipeline.normalize_land(land)

        assert model.TaggedContent.select().count() == 1
        assert {row.id: row.url for row in model.Expression.select()} == {
            made[0].id: 'https://a.eu/p', made[1].id: 'http://a.eu/p'}
        assert (totals['renamed'], totals['merged'],
                totals['annotated_kept']) == (1, 0, 1)

    def test_an_unannotated_duplicate_still_merges(self, fresh_db,
                                                   dedup_rules, capsys):
        """Guard, green before and after: an excerpt on the canonical row
        does not hold the merge back, and stays on that row."""
        model = fresh_db['model']
        land, made = _land_with_variants(
            fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        _annotate(model, land, made[0])
        capsys.readouterr()

        ret = fresh_db['controller'].LandController.normalize(
            fresh_db['core'].Namespace(force=True, name='L'))

        out = capsys.readouterr().out
        assert ret == 1, out
        assert 'Done. renamed: 0, merged: 1' in out
        assert 'Merges skipped' not in out
        assert [row.id for row in model.Expression.select()] == [made[0].id]
        assert [excerpt.expression_id
                for excerpt in model.TaggedContent.select()] == [made[0].id]
