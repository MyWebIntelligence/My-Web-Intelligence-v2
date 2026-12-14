"""
Core Model definition
"""

from os import path
import settings
import datetime
import json
from peewee import (
    SqliteDatabase,
    Model,
    CharField,
    TextField,
    DateTimeField,
    ForeignKeyField,
    IntegerField,
    CompositeKey,
    BooleanField,
    FloatField,
    OperationalError
)

# The single pragma set. `mwi/cli.py` carried its own copy for the `--db`
# switch, so every change had to be made in two files or the two paths
# silently diverged.
SQLITE_PRAGMAS = {
    'journal_mode': 'wal',
    'cache_size': -1 * 512000,
    'foreign_keys': 1,
    # `ignore_check_constrains` (no final 't') is NOT a SQLite pragma: an
    # unknown name is silently ignored, so the line read as configuration
    # while doing nothing at all. The value stays 0, which is the default.
    'ignore_check_constraints': 0,
    # NORMAL (1), not OFF (0). Under WAL, NORMAL is the documented minimum:
    # OFF leaves the file open to corruption on a power loss or an OS crash,
    # and this database usually lives inside a cloud-sync mount. Measured on
    # APFS (2026-09-19): 20 000 batched inserts 0.59 -> 0.69 s, 2 000
    # individual commits 0.19 -> 0.32 s — +65 us per save(), against the
    # 50-5000 ms of the network fetch that precedes it.
    'synchronous': 1,
    # How long a write waits for another writer before failing with
    # "database is locked", in milliseconds. Declared rather than left to
    # the driver: the connection already waited 5000 ms (measured
    # 2026-11-26, peewee 4.1.0 connecting with its default timeout of 5 s),
    # but nothing in this file said so. A lock held longer than that fails
    # the write; see `is_lock_error` for how the commands report it.
    'busy_timeout': 5000,
}

DB = SqliteDatabase(path.join(settings.data_location, 'mwi.db'),
                    pragmas=SQLITE_PRAGMAS)


def is_lock_error(exc: BaseException) -> bool:
    """Tell a write-lock failure from every other error.

    True for a Peewee ``OperationalError`` whose message contains "locked":
    "database is locked" once ``busy_timeout`` has expired, "database table
    is locked" for a table-level conflict. `land crawl`, `land readable`,
    `land consolidate` and `land normalize` count these apart from their
    other errors, because the cause is another writer, not the page or the
    row being processed.
    """
    return isinstance(exc, OperationalError) and 'locked' in str(exc)


class BaseModel(Model):
    """Base model class for all database models.

    This class extends Peewee's Model class and provides the base database
    configuration for all models in the application. All models should inherit
    from this class to ensure they use the correct database connection.

    Attributes:
        Meta: Inner class defining database connection settings.

    Notes:
        This base model is configured to use the SQLite database with WAL mode,
        optimized cache settings, and foreign key constraints enabled.
        Every subclass declares its table name in its own Meta. Raw SQL in
        `mwi/export.py` and the API read these names, so none of them is left
        to Peewee's naming convention (its `legacy_table_names` option).
    """

    class Meta:
        """Meta configuration class for BaseModel.

        Attributes:
            database: The SQLite database instance to use for all models.
        """
        database = DB


class Land(BaseModel):
    """Research project or thematic collection model.

    A Land represents a research project or thematic collection that groups
    related web expressions. It serves as the primary organizational unit for
    web intelligence research activities.

    Attributes:
        name (CharField): Unique identifier name for the land.
        description (TextField): Detailed description of the research topic.
        lang (CharField): Language code(s) for the land. Accepts comma-separated
            list of language codes. Defaults to 'fr' (French).
        fullhtml (BooleanField): Default HTML storage policy for this land.
            When True, crawl operations store raw HTML in Expression.html
            unless explicitly overridden via --fullhtml=FALSE. Defaults to False.
        created_at (DateTimeField): Timestamp when the land was created.
            Automatically set to current datetime on creation.

    Notes:
        The name field must be unique across all lands in the database.
        Multiple languages can be specified as a comma-separated list
        (e.g., 'fr,en,de').
    """
    name = CharField(unique=True)
    description = TextField()
    lang = CharField(max_length=100, default='fr')  # Accepts comma-separated list of languages
    fullhtml = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        """Meta configuration for Land model.

        Attributes:
            table_name (str): Declared table name 'land'.
        """
        table_name = 'land'


