"""
Embedding pipeline: paragraph splitting, embeddings generation, similarity computation.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
import re
from array import array
from collections import Counter, defaultdict
from typing import Any, DefaultDict, Dict, Iterable, Iterator, List, Sequence, Tuple, TypeVar

import numpy as np
import requests
from peewee import SQL, IntegrityError, fn

import settings
from . import model

# D-2: pairs of RIGOROUSLY IDENTICAL text are not dropped from the similarity
# output, they are written under their own method. Folding them into `cosine`
# would drown real proximities -- one "Subscribe to our newsletter" block
# repeated over n pages yields C(n,2) pairs at 1.0. Keeping them under a
# distinct method lets the researcher choose, at analysis time, between
# verbatim circulation and semantic proximity. `ParagraphSimilarity` already
# carries `method` in its composite key, so both natures coexist with no
# extra migration.
METHOD_VERBATIM = 'verbatim'

#: A passage to compare: its number, its page, the number of its text, its vector.
_Passage = Tuple[int, int, str, Sequence[float]]

#: An empty vector as an older version kept it: the only text of a vector that is none.
_NO_VECTOR = '[]'

#: What PostgreSQL keeps of a vector: so many numbers at most, each on 32 bits.
_MOST_NUMBERS = 16_000
_LARGEST_NUMBER = 3.4028234663852886e38

_Key = TypeVar('_Key')

PROVIDERS = ('fake', 'http', 'openai', 'mistral', 'gemini', 'huggingface', 'ollama')


class Misconfigured(ValueError):
    """A setting the provider cannot be asked with."""


def _timeout() -> float:
    """The seconds a provider has to answer: a model served on the machine may take
    longer than a page to crawl, to load first, then to read a long passage."""
    return getattr(settings, 'embed_timeout', 120)  # absent from an older settings.py


def _clean_text(s: str) -> str:
    """Clean and normalize text by collapsing whitespace.

    Args:
        s: Input text string to clean.

    Returns:
        Normalized string with collapsed whitespace and trimmed edges.
    """
    return re.sub(r"\s+", " ", (s or "").strip())


def split_into_paragraphs(expression: model.Expression) -> List[str]:
    """Split expression.readable into normalized paragraphs.

    Args:
        expression: Expression object containing readable text content.

    Returns:
        List of normalized paragraph strings that meet length criteria.

    Rules:
        - Split on blank lines (two or more newlines)
        - Trim whitespace, collapse internal spaces
        - Filter by min/max length from settings
        - Falls back to whole text if no paragraphs meet criteria
    """
    if not expression.readable:
        return []
    text = expression.readable
    # Split on multiple newlines
    raw_parts = re.split(r"\n\s*\n+", text)

    parts: List[str] = []
    for chunk in raw_parts:
        t = _clean_text(chunk)
        if not t:
            continue
        if len(t) < settings.embed_min_paragraph_chars:
            continue
        if len(t) > settings.embed_max_paragraph_chars:
            continue
        parts.append(t)
    # Fallback: if nothing passed the filters, take the whole cleaned text (trim to max)
    if not parts:
        whole = _clean_text(text)
        if len(whole) > settings.embed_max_paragraph_chars:
            whole = whole[:settings.embed_max_paragraph_chars]
        # Force at least one paragraph if any content exists, even if below min length
        if len(whole) > 0:
            parts = [whole]
    return parts


def _fake_embed(texts: List[str]) -> List[List[float]]:
    """Generate deterministic local embeddings for testing/offline mode.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of normalized embedding vectors (64 dimensions).

    Note:
        Maps characters to hash-based buckets and normalizes to unit length.
        Deterministic for testing purposes.
    """
    dim = 64
    vecs: List[List[float]] = []
    for t in texts:
        arr = [0.0] * dim
        for ch in t.lower():
            idx = (ord(ch) * 1315423911) % dim
            arr[idx] += 1.0
        # L2 normalize
        norm = math.sqrt(sum(v * v for v in arr)) or 1.0
        vecs.append([v / norm for v in arr])
    return vecs


def _listed(answer: Any, name: str) -> List[Dict[str, Any]]:
    """The objects an answer lists under this name.

    Raises:
        requests.RequestException: If it lists none so: some services tell an
            error in an answer that looks like a success.
    """
    found = answer.get(name) if isinstance(answer, dict) else None
    if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
        raise requests.RequestException(f'the answer has no list of vectors ("{name}")')
    return found


def _one_each(vectors: List[Any], asked: int) -> List[Any]:
    """These vectors, one for each text, in the order of the texts.

    Raises:
        requests.RequestException: If there are more or fewer: given to the
            wrong text, a vector would look like a good one.
    """
    if len(vectors) != asked:
        raise requests.RequestException(
            f"{len(vectors)} vectors for {asked} texts, and nothing tells whose they are")
    return vectors


def _in_order(items: List[Dict[str, Any]], asked: int) -> List[List[float]]:
    """The vectors of an answer that numbers them (`index`), in the order of the texts.

    Always as many as the texts: the answer may come in another order, or leave
    one out, whose vector is then empty. Their order stands only when none has
    a number and each text has its own.

    Raises:
        requests.RequestException: If nothing tells whose a vector is.
    """
    places: List[Any] = [item.get("index") for item in items]
    if len(items) == asked and all(place is None for place in places):
        places = list(range(asked))
    # The type first: a number may be anything, even what no set can hold.
    if not items or not all(
            type(place) is int and 0 <= place < asked for place in places) or (
            len(set(places)) < len(items)):
        raise requests.RequestException(
            f"{len(items)} vectors for {asked} texts, and nothing tells whose they are")
    ordered: List[List[float]] = [[] for _ in range(asked)]
    for place, item in zip(places, items):
        ordered[place] = item.get("embedding") or []
    return ordered


def _http_headers() -> Dict[str, str]:
    """The headers of the settings: a mapping, or its JSON text.

    Raises:
        Misconfigured: If they cannot be read. Their value is not told: it
            usually holds a key.
    """
    headers = settings.embed_http_headers or {}
    if isinstance(headers, str):
        try:
            headers = json.loads(headers)
        except ValueError:
            headers = None
    if not isinstance(headers, dict):
        raise Misconfigured("embed_http_headers is neither a mapping nor the JSON text of one")
    try:
        for name, value in headers.items():
            if value is None:  # The way to ask `requests` for none of its own.
                continue
            requests.utils.check_header_validity((name, value))
            for part, letters in ((name, 'ascii'), (value, 'latin-1')):
                if isinstance(part, str):
                    part.encode(letters)
    except (requests.RequestException, UnicodeError):  # Either would show the value.
        raise Misconfigured("embed_http_headers holds a name or a value that cannot be sent:"
                            " a space at its start, an end of line, a letter that no header"
                            " takes, or no text") from None
    return dict(headers)


def _http_embed(texts: List[str]) -> List[List[float]]:
    """Call a generic HTTP embedding API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from the API.

    Raises:
        Misconfigured: If embed_api_url is not configured, or
            embed_http_headers cannot be read.
        requests.HTTPError: If the API request fails.

    Note:
        Expects JSON response: {"data": [{"index": 0, "embedding": [...]}, ...]},
        where "index" may be missing from all of them.
    """
    if not settings.embed_api_url:
        raise Misconfigured("embed_api_url is not configured")
    payload = {"model": settings.embed_model_name, "input": texts}
    resp = requests.post(
        settings.embed_api_url,
        json=payload,
        headers=_http_headers(),
        timeout=_timeout())
    resp.raise_for_status()
    return _in_order(_listed(resp.json(), "data"), len(texts))


def _openai_embed(texts: List[str]) -> List[List[float]]:
    """Generate embeddings using OpenAI API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from OpenAI.

    Raises:
        requests.HTTPError: If the API request fails.
    """
    base = (settings.embed_openai_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base}/embeddings"
    headers = {
        "Authorization": f"Bearer {settings.embed_openai_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"model": settings.embed_model_name, "input": texts}
    resp = requests.post(url, json=payload, headers=headers, timeout=_timeout())
    resp.raise_for_status()
    return _in_order(_listed(resp.json(), "data"), len(texts))


def _mistral_embed(texts: List[str]) -> List[List[float]]:
    """Generate embeddings using Mistral AI API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from Mistral AI.

    Raises:
        requests.HTTPError: If the API request fails.
    """
    base = (settings.embed_mistral_base_url or "https://api.mistral.ai/v1").rstrip("/")
    url = f"{base}/embeddings"
    headers = {
        "Authorization": f"Bearer {settings.embed_mistral_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"model": settings.embed_model_name, "input": texts}
    resp = requests.post(url, json=payload, headers=headers, timeout=_timeout())
    resp.raise_for_status()
    return _in_order(_listed(resp.json(), "data"), len(texts))


_GEMINI_KEY_HEADER = "x-goog-api-key"


class _GeminiSession(requests.Session):
    """Keep the key from the host a redirection leads to: `requests` does it
    for the `Authorization` header of the other providers, not for this one."""

    def rebuild_auth(self, prepared_request: requests.PreparedRequest,
                     response: requests.Response) -> None:
        if self.should_strip_auth(str(response.request.url), str(prepared_request.url)):
            prepared_request.headers.pop(_GEMINI_KEY_HEADER, None)
        super().rebuild_auth(prepared_request, response)


def _gemini_embed(texts: List[str]) -> List[List[float]]:
    """Generate embeddings using Google Gemini API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from Gemini.

    Raises:
        requests.RequestException: If the API request fails, or gives another
            number of vectors than of texts.

    Note:
        Uses batchEmbedContents endpoint for multiple inputs.
    """
    # Use batchEmbedContents for multiple inputs
    base = (settings.embed_gemini_base_url
            or "https://generativelanguage.googleapis.com/v1beta"
            ).rstrip("/")
    model_name = settings.embed_model_name
    # If caller passes short model name, prepend 'models/'
    if not model_name.startswith("models/"):
        model_name = f"models/{model_name}"
    url = f"{base}/{model_name}:batchEmbedContents"
    reqs = []
    for t in texts:
        reqs.append({
            "model": model_name,
            "content": {"parts": [{"text": t}]}
        })
    payload: Dict[str, Any] = {"requests": reqs}
    headers = {_GEMINI_KEY_HEADER: settings.embed_gemini_api_key}
    with _GeminiSession() as session:
        resp = session.post(url, json=payload, headers=headers, timeout=_timeout())
    resp.raise_for_status()
    embeddings = _listed(resp.json(), "embeddings")
    # each item: {"values": [..]}
    return _one_each([item.get("values") or [] for item in embeddings], len(texts))


def _huggingface_embed(texts: List[str]) -> List[List[float]]:
    """Generate embeddings using HuggingFace Inference API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from HuggingFace.

    Raises:
        requests.RequestException: If the API request fails, or gives anything
            else than one vector for each text.

    Note:
        One text may have its vector alone, not in a list.
    """
    base = (settings.embed_hf_base_url or "https://api-inference.huggingface.co/models").rstrip("/")
    model_name = settings.embed_model_name
    url = f"{base}/{model_name}"
    headers = {
        "Authorization": f"Bearer {settings.embed_hf_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"inputs": texts}
    resp = requests.post(url, json=payload, headers=headers, timeout=_timeout())
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data and isinstance(data[0], (int, float)):
        data = [data]
    # A model without pooling gives a vector for each token: none is that of the text.
    # `_embed_texts` refuses them.
    if not isinstance(data, list):
        raise requests.RequestException("the answer has no list of vectors")
    return _one_each([[] if vec is None else vec for vec in data], len(texts))


def _ollama_embed(texts: List[str]) -> List[List[float]]:
    """Generate embeddings using Ollama local API.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from Ollama.

    Raises:
        requests.HTTPError: If the API request fails.

    Note:
        Processes texts sequentially as Ollama API accepts one text per call.
    """
    base = (settings.embed_ollama_base_url or "http://localhost:11434").rstrip("/")
    url = f"{base}/api/embeddings"
    out: List[List[float]] = []
    for t in texts:
        payload = {"model": settings.embed_model_name, "prompt": t}
        resp = requests.post(url, json=payload, timeout=_timeout())
        resp.raise_for_status()
        answer = resp.json()
        if not isinstance(answer, dict) or "embedding" not in answer:
            raise requests.RequestException('the answer has no vector ("embedding")')
        out.append(answer["embedding"] or [])
    return out


def _embed_texts(texts: List[str]) -> List[List[float]]:
    """The vectors of the configured provider: as many as texts, in their order.

    One may be empty, when the provider has none for this text.

    Raises:
        Misconfigured: If a setting cannot be used.
        requests.RequestException: If no answer comes, or one that cannot be used.
    """
    try:
        vectors = _ask(texts)
    except (Misconfigured, requests.RequestException):
        raise
    except ValueError as exc:  # An integer of thousands of digits is not even read.
        raise requests.RequestException(f"the answer cannot be read: {exc}") from exc
    for vec in vectors:
        fault = _fault(vec)
        if fault:
            raise requests.RequestException(f"a vector of the answer {fault}")
    return vectors


def _fault(vec: Any) -> str | None:
    """Why a vector of an answer cannot be kept; None when it can.

    A vector kept is never asked again: a wrong one would stay.
    """
    if not isinstance(vec, list):
        return "is not a list of numbers"
    if len(vec) > _MOST_NUMBERS:
        return f"has {len(vec)} numbers, {_MOST_NUMBERS} at most"
    for value in vec:
        if isinstance(value, bool):  # An int for Python.
            return f"holds a boolean ({value})"
        if not isinstance(value, (int, float)):
            return f"holds what is not a number ({value!r:.20})"
        if isinstance(value, float) and not math.isfinite(value):
            return f"holds {value}, which is no number"
        if abs(value) > _LARGEST_NUMBER:
            return f"holds a number too large for PostgreSQL ({value!r:.20})"
    return None


def _readable(content: str) -> 'array[float] | None':
    """The numbers of a vector kept as text; None when it cannot be read."""
    try:
        vec = array('d', json.loads(content))
    except (TypeError, ValueError, OverflowError):
        return None
    # NaN, an infinity, or numbers whose squares no float holds: no score can be given.
    return vec if math.isfinite(sum(x * x for x in vec)) else None


def comparable_vectors(
        found: Iterable[Tuple[_Key, str]]) -> List[Tuple[_Key, 'array[float]']]:
    """Of these (key, vector kept as text), those that can be compared with each other.

    The others are counted aloud. The length of the most vectors is the one
    compared; between equals, that of the first.
    """
    read: List[Tuple[_Key, 'array[float]']] = []
    unreadable = null = 0
    for key, content in found:
        vec = _readable(content)
        if vec is None:
            unreadable += 1
        elif not sum(x * x for x in vec):  # Empty or of zeros, or as good as: no direction.
            null += 1
        else:
            read.append((key, vec))
    if unreadable:
        print(f"[embedding similarity] {unreadable} vector(s) unreadable, left out")
    if null:
        print(f"[embedding similarity] {null} vector(s) empty or of zeros, left out")
    if not read:
        return read
    length = Counter(len(vec) for _, vec in read).most_common(1)[0][0]
    kept = [item for item in read if len(item[1]) == length]
    if len(kept) < len(read):
        print(f"[embedding similarity] {len(read) - len(kept)} vector(s) of another length "
              f"than {length}, left out")
    return kept


def _ask(texts: List[str]) -> List[List[float]]:
    """Route embedding requests to the configured provider.

    Args:
        texts: List of text strings to embed.

    Returns:
        List of embedding vectors from the configured provider.

    Note:
        Provider is determined by settings.embed_provider.
        Supported providers: fake, http, openai, mistral, gemini,
        huggingface, ollama. An unknown name raises Misconfigured: a typo must
        not pass invented vectors off as those of a model.
    """
    provider = (settings.embed_provider or 'fake').lower()
    if provider == 'fake':
        return _fake_embed(texts)
    elif provider == 'http':
        return _http_embed(texts)
    elif provider == 'openai':
        return _openai_embed(texts)
    elif provider == 'mistral':
        return _mistral_embed(texts)
    elif provider == 'gemini':
        return _gemini_embed(texts)
    elif provider == 'huggingface':
        return _huggingface_embed(texts)
    elif provider == 'ollama':
        return _ollama_embed(texts)
    raise Misconfigured(f"Unknown embedding provider: {settings.embed_provider} "
                        f"(one of {', '.join(PROVIDERS)})")


def _number(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def generate_embeddings_for_paragraphs(
        land: model.Land, limit_expressions: int | None = None,
        max_texts: int | None = None) -> Tuple[int, int]:
    """Create Paragraph rows from readable content and generate embeddings.

    Args:
        land: Land object containing expressions to process.
        limit_expressions: Optional limit on number of expressions to split.
            It bounds no cost: every paragraph of the land without a vector
            is then taken.
        max_texts: Optional budget, in distinct texts sent to the provider.
            The paragraphs beyond it wait for the next run.

    Returns:
        Tuple of (paragraphs_created, embeddings_created) counts.

    Note:
        Creates Paragraph entries with text hash deduplication, then
        generates embeddings for paragraphs missing them in batches.
    """
    # Select expressions of the land with readable content
    expr_query = model.Expression.select().where(
        (model.Expression.land == land) & (model.Expression.readable.is_null(False))
    )
    if limit_expressions and limit_expressions > 0:
        expr_query = expr_query.limit(limit_expressions)

    expr_query = expr_query.order_by(model.Expression.id)

    paragraphs_created = 0
    embeddings_created = 0

    # Create Paragraph rows: ONE OCCURRENCE PER PAGE (A11/D-1). The key is
    # (expression, text_hash), not text_hash alone — a paragraph is something
    # a page carries, not a string the database owns.
    for expr in expr_query:
        paras = split_into_paragraphs(expr)
        pidx = 0
        for ptxt in paras:
            pidx += 1
            # A server keeps no zero byte: the same number, on both engines.
            kept = ptxt.replace('\x00', '\ufffd')
            th = _number(kept)
            if '\ufffd' in kept and not model.Paragraph.select().where(
                    model.Paragraph.expression == expr,
                    model.Paragraph.text_hash == th).exists():
                # Numbered with its zero byte, before: the same passage, with its vector.
                # In a corpus copied since to a server, the text no longer shows it.
                for former in (ptxt, kept.replace('\ufffd', '\x00')):
                    if model.Paragraph.update(text_hash=th).where(
                            model.Paragraph.expression == expr,
                            model.Paragraph.text_hash == _number(former)).execute():
                        break
            paragraph, created = model.Paragraph.get_or_create(
                expression=expr,
                text_hash=th,
                defaults={
                    'domain': expr.domain,
                    'para_index': pidx,
                    'text': ptxt,
                }
            )
            if created:
                paragraphs_created += 1

    if model.on_postgresql():
        from . import vectors
        vectors.install(model.DB.connection())
        with model.DB.atomic('IMMEDIATE'):
            searched = vectors.prepare(model.DB.connection())

    # Generate embeddings for paragraphs missing them
    # Collect paragraphs without embedding for this land. Asked passage by passage:
    # a list of all that have one would make SQLite read every vector of the corpus.
    kept = model.ParagraphEmbedding.select(SQL('1')).where(
        (model.ParagraphEmbedding.paragraph == model.Paragraph.id) &
        (model.ParagraphEmbedding.embedding != _NO_VECTOR))
    q = (model.Paragraph
         .select(model.Paragraph.id, model.Paragraph.text,
                 model.Paragraph.text_hash)
         .join(model.Expression)
         .where((model.Expression.land == land) &
                ~fn.EXISTS(kept))
         .order_by(model.Paragraph.id)
         )
    sent = 0

    def persist() -> int:
        nonlocal sent
        created, asked = _persist_embeddings(
            batch_ids, batch, batch_hashes,
            None if max_texts is None else max_texts - sent)
        sent += asked
        return created

    batch: List[str] = []
    batch_ids: List[int] = []
    batch_hashes: List[str] = []
    for row in q.iterator():
        batch.append(row.text)
        batch_ids.append(row.id)
        batch_hashes.append(row.text_hash)
        if len(batch) >= settings.embed_batch_size:
            embeddings_created += persist()
            batch, batch_ids, batch_hashes = [], [], []
    if batch:
        embeddings_created += persist()

    if model.on_postgresql() and searched:
        vectors.index(model.DB.connection())

    print(f"[embedding generate] {sent} texts sent, {q.count()} paragraphs without a vector")
    return paragraphs_created, embeddings_created


def _known_vectors(hashes: List[str], length: int | None) -> Dict[str, Tuple[str, float]]:
    """Return {text_hash: (embedding_json, norm)} already computed for these texts.

    One query joining ParagraphEmbedding to Paragraph, filtered on the CURRENT
    model: a vector produced by another model must never be reused (A11).

    This is what keeps "one occurrence per page" cheap. Occurrences share the
    embedding COST — the provider is called once per distinct text — while each
    one keeps its own row (ParagraphEmbedding.paragraph is unique).

    A vector of another length than ``length`` is not given again: its copy would
    be the latest kept, and refuse all that the model gives now.
    """
    if not hashes:
        return {}
    known: Dict[str, Tuple[str, float]] = {}
    rows = (model.ParagraphEmbedding
            .select(model.ParagraphEmbedding.embedding,
                    model.ParagraphEmbedding.norm,
                    model.Paragraph.text_hash)
            .join(model.Paragraph,
                  on=(model.ParagraphEmbedding.paragraph == model.Paragraph.id))
            .where((model.Paragraph.text_hash.in_(list(set(hashes)))) &
                   (model.ParagraphEmbedding.model_name ==
                    settings.embed_model_name) &
                   (model.ParagraphEmbedding.embedding != _NO_VECTOR)))
    for row in rows.iterator():
        if length and len(_readable(row.embedding) or ()) != length:
            continue
        known.setdefault(row.paragraph.text_hash,
                         (row.embedding, row.norm or 1.0))
    return known


def _kept_length() -> int | None:
    """The length of the latest vector kept for the current model; None without one.

    The latest: an odd one of long ago would refuse all that the model gives now.
    """
    rows = (model.ParagraphEmbedding
            .select(model.ParagraphEmbedding.id, model.ParagraphEmbedding.embedding)
            .where((model.ParagraphEmbedding.model_name == settings.embed_model_name) &
                   (model.ParagraphEmbedding.embedding != _NO_VECTOR))
            .order_by(model.ParagraphEmbedding.id.desc())
            .limit(1))
    # One row a query: the driver of PostgreSQL loads all that a query gives.
    row = rows.first()
    while row is not None:
        vec = _readable(row.embedding)
        if vec:
            return len(vec)
        row = rows.where(model.ParagraphEmbedding.id < row.id).first()
    return None


def _persist_embeddings(ids: List[int], texts: List[str], hashes: List[str],
                        max_texts: int | None = None) -> Tuple[int, int]:
    """Generate and persist embeddings for a paragraph batch.

    Args:
        ids: List of paragraph IDs.
        texts: List of corresponding text strings.
        hashes: List of corresponding text hashes.
        max_texts: At most so many texts sent to the provider.

    Returns:
        Number of embedding records created, number of texts sent.

    Note:
        Computes L2 norm and stores embeddings as JSON in database.
        A text already vectorised with the same model is NOT sent to the
        provider again; its stored vector is copied onto the new occurrence.
        A paragraph deleted while the provider answered, or that another
        command has just served, is left out: the others are kept.
    """
    length = _kept_length()
    known = _known_vectors(hashes, length)
    # One text per missing hash (a batch can carry the same text twice).
    todo: Dict[str, str] = {}
    for h, text in zip(hashes, texts):
        if h not in known:
            todo.setdefault(h, text)
    if max_texts is not None:
        todo = dict(list(todo.items())[:max_texts])

    if todo:
        # As many vectors as texts: each provider sees to it, or refuses its answer.
        # An empty vector is none: kept, it would never be asked for again.
        vectors = _embed_texts(list(todo.values()))
        for vec in filter(None, vectors):
            length = length or len(vec)
            if len(vec) != length:  # Before any is kept: the answer is refused whole.
                raise requests.RequestException(
                    f"a vector of the answer has {len(vec)} numbers, those of the model "
                    f"{settings.embed_model_name} have {length} (embedding reset)")
        for h, vec in zip(list(todo), vectors):
            if not vec:
                continue
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            known[h] = (json.dumps(vec), norm)

    created = 0
    with model.DB.atomic():
        for pid, h in zip(ids, hashes):
            item = known.get(h)
            if item is None:
                continue
            payload, norm = item
            held = model.ParagraphEmbedding.get_or_none(model.ParagraphEmbedding.paragraph == pid)
            if held is None or held.embedding == _NO_VECTOR:
                try:
                    with model.DB.atomic():
                        if held is not None:  # An empty vector, kept by an older version.
                            held.delete_instance()
                        model.ParagraphEmbedding.create(
                            paragraph=pid,
                            embedding=payload,
                            norm=norm,
                            model_name=settings.embed_model_name,
                        )
                except IntegrityError:
                    continue
                created += 1
    return created, len(todo)


def land_vector_models(land: model.Land) -> List[str]:
    """Names of the models that gave the vectors of a land, in order.

    The vectors of two models have neither the same dimension nor the same
    axes: their cosine says nothing.
    """
    rows = (model.ParagraphEmbedding
            .select(model.ParagraphEmbedding.model_name)
            .join(model.Paragraph)
            .join(model.Expression)
            .where(model.Expression.land == land)
            .distinct())
    return sorted(row.model_name or 'unknown' for row in rows)


def delete_land_pairs(land: model.Land, method: str) -> None:
    """Delete every pair of a land that a run of `method` writes again.

    The whole land, not the paragraphs the run loads: under --minrel, the
    pairs of the pages left out would stay, computed under other options. A
    subquery, not a list of ids, which meets SQLite's limit on parameters.
    """
    paragraphs = (model.Paragraph
                  .select(model.Paragraph.id)
                  .join(model.Expression)
                  .where(model.Expression.land == land))
    model.ParagraphSimilarity.delete().where(
        (model.ParagraphSimilarity.source_paragraph.in_(paragraphs)) &
        (model.ParagraphSimilarity.method.in_([method, METHOD_VERBATIM]))
    ).execute()


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two vectors.

    Args:
        a: First embedding vector.
        b: Second embedding vector.

    Returns:
        Cosine similarity score between -1 and 1.

    Note:
        Normalizes vectors during computation if not already normalized.
    """
    # a and b expected normalized or will be normalized during compute
    dot = sum(x * y for x, y in zip(a, b))
    # in case they are not normalized
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def compute_paragraph_similarities(
    land: model.Land,
    threshold: float | None = None,
    method: str | None = None,
    top_k: int | None = None,
    lsh_bits: int | None = None,
    minrel: int | None = None,
    max_pairs: int | None = None,
) -> int:
    """Compute pairwise cosine similarities and store pairs above threshold.

    Args:
        land: Land object containing paragraphs to compare.
        threshold: Minimum similarity score to store (default from settings).
        method: Similarity computation method (default from settings).
        top_k: Optional limit on similarity pairs per source paragraph.
        lsh_bits: Number of LSH bits for cosine_lsh method.
        minrel: Minimum expression relevance filter.
        max_pairs: Maximum total similarity pairs to keep: the best ones.
            They are held in memory until the end of the run.

    Returns:
        Number of similarity pairs inserted.

    Note:
        Clears existing similarities for the land before computing.
        Supports 'cosine' and 'cosine_lsh' methods.
    """
    thr = float(threshold if threshold is not None else settings.embed_similarity_threshold)
    meth = (method or settings.embed_similarity_method or 'cosine')

    # Load paragraphs with embeddings for this land (optionally filter by min relevance)
    rows = (model.Paragraph
            .select(
                model.Paragraph.id,
                model.Paragraph.expression,
                model.Paragraph.text_hash,
                model.ParagraphEmbedding.embedding,
            )
            .join(model.Expression)
            .switch(model.Paragraph)
            .join(model.ParagraphEmbedding,
                  on=(model.ParagraphEmbedding.paragraph
                      == model.Paragraph.id))
            .where(model.Expression.land == land)
            .order_by(model.Paragraph.id)
            )
    if isinstance(minrel, int) and minrel > 0:
        rows = rows.where(model.Expression.relevance >= minrel)
    data: List[_Passage] = [
        (*key, vec) for key, vec in comparable_vectors(
            ((r.id, r.expression.id, r.text_hash), r.paragraphembedding.embedding)
            for r in rows.iterator())]

    # Clear existing similarities for this land to avoid duplicates. The
    # verbatim rows are produced by the same run, so they are cleared with it.
    delete_land_pairs(land, meth)

    # Select compute strategy
    algo = (meth or 'cosine').lower()
    if algo == 'cosine_lsh':
        total = _compute_similarities_lsh(
            data,
            thr,
            meth,
            top_k=top_k,
            lsh_bits=lsh_bits or 16,
            max_pairs=max_pairs)
    else:
        total = _compute_similarities_bruteforce(data, thr, meth, top_k=top_k, max_pairs=max_pairs)

    # Make the split visible without an SQL query: on lands full of repeated
    # boilerplate the verbatim volume is what you have to bound (--maxpairs).
    if data:
        verbatim = (model.ParagraphSimilarity
                    .select()
                    .join(model.Paragraph,
                          on=(model.ParagraphSimilarity.source_paragraph
                              == model.Paragraph.id))
                    .join(model.Expression)
                    .where((model.Expression.land == land) &
                           (model.ParagraphSimilarity.method == METHOD_VERBATIM))
                    .count())
        print(f"{total - verbatim} paires {meth}, {verbatim} paires {METHOD_VERBATIM}")
    return total


