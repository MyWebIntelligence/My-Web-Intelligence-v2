-- The text index of a PostgreSQL corpus as `db setup` made it before migration 019.
-- Full text. The words are those of the FTS5 index of SQLite: folded to lower
-- case without accents, cut at every character that is neither letter nor digit.
-- `db reindex` runs this part again, down to the next line of this kind.

CREATE TABLE IF NOT EXISTS "expression_fts" (
    "rowid" BIGINT PRIMARY KEY,
    "document" TSVECTOR NOT NULL
);
CREATE INDEX IF NOT EXISTS "expression_fts_document" ON "expression_fts" USING gin ("document");

CREATE OR REPLACE FUNCTION mwi_fold(content TEXT) RETURNS TEXT
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT btrim(regexp_replace(lower(regexp_replace(
        normalize(coalesce(content, ''), NFD), '[\u0300-\u036f]+', '', 'g') COLLATE pg_c_utf8),
        '[^[:alnum:]]+', ' ', 'g'))
$$;

-- The mark between two fields is a word no search can ask for: it keeps a
-- phrase from running over the end of a title into the description.
CREATE OR REPLACE FUNCTION mwi_words(title TEXT, description TEXT, readable TEXT) RETURNS TSVECTOR
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT to_tsvector('pg_catalog.simple', mwi_fold(title)) || '|:1'::tsvector
        || to_tsvector('pg_catalog.simple', mwi_fold(description)) || '|:1'::tsvector
        || to_tsvector('pg_catalog.simple', mwi_fold(readable))
$$;

-- A document of words holds at most 1 MB. A page past it keeps the start of
-- its text findable, 250 000 characters or the half as often as needed, and a
-- warning says how much. The text itself is whole.
CREATE OR REPLACE FUNCTION mwi_document(title TEXT, description TEXT, readable TEXT) RETURNS TSVECTOR
    LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
    kept INTEGER := 2147483647;
BEGIN
    LOOP
        BEGIN
            RETURN mwi_words(left(title, kept), left(description, kept), left(readable, kept));
        EXCEPTION WHEN program_limit_exceeded THEN
            kept := least(kept / 2, 250000);
        END;
        RAISE WARNING 'Text index: a page of % characters is findable by its first % only',
            length(readable), kept;
    END LOOP;
END $$;

-- The search of the interface, written for FTS5: "word" "word"* "a phrase".
-- Every term is required. A term without letter or digit asks nothing. What is
-- outside the quotes is refused, and never left out.
CREATE OR REPLACE FUNCTION mwi_query(asked TEXT) RETURNS TSQUERY
    LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
    term TEXT[];
    words TEXT[];
    phrase TEXT;
    result TEXT;
BEGIN
    IF regexp_replace(asked, '"(?:[^"]|"")*"\*?', '', 'g') ~ '\S' THEN
        RAISE EXCEPTION 'syntax error in the search: each term goes between double quotes'
            USING ERRCODE = 'syntax_error';
    END IF;
    FOR term IN SELECT regexp_matches(asked, '"((?:[^"]|"")*)"(\*?)', 'g') LOOP
        words := array_remove(string_to_array(mwi_fold(term[1]), ' '), '');
        CONTINUE WHEN cardinality(words) = 0;
        SELECT string_agg(quote_literal(word)
                   || CASE WHEN rank = cardinality(words) AND term[2] = '*' THEN ':*' ELSE '' END,
                   ' <-> ' ORDER BY rank)
            INTO phrase FROM unnest(words) WITH ORDINALITY AS w(word, rank);
        result := concat_ws(' & ', result, '(' || phrase || ')');
    END LOOP;
    RETURN coalesce(result, '')::tsquery;
END $$;

CREATE OR REPLACE FUNCTION mwi_index_page() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM expression_fts WHERE rowid = OLD.id;
        RETURN NULL;
    END IF;
    INSERT INTO expression_fts (rowid, document)
        VALUES (NEW.id, mwi_document(NEW.title, NEW.description, NEW.readable))
    ON CONFLICT (rowid) DO UPDATE SET document = excluded.document;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER "expression_fts_ai" AFTER INSERT ON "expression"
    FOR EACH ROW EXECUTE FUNCTION mwi_index_page();
CREATE OR REPLACE TRIGGER "expression_fts_ad" AFTER DELETE ON "expression"
    FOR EACH ROW EXECUTE FUNCTION mwi_index_page();
CREATE OR REPLACE TRIGGER "expression_fts_au" AFTER UPDATE OF title, description, readable ON "expression"
    FOR EACH ROW WHEN (OLD.title IS DISTINCT FROM NEW.title
        OR OLD.description IS DISTINCT FROM NEW.description
        OR OLD.readable IS DISTINCT FROM NEW.readable)
    EXECUTE FUNCTION mwi_index_page();