class Domain(BaseModel):
    """Website domain model with metadata.

    Represents a unique website or domain that has been crawled. Stores
    domain-level metadata extracted from the homepage or root URL.

    Attributes:
        name (CharField): Unique domain name (e.g., 'example.com').
        http_status (CharField): HTTP status code from the last fetch attempt.
            Maximum 3 characters, nullable.
        title (TextField): Page title from the domain's homepage, nullable.
        description (TextField): Meta description from the domain's homepage,
            nullable.
        keywords (TextField): Meta keywords from the domain's homepage, nullable.
        created_at (DateTimeField): Timestamp when the domain was first added.
            Automatically set to current datetime on creation.
        fetched_at (DateTimeField): Timestamp of the last successful fetch,
            nullable.

    Notes:
        The name field must be unique across all domains.
        HTTP status codes are stored as strings to preserve leading zeros.
    """
    name = CharField(unique=True)
    http_status = CharField(max_length=3, null=True)
    title = TextField(null=True)
    description = TextField(null=True)
    keywords = TextField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)
    fetched_at = DateTimeField(null=True)

    class Meta:
        """Meta configuration for Domain model.

        Attributes:
            table_name (str): Declared table name 'domain'.
        """
        table_name = 'domain'


class Expression(BaseModel):
    """Individual web page or URL within a research land.

    Represents a single web page that has been crawled and analyzed. Contains
    metadata, content, relevance scoring, and optional LLM validation results.

    Attributes:
        land (ForeignKeyField): Reference to the parent Land. Cascade deletes
            when the land is deleted.
        url (TextField): The full URL of the expression. Indexed for performance.
        domain (ForeignKeyField): Reference to the Domain this expression belongs to.
        http_status (CharField): HTTP status code from fetch attempt. Maximum
            3 characters, indexed, nullable.
        lang (CharField): Language code(s) of the content. Accepts comma-separated
            list of language codes, nullable.
        title (CharField): Page title, nullable.
        description (TextField): Meta description or summary, nullable.
        keywords (TextField): Meta keywords or extracted key terms, nullable.
        readable (TextField): Cleaned readable content extracted by Mercury Parser
            or similar tools, nullable.
        html (TextField): Raw HTML content of the page as originally fetched.
            Stored before any cleaning (clean_html, Trafilatura). Populated
            only when --fullhtml is enabled (at land or crawl level). Nullable.
        created_at (DateTimeField): Timestamp when the expression was created.
            Automatically set to current datetime on creation.
        published_at (DateTimeField): Publication date of the content, nullable.
        fetched_at (DateTimeField): Timestamp of the last fetch. Indexed, nullable.
        approved_at (DateTimeField): Timestamp when the expression was approved
            for inclusion in research, nullable.
        readable_at (DateTimeField): Timestamp when readable content was extracted.
            Indexed, nullable.
        relevance (IntegerField): Calculated relevance score based on keyword
            matching and other heuristics, nullable.
        depth (IntegerField): Crawl depth from the seed URL, nullable.
        validllm (CharField): LLM validation verdict as 'oui' or 'non' (French).
            Maximum 3 characters, nullable.
        validmodel (CharField): OpenRouter model slug used for LLM validation.
            Maximum 100 characters, nullable.
        seorank (TextField): Raw JSON payload from SEO Rank API for this URL,
            nullable.
        fetch_method (CharField): Strategy that provided the HTML for this
            expression — one of 'aiohttp', 'curl_cffi', 'playwright',
            'archive_org'. NULL when not yet crawled or pre-cascade. Used
            for auditing the fallback cascade (sprint-403). Maximum 32
            characters, nullable.

    Notes:
        The url field is indexed for efficient lookup.
        Multiple languages can be specified as comma-separated values.
        LLM validation fields store binary verdicts and model information.
        The readable field stores cleaned content suitable for analysis.
    """
    land = ForeignKeyField(Land, backref='expressions', on_delete='CASCADE')
    url = TextField(index=True)
    # original_url: the URL as it was first observed, before normalization
    # (mwi.url_normalizer). NULL when the canonical form was already
    # canonical at insertion time. Used for provenance and retroactive
    # auditing — not used by any pipeline logic.
    original_url = TextField(null=True)
    domain = ForeignKeyField(Domain, backref='expressions')
    http_status = CharField(max_length=3, null=True, index=True)
    lang = CharField(max_length=100, null=True)  # Accepts comma-separated list of languages
    title = CharField(null=True)
    description = TextField(null=True)
    keywords = TextField(null=True)
    readable = TextField(null=True)
    html = TextField(null=True)
    created_at = DateTimeField(default=datetime.datetime.now)
    published_at = DateTimeField(null=True)
    fetched_at = DateTimeField(null=True, index=True)
    approved_at = DateTimeField(null=True)
    readable_at = DateTimeField(null=True, index=True)
    relevance = IntegerField(null=True)
    depth = IntegerField(null=True)
    # LLM validation (OpenRouter gate)
    # validllm stores 'oui'/'non' (fr) to reflect a binary verdict
    validllm = CharField(max_length=3, null=True)
    # validmodel stores the OpenRouter model slug used for the verdict
    validmodel = CharField(max_length=100, null=True)
    # seorank persists the raw JSON payload returned by the SEO Rank API for the URL
    seorank = TextField(null=True)
    # fetch_method records which strategy supplied the HTML (sprint-403 cascade audit)
    fetch_method = CharField(max_length=32, null=True)

    class Meta:
        """Composite indexes for the client read paths (MyWebClient/API).

        The single-column indexes on url, land and domain already come from
        ``url = TextField(index=True)`` and the ForeignKey defaults above.
        These composites serve the hot "list a land, filtered + sorted by
        relevance" query and the per-land aggregations; ``(land, relevance,
        id)`` also covers any bare ``WHERE land_id = ?`` via its leftmost
        prefix, so no standalone land index is needed.
        """
        table_name = 'expression'
        indexes = (
            (('land', 'relevance', 'id'), False),
            (('land', 'http_status'), False),
            (('land', 'depth'), False),
            (('land', 'domain'), False),
            (('land', 'fetch_method'), False),
        )


