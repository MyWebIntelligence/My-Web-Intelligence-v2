"""
Semantic similarity pipeline (ANN + Cross-Encoder NLI) to classify relations
between paragraphs: entailment (1), neutral (0), contradiction (-1).

Dependencies on FAISS, sentence-transformers, transformers are optional.
Falls back to brute-force recall and cosine-based heuristic classification.
"""
from __future__ import annotations

import os
import json
import math
import time
from typing import List, Tuple, Dict, Optional, Callable, Set

import settings
from . import model
from .embedding_pipeline import METHOD_VERBATIM, delete_land_pairs
from .redaction import redact_text


class NoNliModel(RuntimeError):
    """No NLI model can be loaded: there is no relation to store."""


# Cached PRAGMA result for paragraph_similarity.score_raw, declared at
# module level instead of being created on first use inside the
# function: a `global` that only ever exists after a try/NameError is
# invisible to every reader and to the type checker alike.
_PS_HAS_SCORE_RAW: Optional[bool] = None
_WARNED_NO_SCORE_RAW: bool = False


def _load_vectors_for_land(
        land: model.Land, minrel: Optional[int] = None) -> List[Tuple[int, int, List[float], str]]:
    """Load paragraph embeddings and metadata for a land.

    Args:
        land: Land object to load paragraphs from.
        minrel: Optional minimum relevance filter for expressions.

    Returns:
        List of (paragraph_id, expression_id, normalized_vector, text) tuples.

    Note:
        Vectors are L2-normalized to unit length for cosine similarity.
    """
    rows = (model.Paragraph
            .select(
                model.Paragraph.id,
                model.Paragraph.expression,
                model.Paragraph.text,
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

    data: List[Tuple[int, int, List[float], str]] = []
    for r in rows.iterator():
        try:
            vec = json.loads(r.paragraphembedding.embedding)
            # normalize to unit length for cosine/IP indexing
            n = math.sqrt(sum(x * x for x in vec)) or 1.0
            vec = [x / n for x in vec]
        except Exception:
            continue
        data.append((r.id, r.expression.id, vec, r.text))
    return data


class SimilarityIndex:
    """Abstract base class for similarity index implementations.

    Provides an interface for approximate nearest neighbor (ANN) search
    over vector embeddings, supporting both exact and approximate methods.

    Args:
        dim: Dimensionality of the vectors to be indexed.

    Attributes:
        dim: The dimensionality of vectors in the index.
    """

    def __init__(self, dim: int):
        """Initialize the similarity index with a specific vector dimension.

        Args:
            dim: Dimensionality of the vectors to be indexed.
        """
        self.dim = dim

    def add_items(self, vectors: List[List[float]]):
        """Add vectors to the index.

        Args:
            vectors: List of vector embeddings to add to the index.

        Raises:
            NotImplementedError: This method must be implemented by subclasses.
        """
        raise NotImplementedError

    def query(self, vector: List[float], top_k: int) -> Tuple[List[int], List[float]]:
        """Query the index for the k nearest neighbors of a vector.

        Args:
            vector: Query vector to search for.
            top_k: Number of nearest neighbors to return.

        Returns:
            Tuple of (indices, scores) where indices are the positions of
            the k nearest neighbors and scores are their similarity scores.

        Raises:
            NotImplementedError: This method must be implemented by subclasses.
        """
        raise NotImplementedError


class BruteForceIndex(SimilarityIndex):
    """Brute-force exact similarity index implementation.

    Performs exhaustive linear search over all vectors to find nearest
    neighbors. Suitable for small datasets or when FAISS is unavailable.

    Args:
        dim: Dimensionality of the vectors to be indexed.
        vectors: Initial list of vector embeddings to index.

    Attributes:
        vectors: The list of vector embeddings stored in the index.

    Notes:
        Assumes vectors are L2-normalized for cosine similarity computation
        via inner product.
    """

    def __init__(self, dim: int, vectors: List[List[float]]):
        """Initialize the brute-force index with initial vectors.

        Args:
            dim: Dimensionality of the vectors to be indexed.
            vectors: Initial list of vector embeddings to index.
        """
        super().__init__(dim)
        self.vectors = vectors

    def add_items(self, vectors: List[List[float]]):
        """Add vectors to the index.

        Args:
            vectors: List of vector embeddings to add to the index.
        """
        self.vectors.extend(vectors)

    def query(self, vector: List[float], top_k: int) -> Tuple[List[int], List[float]]:
        """Query the index for the k nearest neighbors of a vector.

        Performs exhaustive comparison with all indexed vectors using
        cosine similarity (inner product on normalized vectors).

        Args:
            vector: Query vector to search for.
            top_k: Number of nearest neighbors to return.

        Returns:
            Tuple of (indices, scores) where indices are the positions of
            the k nearest neighbors and scores are their cosine similarity scores.

        Notes:
            Time complexity is O(N*D) where N is the number of vectors and
            D is the dimensionality.
        """
        sims = []
        for i, v in enumerate(self.vectors):
            # cosine since vectors normalized
            sims.append((i, sum(a * b for a, b in zip(vector, v))))
        sims.sort(key=lambda x: x[1], reverse=True)
        ids = [i for i, _ in sims[:top_k]]
        scores = [s for _, s in sims[:top_k]]
        return ids, scores


def _try_faiss(dim: int, vectors: List[List[float]]) -> Optional[SimilarityIndex]:
    """Attempt to create a FAISS-based similarity index.

    Args:
        dim: Dimensionality of the vectors to be indexed.
        vectors: Initial list of vector embeddings to index.

    Returns:
        A FAISS-based SimilarityIndex instance if FAISS is available,
        None otherwise.

    Notes:
        Uses IndexFlatIP (inner product) on normalized vectors to compute
        cosine similarity. Requires the faiss library to be installed.
    """
    try:
        import faiss
    except Exception:
        return None
    # Use IP on normalized vectors = cosine
    index = faiss.IndexFlatIP(dim)
    import numpy as np
    arr = np.array(vectors, dtype='float32')
    index.add(arr)

    class _FaissIndex(SimilarityIndex):
        """FAISS-backed similarity index implementation.

        Wraps a FAISS index for efficient approximate nearest neighbor search.

        Attributes:
            index: The underlying FAISS index object.
        """

        def __init__(self):
            """Initialize the FAISS index wrapper."""
            super().__init__(dim)
            self.index = index

        def add_items(self, vectors: List[List[float]]):
            """Add vectors to the FAISS index.

            Args:
                vectors: List of vector embeddings to add to the index.
            """
            self.index.add(np.array(vectors, dtype='float32'))

        def query(self, vector: List[float], top_k: int) -> Tuple[List[int], List[float]]:
            """Query the FAISS index for the k nearest neighbors.

            Args:
                vector: Query vector to search for.
                top_k: Number of nearest neighbors to return.

            Returns:
                Tuple of (indices, scores) where indices are the positions of
                the k nearest neighbors and scores are their similarity scores.
            """
            # dists / idx, not D / I: `I` is unreadable next to `l` and
            # `1`, and the names now say what FAISS returns.
            dists, idx = self.index.search(
                np.array([vector], dtype='float32'), top_k)
            ids = idx[0].tolist()
            scores = dists[0].tolist()
            return ids, scores

    return _FaissIndex()


def _get_index(backend: str, dim: int, vectors: List[List[float]]) -> SimilarityIndex:
    """Create a similarity index based on the specified backend.

    Args:
        backend: Backend identifier ('faiss' or 'bruteforce').
        dim: Dimensionality of the vectors to be indexed.
        vectors: Initial list of vector embeddings to index.

    Returns:
        A SimilarityIndex instance using the requested backend, or
        BruteForceIndex as fallback if the requested backend is unavailable.

    Notes:
        Falls back to BruteForceIndex if FAISS is requested but not available,
        or if backend is not recognized.
    """
    b = (backend or settings.similarity_backend or 'bruteforce').lower()
    if b == 'faiss':
        idx = _try_faiss(dim, vectors)
        if idx:
            return idx
    return BruteForceIndex(dim, vectors)


_nli_predictor: Optional[Callable[[List[Tuple[str, str]]], List[Tuple[int, float]]]] = None
_nli_backend: str = ""

# The commit each proposed model is loaded at, read on
# https://huggingface.co/api/models/<name> on 2026-12-22. A name alone follows
# the repository: whoever publishes there would change the relations of a
# corpus, or the files the libraries open.
NLI_MODEL_REVISIONS = {
    'MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7':
        'b5113eb38ab63efdd7f280f8c144ea8b13f978ce',
    'typeform/distilbert-base-uncased-mnli':
        'cfa538a0fddbbd978fefe8966c1aeff7ad409c90',
}


def _nli_revision(name: str) -> Optional[str]:
    """The commit to load the model `name` at: `settings.nli_model_revisions`
    first, then `NLI_MODEL_REVISIONS`. None, and a line that says it, for a
    model of Hugging Face that neither names."""
    fixed = {**NLI_MODEL_REVISIONS, **(getattr(settings, 'nli_model_revisions', None) or {})}
    revision = fixed.get(name)
    if not revision and not os.path.isdir(name):
        print(f"NLI model {name}: no fixed revision, its latest one is loaded "
              "(settings.nli_model_revisions)", flush=True)
    return revision or None


def _get_nli_predictor() -> Callable[[List[Tuple[str, str]]], List[Tuple[int, float]]]:
    """Create and cache an NLI predictor. Loads model only once.
    Returns a callable mapping list[(premise, hypothesis)] -> list[(relation, confidence)].
    relation in {1 (entailment), 0 (neutral), -1 (contradiction)}
    """
    global _nli_predictor, _nli_backend
    if _nli_predictor is not None:
        return _nli_predictor

    name = settings.nli_model_name

    backend_pref = str(getattr(settings, 'nli_backend_preference', 'auto') or 'auto').lower()

    # Try sentence-transformers CrossEncoder first, unless preference skips it
    if backend_pref in ('auto', 'st', 'crossencoder'):
        try:
            from sentence_transformers import CrossEncoder
            print(
                f"Loading NLI CrossEncoder model: {name} (first run may download weights)…",
                flush=True)
            ce = CrossEncoder(name, num_labels=3, revision=_nli_revision(name))

            def _predict_ce(pairs: List[Tuple[str, str]]) -> List[Tuple[int, float]]:
                """Predict NLI relations using CrossEncoder.

                Args:
                    pairs: List of (premise, hypothesis) text pairs.

                Returns:
                    List of (relation, confidence) tuples where relation is
                    1 (entailment), 0 (neutral), or -1 (contradiction).
                """
                probs = ce.predict(pairs, apply_softmax=True)  # shape [N,3]
                out: List[Tuple[int, float]] = []
                if hasattr(ce, 'model') and hasattr(
                        ce.model, 'config') and hasattr(ce.model.config, 'id2label'):
                    id2label = ce.model.config.id2label
                else:
                    id2label = {0: 'entailment', 1: 'contradiction', 2: 'neutral'}
                import numpy as np
                for p in probs:
                    idx = int(np.argmax(p))
                    label = str(id2label.get(idx, 'neutral')).lower()
                    conf = float(p[idx])
                    rel = 0
                    if 'entail' in label:
                        rel = 1
                    elif 'contradict' in label:
                        rel = -1
                    out.append((rel, conf))
                return out

            _nli_predictor = _predict_ce
            _nli_backend = 'sentence-transformers'
            print("NLI model ready via sentence-transformers.", flush=True)
            return _nli_predictor
        except Exception as e:
            print(f"CrossEncoder unavailable ({redact_text(e)}); falling back to transformers.",
                  flush=True)

    # Try transformers AutoModel
    try:
        from transformers import AutoTokenizer, AutoModelForSequenceClassification
        from transformers.utils import logging as hf_logging
        import torch  # type: ignore
        # Environment safety knobs for macOS / BLAS / tokenizers
        try:
            os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        except Exception:
            pass

        # Pre-check sentencepiece requirement for some models (e.g., DeBERTa, XLM-R, ALBERT)
        lname = (name or "").lower()
        requires_spm = any(tok in lname for tok in ("deberta", "xlm", "albert"))
        if requires_spm:
            try:
                import sentencepiece  # type: ignore  # noqa: F401
            except Exception:
                fallback = getattr(settings, 'nli_fallback_model_name',
                                   'typeform/distilbert-base-uncased-mnli')
                print(
                    f"SentencePiece manquant pour le modèle '{name}'. Bascule automatique vers "
                    f"'{fallback}'.",
                    flush=True)
                name = fallback

        print(
            f"Loading NLI transformers model: {name} (first run may download weights)…",
            flush=True)
        # Force slow tokenizer to avoid Rust tokenizers segfaults on some macOS setups
        revision = _nli_revision(name)
        tok = AutoTokenizer.from_pretrained(name, revision=revision, use_fast=False)
        mdl = AutoModelForSequenceClassification.from_pretrained(name, revision=revision)
        # Force CPU to avoid MPS/GPU quirks on macOS
        device = 'cpu'
        try:
            threads = int(getattr(settings, 'nli_torch_num_threads', 1) or 1)
            torch.set_num_threads(max(1, threads))
            if hasattr(torch, 'set_num_interop_threads'):
                torch.set_num_interop_threads(max(1, threads))
            os.environ.setdefault("OMP_NUM_THREADS", str(max(1, threads)))
            os.environ.setdefault("MKL_NUM_THREADS", str(max(1, threads)))
        except Exception:
            pass
        mdl.to(device)
        mdl.eval()
        # Reduce HF warning noise (overflow tokens warnings, etc.)
        try:
            hf_logging.set_verbosity_error()
        except Exception:
            pass

        max_len = int(getattr(settings, 'nli_max_tokens', 512) or 512)

        def _predict_hf(pairs: List[Tuple[str, str]]) -> List[Tuple[int, float]]:
            """Predict NLI relations using Hugging Face transformers.

            Args:
                pairs: List of (premise, hypothesis) text pairs.

            Returns:
                List of (relation, confidence) tuples where relation is
                1 (entailment), 0 (neutral), or -1 (contradiction).

            Notes:
                Processes pairs one at a time on CPU to avoid memory issues
                and platform-specific GPU/MPS quirks.
            """
            out: List[Tuple[int, float]] = []
            with torch.no_grad():
                for a, b in pairs:
                    inputs = tok(
                        a,
                        b,
                        return_tensors='pt',
                        truncation=True,
                        padding=True,
                        max_length=max_len,
                        return_overflowing_tokens=False,
                    )
                    # keep tensors on CPU
                    logits = mdl(**inputs).logits[0]
                    probs = torch.softmax(logits, dim=-1).tolist()
                    idx = int(max(range(len(probs)), key=lambda i: probs[i]))
                    label = str(mdl.config.id2label.get(idx, 'neutral')).lower()
                    conf = float(probs[idx])
                    rel = 0
                    if 'entail' in label:
                        rel = 1
                    elif 'contradict' in label:
                        rel = -1
                    out.append((rel, conf))
            return out

        _nli_predictor = _predict_hf
        _nli_backend = 'transformers'
        print("NLI model ready via transformers (CPU).", flush=True)
        return _nli_predictor
    except Exception as e:
        print(f"Transformers NLI unavailable ({redact_text(e)}); using neutral fallback.",
              flush=True)

    # Fallback heuristic: mark all as neutral
    def _predict_fallback(pairs: List[Tuple[str, str]]) -> List[Tuple[int, float]]:
        """Fallback predictor that marks all pairs as neutral.

        Used when neither sentence-transformers nor transformers libraries
        are available.

        Args:
            pairs: List of (premise, hypothesis) text pairs.

        Returns:
            List of (0, 0.5) tuples indicating neutral relation with 50%
            confidence for all pairs.
        """
        return [(0, 0.5) for _ in pairs]

    _nli_predictor = _predict_fallback
    _nli_backend = 'fallback'
    return _nli_predictor


def run_semantic_similarity(
    land: model.Land,
    backend: Optional[str] = None,
    top_k: Optional[int] = None,
    minrel: Optional[int] = None,
    max_pairs: Optional[int] = None,
) -> int:
    """Perform semantic similarity analysis using ANN recall and NLI classification.

    Identifies semantically similar paragraph pairs using approximate nearest
    neighbor (ANN) search on embeddings, then classifies their semantic
    relationship (entailment/neutral/contradiction) using a cross-encoder NLI
    model. Results are stored in the ParagraphSimilarity table with method='nli'.

    Args:
        land: Land object containing paragraphs to analyze.
        backend: Similarity index backend ('faiss' or 'bruteforce'). If None,
            uses settings.similarity_backend.
        top_k: Number of nearest neighbors to consider per paragraph. If None,
            uses settings.similarity_top_k.
        minrel: Minimum relevance score filter for expressions. If None, includes
            all paragraphs.
        max_pairs: Maximum number of paragraph pairs to process, the closest
            ones; the verbatim pairs are not counted. If None,
            processes all candidate pairs.

    Returns:
        Number of paragraph similarity pairs written to the database.

    Raises:
        NoNliModel: When no NLI model can be loaded. The former relations stay.

    Notes:
        - Removes existing 'nli' method similarities before inserting new ones
        - Only pairs paragraphs from different expressions
        - Uses L2-normalized vectors for cosine similarity
        - Progress is reported every settings.nli_progress_every_pairs pairs
        - Results include both relation score (-1, 0, 1) and confidence
    """
    data = _load_vectors_for_land(land, minrel=minrel)
    if not data:
        delete_land_pairs(land, 'nli')
        return 0
    pid_list = [pid for pid, _, _, _ in data]
    vec_list = [vec for _, _, vec, _ in data]
    dim = len(vec_list[0])
    top_k = int(top_k or settings.similarity_top_k)
    chosen_backend = (backend or settings.similarity_backend)
    print(
        f"\n🚀 Starting NLI semantic similarity: land={land.name}, "
        f"paragraphs={len(pid_list)}, top_k={top_k}, "
        f"minrel={minrel or 0}, backend={chosen_backend}",
        flush=True,
    )
    idx = _get_index(chosen_backend, dim, vec_list)
    print("🔎 ANN index ready.", flush=True)

    # Build candidate pairs (i<j to avoid duplicates)
    pairs_idx: List[Tuple[int, int]] = []
    closeness: Dict[Tuple[int, int], float] = {}
    verbatim_rows: List[Dict] = []
    seen: Set[Tuple[int, int]] = set()
    for i, (pid_i, expr_i, vec_i, text_i) in enumerate(data):
        neighbor_ids, scores = idx.query(vec_i, top_k + 1)  # includes self at rank 0
        added = 0
        for nbr, score in zip(neighbor_ids, scores):
            if nbr == i:
                continue
            pid_j, expr_j, _, text_j = data[nbr]
            if expr_i == expr_j:
                continue
            a, b = (pid_i, pid_j) if pid_i < pid_j else (pid_j, pid_i)
            if a == b:
                continue
            if (a, b) not in seen:
                seen.add((a, b))
                if text_i == text_j:
                    # D-2: rigorously identical text. Feeding it to the
                    # Cross-Encoder buys a trivial entailment at full price,
                    # and folding it into 'nli' would hide what it really is.
                    verbatim_rows.append({
                        'source_paragraph': a,
                        'target_paragraph': b,
                        'score': 1.0,
                        'score_raw': 1.0,
                        'method': METHOD_VERBATIM,
                    })
                    continue
                pairs_idx.append((a, b))
                closeness[(a, b)] = score
                added += 1
                if added >= top_k:
                    break
        if (i + 1) % 500 == 0:
            print(
                f"  • Recall progress: {i + 1}/{len(data)} paragraphs, candidate "
                f"pairs={len(pairs_idx)}",
                flush=True)
    if max_pairs and len(pairs_idx) > max_pairs:
        # The closest pairs, not the first paragraphs of the land.
        print(f"{max_pairs} closest pairs kept out of {len(pairs_idx)} (--maxpairs)",
              flush=True)
        pairs_idx.sort(key=lambda pair: (-closeness[pair], pair))
        del pairs_idx[max_pairs:]

    # The model is loaded before anything is deleted: without one, every pair
    # would be stored as neutral in the place of the relations already computed.
    if pairs_idx:
        predictor = _get_nli_predictor()
        if _nli_backend == 'fallback':
            raise NoNliModel("no NLI model: install the ml extra, or set nli_model_name")
    delete_land_pairs(land, 'nli')
    if verbatim_rows:
        _flush_similarities(verbatim_rows)
        print(f"📎 Verbatim pairs (identical text, not scored): "
              f"{len(verbatim_rows)}", flush=True)
    print(f"📌 Candidate pairs ready: {len(pairs_idx)}", flush=True)
    if not pairs_idx:
        return len(verbatim_rows)

    # Prepare texts for NLI
    text_by_pid: Dict[int, str] = {pid: text for pid, _, _, text in data}
    batch_size = int(getattr(settings, 'nli_batch_size', 64) or 64)
    total = 0
    to_insert: List[Dict] = []
    if _nli_backend:
        print(f"🧠 NLI backend: {_nli_backend}", flush=True)
    print(f"⚖️ Scoring with NLI in batches of {batch_size}…", flush=True)
    total_pairs = len(pairs_idx)
    report_every = int(getattr(settings, 'nli_progress_every_pairs', 1000) or 1000)
    last_report = 0
    t0 = time.time()
    # Batch NLI
    for i in range(0, len(pairs_idx), batch_size):
        batch_pairs_idx = pairs_idx[i:i + batch_size]
        pairs_text = [(text_by_pid[a], text_by_pid[b]) for a, b in batch_pairs_idx]
        preds = predictor(pairs_text)
        for (a, b), (rel, conf) in zip(batch_pairs_idx, preds):
            to_insert.append({
                'source_paragraph': a,
                'target_paragraph': b,
                'score': float(rel),
                'score_raw': float(conf),
                'method': 'nli',
            })
            total += 1
        if len(to_insert) >= 5000:
            _flush_similarities(to_insert)
            to_insert = []
        processed = min(i + batch_size, total_pairs)
        if processed - last_report >= report_every:
            if getattr(settings, 'nli_show_throughput', True):
                dt = max(1e-6, time.time() - t0)
                pps = processed / dt
                remain = max(0, total_pairs - processed)
                eta = remain / pps if pps > 0 else float('inf')
                pct = 100.0 * processed / max(1, total_pairs)
                print(
                    f"  • NLI progress: {processed}/{total_pairs} "
                    f"({pct:.1f}%), {pps:.1f} pairs/s, ETA {eta:.0f}s",
                    flush=True)
            else:
                print(f"  • NLI progress: {processed}/{total_pairs}", flush=True)
            last_report = processed

    _flush_similarities(to_insert)
    # Final summary
    dt = time.time() - t0
    if total > 0 and dt > 0:
        print(
            f"✅ NLI scoring complete: {total} pairs, {dt:.1f}s, {total/dt:.1f} pairs/s",
            flush=True)
    return total + len(verbatim_rows)


def _flush_similarities(rows: List[Dict]):
    """Batch insert paragraph similarity records into the database.

    Handles backward compatibility with databases that don't have the
    score_raw column by detecting the schema and adjusting inserts accordingly.

    Args:
        rows: List of dictionaries containing paragraph similarity data.
            Each dict should have keys: source_paragraph, target_paragraph,
            score, method, and optionally score_raw.

    Notes:
        - Uses cached schema check to avoid repeated PRAGMA calls
        - Automatically falls back to row-by-row insertion if batch insert fails
        - Warns once if score_raw column is missing from the database schema
        - Uses atomic transactions for consistency
    """
    if not rows:
        return
    # Backward-compat: older DBs may miss 'score_raw'. If so, drop it on insert.
    # Cache the check to avoid repeated PRAGMA calls.
    global _PS_HAS_SCORE_RAW, _WARNED_NO_SCORE_RAW

    if _PS_HAS_SCORE_RAW is None:
        try:
            cols = [row[1] for row in model.DB.execute_sql(
                'PRAGMA table_info(paragraph_similarity)').fetchall()]
            _PS_HAS_SCORE_RAW = ('score_raw' in cols)
        except Exception:
            _PS_HAS_SCORE_RAW = True  # safe default: assume present

    ins_rows = rows
    if not _PS_HAS_SCORE_RAW:
        # Drop the unsupported key
        ins_rows = [{k: v for k, v in r.items() if k != 'score_raw'} for r in rows]
        if not _WARNED_NO_SCORE_RAW:
            print(
                "[warning] paragraph_similarity.score_raw missing; run 'python mywi.py db migrate' "
                "to add it. Inserting without confidence.",
                flush=True)
            _WARNED_NO_SCORE_RAW = True

    with model.DB.atomic():
        try:
            model.ParagraphSimilarity.insert_many(ins_rows).execute()
        except Exception:
            for r in ins_rows:
                try:
                    model.ParagraphSimilarity.create(**r)
                except Exception:
                    pass