class _PairWriter:
    """Write the pairs of a run, and under a cap only the best ones.

    Without a cap the pairs go to the base as they come, in batches. With
    one, the best are held in memory until the end: the verbatim pairs
    first, then the highest scores, the lowest numbers between equals. The
    order of the paragraphs decides nothing.
    """

    _BATCH = 5000

    def __init__(self, method: str, max_pairs: int | None) -> None:
        self.method = method
        self.cap = max_pairs or None
        self.seen = 0
        self.held: List[Tuple[bool, float, int, int]] = []

    def add(self, source: int, target: int, score: float | None = None) -> None:
        """Offer a pair; without a score, its two texts are identical."""
        pair = (score is None, 1.0 if score is None else score, -source, -target)
        self.seen += 1
        if self.cap is None:
            self.held.append(pair)
            if len(self.held) >= self._BATCH:
                self._flush()
        elif len(self.held) < self.cap:
            heapq.heappush(self.held, pair)
        else:
            heapq.heappushpop(self.held, pair)

    def close(self) -> int:
        """Write what is held; the number of pairs written by the run."""
        if self.cap is None:
            self._flush()
            return self.seen
        kept = len(self.held)
        if self.seen > kept:
            print(f"{kept} best pairs kept out of {self.seen} (--maxpairs)")
        self.held.sort(reverse=True)
        self._flush()
        return kept

    def _flush(self) -> None:
        for start in range(0, len(self.held), self._BATCH):
            _flush_similarity_inserts([
                {'source_paragraph': -source, 'target_paragraph': -target,
                 'score': score, 'score_raw': 1.0, 'method': METHOD_VERBATIM}
                if verbatim else
                {'source_paragraph': -source, 'target_paragraph': -target,
                 'score': score, 'method': self.method}
                for verbatim, score, source, target
                in self.held[start:start + self._BATCH]])
        self.held = []