class ExpressionLink(BaseModel):
    """Directed link relationship between two expressions.

    Represents a hyperlink from one expression (source) to another (target).
    Used to construct the link graph for network analysis and relationship mapping.

    Attributes:
        source (ForeignKeyField): The expression containing the link. Cascade
            deletes when the source expression is deleted.
        target (ForeignKeyField): The expression being linked to. Cascade deletes
            when the target expression is deleted.
        context (TextField): Markdown paragraph of the source readable that
            contains the link, truncated to settings.link_context_max_chars.
            Nullable (sprint link-context, migration 012).
        dom (TextField): CSS-like path from the document root to the direct
            parent of the <a> tag (e.g. 'html > body > article.post > p').
            Nullable — NULL when the source HTML was not available.
        dom_html (TextField): outerHTML of the closest block-level ancestor of
            the <a> tag, truncated to settings.link_dom_html_max_chars.
            Nullable — NULL when the source HTML was not available.
        Meta: Inner class defining composite primary key and table name.

    Notes:
        The composite primary key ensures each directed link pair is unique.
        Links are directional: source -> target.
        Backref 'links_to' on source allows accessing outgoing links.
        Backref 'linked_by' on target allows accessing incoming links.
        When the same URL appears several times in a page, the first
        occurrence provides context/dom/dom_html.
    """

    class Meta:
        """Meta configuration for ExpressionLink model.

        Attributes:
            primary_key (CompositeKey): Composite key of source and target fields.
            table_name (str): Custom table name 'expressionlink'.
        """
        primary_key = CompositeKey('source', 'target')
        table_name = 'expressionlink'

    source = ForeignKeyField(Expression, backref='links_to', on_delete='CASCADE')
    target = ForeignKeyField(Expression, backref='linked_by', on_delete='CASCADE')
    # sprint link-context (migration 012) — métadonnées de localisation du lien
    context = TextField(null=True)
    dom = TextField(null=True)
    dom_html = TextField(null=True)

    # sprint body-links (migration 014) — nature structurelle du lien.
    # kind : zone du lien dans la page source, parmi body/nav/toc/reco/ref.
    #   Seul `body` appartient au reseau editorial. NULL (toutes les lignes
    #   anterieures a la migration 014) vaut `body` : on n'exclut jamais
    #   retroactivement une arete faute d'information.
    # kind_rule : la regle qui a tranche, pour l'audit scientifique.
    # origin : la jambe d'extraction qui a vu le lien (md/html/both/raw).
    #   Distincte de `kind` a dessein : melanger provenance et zone rendrait
    #   l'invariant « retenu <=> kind == body » infalsifiable.
    kind = TextField(null=True)
    kind_rule = TextField(null=True)
    origin = TextField(null=True)


class Word(BaseModel):
    """Normalized vocabulary word with lemmatization.

    Stores words with their normalized lemma form for keyword matching and
    relevance scoring. Used in conjunction with LandDictionary for land-specific
    terminology.

    Attributes:
        term (CharField): The original word form. Maximum 30 characters.
        lemma (CharField): The normalized/lemmatized form of the word.
            Maximum 30 characters.
        lang (CharField): ISO 639-1 language code used to compute the lemma
            (sprint-multilang, migration 011). The logical key is
            (term, lang): the same term yields one Word row per language,
            each carrying the lemma stemmed for that language. Defaults to
            'fr' (all pre-migration rows were stemmed in French).

    Notes:
        Lemmatization is typically performed using NLTK or similar tools.
        Words are normalized to improve keyword matching accuracy.
        The same lemma may have multiple term variations.
    """
    term = CharField(max_length=30)
    lemma = CharField(max_length=30)
    lang = CharField(max_length=10, default='fr')

    class Meta:
        """Meta configuration for Word model.

        Attributes:
            table_name (str): Declared table name 'word'.
        """
        table_name = 'word'


class LandDictionary(BaseModel):
    """Many-to-many relationship between lands and words.

    Associates specific words with research lands to create land-specific
    dictionaries. Used for relevance scoring and keyword matching within
    a particular research context.

    Attributes:
        land (ForeignKeyField): Reference to the Land. Cascade deletes when
            the land is deleted.
        word (ForeignKeyField): Reference to the Word. Cascade deletes when
            the word is deleted.
        Meta: Inner class defining composite primary key and table name.

    Notes:
        The composite primary key ensures each land-word pair is unique.
        Backref 'words' on land allows accessing all words in the dictionary.
        Backref 'lands' on word allows finding all lands using that word.
    """

    class Meta:
        """Meta configuration for LandDictionary model.

        Attributes:
            primary_key (CompositeKey): Composite key of land and word fields.
            table_name (str): Custom table name 'landdictionary'.
        """
        primary_key = CompositeKey('land', 'word')
        table_name = 'landdictionary'

    land = ForeignKeyField(Land, backref='words', on_delete='CASCADE')
    word = ForeignKeyField(Word, backref='lands', on_delete='CASCADE')