#: Scores held at once by a comparison: 200 MB in single precision.
_CELLS = 50_000_000

#: What single precision may take from a score. A candidate is judged on its exact one.
_MARGIN = 1e-4


def _candidates(data: List[_Passage], thr: float) -> Iterator[List[int]]:
    """For each passage, the later ones whose score may reach the threshold."""
    n = len(data)
    if len({len(item[3]) for item in data}) > 1:
        yield from (list(range(i + 1, n)) for i in range(n))
        return
    unit = np.empty((n, len(data[0][3]) if data else 0), dtype=np.float32)
    for i, item in enumerate(data):
        vec = np.array(item[3], dtype=np.float64)
        unit[i] = vec / (np.linalg.norm(vec) or 1.0)
    step = max(1, _CELLS // max(n, 1))
    for start in range(0, n, step):
        scores = unit[start:start + step] @ unit[start:].T
        for row, line in enumerate(scores):
            near = np.flatnonzero(line[row + 1:] >= thr - _MARGIN)
            yield (near + start + row + 1).tolist()


def _compare(data: List[_Passage], thr: float, top_k: int | None, pairs: Any) -> None:
    """Offer to `pairs` every pair of passages of two pages at or above the threshold."""
    # D-2: identical text. The vectors are identical by construction, so the
    # score is not worth computing.
    same: DefaultDict[str, List[int]] = defaultdict(list)
    for j in range(len(data) - 1, -1, -1):
        same[data[j][2]].append(j)
    for i, near in enumerate(_candidates(data, thr)):
        pid_i, expr_i, hash_i, vec_i = data[i]
        twins = same[hash_i]
        twins.pop()  # Itself: the later ones stay, the nearest last.
        for j in reversed(twins):
            if data[j][1] != expr_i:
                pairs.add(pid_i, data[j][0])
        candidates: List[Tuple[float, int]] = []  # (score, target_pid)
        for j in near:
            pid_j, expr_j, hash_j, vec_j = data[j]
            if expr_i == expr_j or hash_i == hash_j:
                continue
            score = _cosine(vec_i, vec_j)
            if score >= thr:
                candidates.append((score, pid_j))
        if top_k and len(candidates) > top_k:
            candidates.sort(key=lambda x: x[0], reverse=True)
            candidates = candidates[:top_k]
        for score, pid_j in candidates:
            pairs.add(pid_i, pid_j, score)


def _compute_similarities_bruteforce(
    data: List[_Passage], thr: float, meth: str,
    top_k: int | None, max_pairs: int | None
) -> int:
    """Compute similarities between all the passages.

    Args:
        data: The passages with their vectors.
        thr: Minimum similarity threshold.
        meth: Method name to store.
        top_k: Optional limit on pairs per source paragraph.
        max_pairs: Optional cap on the pairs kept, the best ones.

    Returns:
        Number of similarity pairs created.
    """
    pairs = _PairWriter(meth, max_pairs)
    _compare(data, thr, top_k, pairs)
    return pairs.close()


def _compute_similarities_lsh(
    data: List[_Passage], thr: float, meth: str,
    top_k: int | None, lsh_bits: int, max_pairs: int | None
) -> int:
    """Compute similarities using LSH (Locality-Sensitive Hashing).

    Args:
        data: List of (paragraph_id, expression_id, embedding_vector) tuples.
        thr: Minimum similarity threshold.
        meth: Method name to store.
        top_k: Optional limit on pairs per source paragraph.
        lsh_bits: Number of hash bits for bucketization.
        max_pairs: Optional cap on the pairs kept, the best ones.

    Returns:
        Number of similarity pairs created.

    Note:
        Uses random hyperplanes for LSH signatures, then performs
        brute-force comparison within each bucket.
    """
    import random
    random.seed(42)
    if not data:
        return 0
    dim = len(data[0][3])
    # Generate random hyperplanes
    planes: List[List[float]] = []
    for _ in range(lsh_bits):
        # Simple Rademacher vectors {-1, +1}
        v = [1.0 if random.random() > 0.5 else -1.0 for _ in range(dim)]
        planes.append(v)

    def signature(vec: Sequence[float]) -> int:
        sig = 0
        for b, plane in enumerate(planes):
            # dot(vec, plane) sign
            dot = 0.0
            for x, y in zip(vec, plane):
                dot += x * y
            if dot >= 0:
                sig |= (1 << b)
        return sig

    # Bucketize by signature
    buckets: DefaultDict[int, List[_Passage]] = defaultdict(list)
    for item in data:
        buckets[signature(item[3])].append(item)

    pairs = _PairWriter(meth, max_pairs)
    # An identical text lands in the same bucket by construction.
    for items in buckets.values():
        _compare(items, thr, top_k, pairs)

    return pairs.close()


def _flush_similarity_inserts(rows: List[Dict]):
    """Persist similarity pairs to database with batch insert.

    Args:
        rows: List of dictionaries containing similarity pair data.

    Note:
        A pair already there is left as it is (`insert_pairs`).
    """
    if not rows:
        return
    # Group by column set: cosine rows carry no score_raw, verbatim rows do
    # (D-2), and insert_many builds its INSERT from one shape at a time.
    groups: Dict[tuple, List[Dict]] = {}
    for r in rows:
        groups.setdefault(tuple(sorted(r.keys())), []).append(r)
    with model.DB.atomic():
        for group in groups.values():
            insert_pairs(group)


#: Pairs per INSERT: six columns each, under the 32 766 values SQLite binds.
_PAIRS_PER_INSERT = 5000


def insert_pairs(rows: List[Dict]) -> None:
    """Insert similarity pairs of one shape; a pair already there is left.

    A page deleted since the paragraphs were read refuses the batch (foreign
    key): its own pairs are then left out, one savepoint each, and the others
    are kept. Any other error goes up: a batch must not vanish unsaid.
    """
    for start in range(0, len(rows), _PAIRS_PER_INSERT):
        batch = rows[start:start + _PAIRS_PER_INSERT]
        try:
            with model.DB.atomic():
                model.ParagraphSimilarity.insert_many(batch).on_conflict_ignore().execute()
        except IntegrityError:
            for row in batch:
                try:
                    with model.DB.atomic():
                        model.ParagraphSimilarity.create(**row)
                except IntegrityError:
                    pass