class Media(BaseModel):
    """Media content model with comprehensive analysis metadata.

    Represents media files (images, videos, audio) extracted from expressions.
    Includes detailed analysis metadata such as dimensions, colors, EXIF data,
    and two fingerprints for duplicate detection.

    Attributes:
        expression (ForeignKeyField): Reference to the parent Expression.
            Cascade deletes when the expression is deleted.
        url (TextField): URL of the media file.
        type (CharField): Media type (e.g., 'image', 'video', 'audio').
            Maximum 30 characters.
        width (IntegerField): Media width in pixels, nullable.
        height (IntegerField): Media height in pixels, nullable.
        file_size (IntegerField): File size in bytes, nullable.
        format (CharField): File format (e.g., 'JPEG', 'PNG', 'MP4').
            Maximum 10 characters, nullable.
        color_mode (CharField): Color mode (e.g., 'RGB', 'RGBA', 'L').
            Maximum 10 characters, nullable.
        dominant_colors (TextField): JSON string of dominant colors extracted
            from the media, nullable.
        has_transparency (BooleanField): Whether the media has transparency,
            nullable.
        aspect_ratio (FloatField): Width/height ratio, nullable.
        exif_data (TextField): JSON string of EXIF metadata, nullable.
        image_hash (CharField): SHA-256 of the downloaded bytes — EXACT
            duplicate detection (same file). Not a perceptual hash;
            see `perceptual_hash` for near-duplicate detection.
        perceptual_hash (CharField): 64-bit dHash, 16 hex chars, nullable.
            NEAR-duplicate detection: the same image recompressed or resized
            keeps a close fingerprint. NULL for every media analysed before
            migration 016.
            Maximum 16 characters, nullable.
        content_tags (TextField): JSON string of content tags, nullable.
        nsfw_score (FloatField): Not-safe-for-work score if analyzed, nullable.
        analyzed_at (DateTimeField): Timestamp when analysis was performed,
            nullable.
        analysis_error (TextField): Error message if analysis failed, nullable.
        websafe_colors (TextField): JSON string of web-safe colors, nullable.
        Meta: Inner class defining table name and indexes.

    Notes:
        JSON fields (dominant_colors, exif_data, content_tags, websafe_colors)
        should be serialized/deserialized using helper methods.
        image_hash is a SHA-256 of the bytes (exact duplicates);
        perceptual_hash is a dHash (near duplicates).
        Multiple indexes optimize queries on dimensions, size, hash, and analysis date.
    """
    expression = ForeignKeyField(Expression, backref='medias', on_delete='CASCADE')
    url = TextField()
    type = CharField(max_length=30)

    # Dimensions et métadonnées
    width = IntegerField(null=True)
    height = IntegerField(null=True)
    file_size = IntegerField(null=True)
    format = CharField(max_length=10, null=True)
    color_mode = CharField(max_length=10, null=True)

    # Analyse visuelle
    dominant_colors = TextField(null=True)
    has_transparency = BooleanField(null=True)
    aspect_ratio = FloatField(null=True)

    # Métadonnées avancées
    exif_data = TextField(null=True)
    image_hash = CharField(max_length=64, null=True)
    # dHash 64 bits, 16 caractères hexadécimaux. `image_hash` dit « même
    # FICHIER » (SHA-256 des octets) ; celui-ci dit « même IMAGE » — une photo
    # reprise après recompression ou redimensionnement garde une empreinte très
    # proche (distance de Hamming faible) et un SHA-256 sans rapport.
    # NULL sur tout média analysé avant la migration 016 : `land reanalyze`
    # remplit la colonne (un GET par média).
    perceptual_hash = CharField(max_length=16, null=True, index=True)

    # Analyse de contenu
    content_tags = TextField(null=True)
    nsfw_score = FloatField(null=True)

    # Traitement
    analyzed_at = DateTimeField(null=True)
    analysis_error = TextField(null=True)
    websafe_colors = TextField(null=True)

    class Meta:
        """Meta configuration for Media model.

        Attributes:
            table_name (str): Custom table name 'media'.
            indexes (tuple): Composite and single-field indexes for performance.
        """
        table_name = 'media'
        indexes = (
            (('width', 'height'), False),
            (('file_size',), False),
            (('image_hash',), False),
            (('analyzed_at',), False),
        )

    def is_conforming(self, min_width: int = 0, min_height: int = 0,
                      max_file_size: int = 0) -> bool:
        """Check if media meets specified dimension and size criteria.

        Args:
            min_width (int): Minimum width in pixels. Defaults to 0 (no limit).
            min_height (int): Minimum height in pixels. Defaults to 0 (no limit).
            max_file_size (int): Maximum file size in bytes. Defaults to 0 (no limit).

        Returns:
            bool: True if media meets all specified criteria, False otherwise.

        Notes:
            A NULL width, height or file size is unknown and is not judged:
            only the known values are compared. Pillow measures images only,
            so a video, an audio file, an SVG or a failed download keeps
            NULL dimensions; read as 0, they made every such media "too
            small".
            Returns False if conversion errors occur.
            A limit of 0 means no constraint is applied for that dimension.
        """
        try:
            width = self.width
            height = self.height
            file_size = self.file_size

            if min_width > 0 and width is not None and width < min_width:
                return False
            if min_height > 0 and height is not None and height < min_height:
                return False
            if max_file_size > 0 and file_size is not None and file_size > max_file_size:
                return False
        except (ValueError, TypeError):
            # En cas d'erreur de conversion ou de type, considérer non conforme
            return False
        return True

    def get_dominant_colors_list(self):
        """Get the list of dominant colors from the media.

        Returns:
            list: List of dominant colors as dictionaries or tuples.
                Returns empty list if no colors are stored or on JSON decode error.

        Notes:
            The dominant_colors field should be a JSON-serialized list.
            Returns empty list for invalid JSON or non-string values.
        """
        if self.dominant_colors and isinstance(self.dominant_colors, str):
            try:
                return json.loads(self.dominant_colors)
            except json.JSONDecodeError:
                return []
        return []

    def get_exif_dict(self):
        """Get the EXIF metadata dictionary from the media.

        Returns:
            dict: Dictionary containing EXIF metadata fields.
                Returns empty dictionary if no EXIF data is stored or on JSON decode error.

        Notes:
            The exif_data field should be a JSON-serialized dictionary.
            Returns empty dictionary for invalid JSON or non-string values.
            EXIF data typically includes camera settings, timestamps, GPS coordinates, etc.
        """
        if self.exif_data and isinstance(self.exif_data, str):
            try:
                return json.loads(self.exif_data)
            except json.JSONDecodeError:
                return {}
        return {}

    def get_content_tags_list(self):
        """Get the list of content tags from the media.

        Returns:
            list: List of content tags describing the media.
                Returns empty list if no tags are stored or on JSON decode error.

        Notes:
            The content_tags field should be a JSON-serialized list.
            Returns empty list for invalid JSON or non-string values.
            Content tags may include object detection, scene classification, etc.
        """
        if self.content_tags and isinstance(self.content_tags, str):
            try:
                return json.loads(self.content_tags)
            except json.JSONDecodeError:
                return []
        return []


"""
Client Model Definition
"""


class Paragraph(BaseModel):
    """Paragraph extracted from an expression for text analysis.

    Represents a text paragraph extracted from an expression's content.
    Includes deduplication via text hashing and supports semantic similarity
    analysis through embeddings.

    Attributes:
        expression (ForeignKeyField): Reference to the parent Expression.
            Indexed for efficient queries. Cascade deletes when expression is deleted.
        domain (ForeignKeyField): Reference to the Domain this paragraph originates from.
            Indexed for efficient queries. Cascade deletes when domain is deleted.
        para_index (IntegerField): Sequential index of the paragraph within the expression.
            Indexed for ordering.
        text (TextField): The actual paragraph text content.
        text_hash (CharField): SHA-256 hash of the text. Unique PER
            EXPRESSION, never globally (A11/D-1): a paragraph is an
            OCCURRENCE on a page, not a globally-owned string. The global
            UNIQUE made the first page vectorised anywhere in the database own
            that text, so the same paragraph on two pages produced one row,
            the pair was invisible to `embedding similarity`, and results
            depended on the order in which lands had been processed. The
            embedding is still computed once per (text_hash, model_name):
            occurrences share the cost, not the row.
            Maximum 64 characters, indexed; unique with the expression only.
        created_at (DateTimeField): Timestamp when the paragraph was created.
            Automatically set to current datetime on creation.
        Meta: Inner class defining custom table name.

    Notes:
        The (expression, text_hash) index keeps a page from storing a paragraph twice.
        Paragraphs are ordered within an expression using para_index.
        Used in conjunction with ParagraphEmbedding for semantic analysis.
    """
    expression = ForeignKeyField(Expression, backref='paragraphs', on_delete='CASCADE', index=True)
    domain = ForeignKeyField(Domain, backref='paragraphs', on_delete='CASCADE', index=True)
    para_index = IntegerField(index=True, help_text="Ordre du paragraphe dans l'expression")
    text = TextField()
    text_hash = CharField(
        max_length=64,
        index=True,
        help_text="SHA-256 du texte ; UNIQUE par (expression, text_hash), pas globalement")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        """Meta configuration for Paragraph model.

        Attributes:
            table_name (str): Custom table name 'paragraph'.
            indexes: unique on (expression, text_hash) -- one occurrence per
                page, several pages may carry the same text.
        """
        table_name = 'paragraph'
        indexes = (
            (('expression', 'text_hash'), True),
        )


class ParagraphEmbedding(BaseModel):
    """Semantic embedding vector for a paragraph.

    Stores the vector representation of a paragraph for semantic similarity
    analysis. Each paragraph can have one embedding associated with it.

    Attributes:
        paragraph (ForeignKeyField): Reference to the parent Paragraph.
            Unique constraint ensures one embedding per paragraph.
            Cascade deletes when paragraph is deleted.
        embedding (TextField): JSON string representation of the embedding vector.
        norm (FloatField): L2 norm of the embedding vector for optimized
            similarity calculations, nullable.
        model_name (CharField): Name of the embedding model used.
            Maximum 100 characters.
        created_at (DateTimeField): Timestamp when the embedding was created.
            Automatically set to current datetime on creation.
        Meta: Inner class defining custom table name.

    Notes:
        The embedding field stores a serialized vector (typically a list of floats).
        The norm field can be precomputed to optimize cosine similarity calculations.
        Different model_name values indicate embeddings from different models.
    """
    paragraph = ForeignKeyField(Paragraph, backref='embedding', unique=True, on_delete='CASCADE')
    embedding = TextField(help_text="Vecteur d'embedding stocké en tant que JSON string")
    norm = FloatField(null=True, help_text="Norme L2 du vecteur pour calcul de similarité optimisé")
    model_name = CharField(max_length=100)
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        """Meta configuration for ParagraphEmbedding model.

        Attributes:
            table_name (str): Custom table name 'paragraph_embedding'.
        """
        table_name = 'paragraph_embedding'


# The one index that only a migration created (003). Declared here under the
# name the migration gives it: a database built by `db setup` and one brought
# to its level by `db migrate` carry the same index, and neither has it twice.
ParagraphEmbedding.add_index(ParagraphEmbedding.model_name,
                             name='idx_pemb_model')


class ParagraphSimilarity(BaseModel):
    """Similarity relationship between two paragraphs.

    Stores computed similarity scores between pairs of paragraphs using
    various methods (e.g., cosine similarity, reranking). Supports multiple
    similarity calculation methods for the same paragraph pair.

    Attributes:
        source_paragraph (ForeignKeyField): Reference to the source Paragraph.
            Cascade deletes when paragraph is deleted.
        target_paragraph (ForeignKeyField): Reference to the target Paragraph.
            Cascade deletes when paragraph is deleted.
        score (FloatField): Final similarity score. Indexed for efficient
            retrieval of top similar paragraphs.
        score_raw (FloatField): Raw similarity score before any adjustments
            or normalization, nullable.
        method (CharField): Similarity calculation method used.
            Maximum 50 characters. Examples: 'cosine', 'cosine+rerank'.
            Defaults to 'cosine'.
        created_at (DateTimeField): Timestamp when the similarity was computed.
            Automatically set to current datetime on creation.
        Meta: Inner class defining composite primary key, table name, and indexes.

    Notes:
        The composite primary key allows the same paragraph pair to have
        multiple similarity scores using different methods.
        The (source_paragraph, score) index optimizes queries for finding
        the most similar paragraphs to a given source.
        Backref 'similar_to' on source allows finding similar paragraphs.
        Backref 'similar_from' on target allows reverse lookup.
    """
    source_paragraph = ForeignKeyField(Paragraph, backref='similar_to', on_delete='CASCADE')
    target_paragraph = ForeignKeyField(Paragraph, backref='similar_from', on_delete='CASCADE')
    score = FloatField(index=True)
    score_raw = FloatField(null=True)
    method = CharField(max_length=50, default='cosine', help_text="Ex: 'cosine', 'cosine+rerank'")
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        """Meta configuration for ParagraphSimilarity model.

        Attributes:
            table_name (str): Custom table name 'paragraph_similarity'.
            primary_key (CompositeKey): Composite key of source_paragraph,
                target_paragraph, and method fields.
            indexes (tuple): Composite index on (source_paragraph, score)
                for efficient similarity queries.
        """
        table_name = 'paragraph_similarity'
        primary_key = CompositeKey('source_paragraph', 'target_paragraph', 'method')
        indexes = (
            (('source_paragraph', 'score'), False),
        )


class Tag(BaseModel):
    """Hierarchical tag for categorizing content within a land.

    Represents a tag that can be applied to content snippets within expressions.
    Supports hierarchical organization through parent-child relationships.

    Attributes:
        land (ForeignKeyField): Reference to the parent Land this tag belongs to.
            Cascade deletes when the land is deleted.
        parent (ForeignKeyField): Reference to the parent Tag for hierarchical
            organization. Self-referential foreign key. Nullable for root tags.
            Cascade deletes when the parent tag is deleted.
        name (TextField): Display name of the tag.
        sorting (IntegerField): Sort order for displaying tags.
            Lower values appear first.
        color (CharField): Hex color code for the tag (e.g., '#FF0022').
            Maximum 7 characters including the '#' prefix.

    Notes:
        Tags can form a tree structure through the parent relationship.
        Backref 'children' on parent allows accessing child tags.
        The color field should be a valid hex color code starting with '#'.
        Sorting field allows custom ordering independent of alphabetical order.
    """
    land = ForeignKeyField(Land, backref='tags', on_delete='CASCADE')
    parent = ForeignKeyField('self', null=True, backref='children', on_delete='CASCADE')
    name = TextField()
    sorting = IntegerField()
    color = CharField(max_length=7)

    class Meta:
        """Meta configuration for Tag model.

        Attributes:
            table_name (str): Declared table name 'tag'.
        """
        table_name = 'tag'


class TaggedContent(BaseModel):
    """Content snippet associated with a tag.

    Represents a specific portion of an expression's text that has been tagged.
    Stores the exact text and character positions for precise content marking.

    Attributes:
        tag (ForeignKeyField): Reference to the Tag applied to this content.
            Cascade deletes when the tag is deleted.
        expression (ForeignKeyField): Reference to the Expression containing
            this content. Cascade deletes when the expression is deleted.
        text (TextField): The actual text content that has been tagged.
        from_char (IntegerField): Starting character position in the expression's
            content (0-indexed).
        to_char (IntegerField): Ending character position in the expression's
            content (exclusive, 0-indexed).

    Notes:
        The character positions (from_char, to_char) define a range [from_char, to_char).
        Backref 'contents' on tag allows accessing all content for a tag.
        Backref 'tagged_contents' on expression allows finding all tagged portions.
        The text field provides a denormalized copy for quick access.
    """
    tag = ForeignKeyField(Tag, backref='contents', on_delete='CASCADE')
    expression = ForeignKeyField(Expression, backref='tagged_contents', on_delete='CASCADE')
    text = TextField()
    from_char = IntegerField()
    to_char = IntegerField()

    class Meta:
        """Meta configuration for TaggedContent model.

        Attributes:
            table_name (str): Declared table name 'taggedcontent'.
        """
        table_name = 'taggedcontent'


class SearchQuery(BaseModel):
    """Search query executed by the multi-API search router.

    A SearchQuery records one invocation of `SearchRouter.search()` against
    a Land. It groups every URL returned by the configured providers and
    persists the runtime usage report (calls, errors, status) for
    reproducibility — a JOSS requirement for academic web-data collection.

    Attributes:
        land (ForeignKeyField): Parent Land. Cascade deletes when the
            Land is removed.
        query (TextField): The user-supplied search string.
        strategy (CharField): Orchestration strategy: 'fallback' or 'parallel'.
        language (CharField): ISO 639-1 language code passed to providers.
        num_requested (IntegerField): URL count requested by the user.
        num_collected (IntegerField): URL count actually persisted.
        created_at (DateTimeField): Timestamp when the query started.
        completed_at (DateTimeField): Timestamp when the router returned.
        usage_report (TextField): JSON-serialized per-provider usage report.
    """

    land = ForeignKeyField(Land, backref='search_queries', on_delete='CASCADE')
    query = TextField()
    strategy = CharField(max_length=20)
    language = CharField(max_length=5, default='fr')
    num_requested = IntegerField(default=20)
    num_collected = IntegerField(default=0)
    created_at = DateTimeField(default=datetime.datetime.now)
    completed_at = DateTimeField(null=True)
    usage_report = TextField(null=True)

    class Meta:
        """Meta configuration for SearchQuery model.

        Attributes:
            table_name (str): Declared table name 'searchquery'.
        """
        table_name = 'searchquery'


class SearchResultLog(BaseModel):
    """Individual URL returned by a provider for a SearchQuery.

    One row per distinct URL. When the same URL is returned by several
    providers, their names are concatenated in `providers`
    (e.g. ``'searxng+brave+serper'``) and the best (lowest) rank is kept.
    The `expression` FK is populated when the controller successfully
    creates an Expression in the same Land for the URL.

    Attributes:
        search_query (ForeignKeyField): The parent SearchQuery. Cascade
            deletes when the query is removed.
        url (TextField): Canonicalised URL (see ``mwi.search.utils``).
        title (TextField): Result title from the provider, nullable.
        snippet (TextField): Result snippet from the provider, nullable.
        providers (CharField): Plus-joined provider names (max 200 chars).
        rank_min (IntegerField): Best (lowest) 1-based rank across providers.
        expression (ForeignKeyField): Linked Expression in the Land. SET NULL
            on delete to preserve the search log even if the Expression is
            removed downstream. Nullable.
        created_at (DateTimeField): Insertion timestamp.

    Notes:
        Unique on (search_query, url) — same URL cannot be logged twice
        for the same SearchQuery.
    """

    search_query = ForeignKeyField(SearchQuery, backref='results', on_delete='CASCADE')
    url = TextField(index=True)
    title = TextField(null=True)
    snippet = TextField(null=True)
    providers = CharField(max_length=200)
    rank_min = IntegerField(null=True)
    expression = ForeignKeyField(Expression, null=True,
                                 backref='from_searches', on_delete='SET NULL')
    created_at = DateTimeField(default=datetime.datetime.now)

    class Meta:
        database = DB
        table_name = 'searchresultlog'
        indexes = (
            (('search_query', 'url'), True),
        )


def missing_cascades() -> list:
    """List the keys to `expression` that the database file does not cascade.

    The model declares ON DELETE CASCADE from `expressionlink`, `media`,
    `paragraph` and `taggedcontent` to `expression`, and three commands
    delete expressions counting on it (`land normalize`, `land delete
    --maxrel` and `--prune-orphans`). The declaration only holds for a table
    this model created: a table imported from an older system, or rebuilt by
    CREATE TABLE AS, has the keys its own DDL gave it, or none. This reads
    what the file holds, by `PRAGMA foreign_key_list`.

    Returns:
        list: 'table.column' for each key to `expression` that is absent
        from the file or whose ON DELETE action is not CASCADE, in the order
        of the model. Empty on a database built by `db setup`.
    """
    missing = []
    for model_class in (ExpressionLink, Media, Paragraph, TaggedContent):
        table = model_class._meta.table_name
        # Rows are (id, seq, table, from, to, on_update, on_delete, match).
        cascading = {
            row[3] for row in
            DB.execute_sql("PRAGMA foreign_key_list('%s')" % table).fetchall()
            if row[2].lower() == 'expression' and row[6].upper() == 'CASCADE'}
        for field in model_class._meta.sorted_fields:
            if (isinstance(field, ForeignKeyField)
                    and field.rel_model is Expression
                    and field.column_name not in cascading):
                missing.append('%s.%s' % (table, field.column_name))
    return missing
