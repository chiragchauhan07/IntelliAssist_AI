import sqlite3
from dataclasses import dataclass

import faiss
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from app.progress import step
from app.retrieval.embedder import Embedder
from app.retrieval.index import SessionIndexStore

SEMANTIC_THRESHOLD = 0.10
TFIDF_THRESHOLD = 0.25
MAX_RETRIEVAL_RESULTS = 4


@dataclass(frozen=True)
class RetrievalResult:
    document_id: int
    page_number: int
    start_offset: int
    end_offset: int
    text: str
    semantic_score: float
    tfidf_score: float
    semantic_rank: int
    tfidf_rank: int
    fused_rank: int


def retrieve(
    connection: sqlite3.Connection,
    session_id: str,
    query: str,
    embedder: Embedder,
    indexes: SessionIndexStore,
    semantic_threshold: float = SEMANTIC_THRESHOLD,
    tfidf_threshold: float = TFIDF_THRESHOLD,
) -> list[RetrievalResult]:
    rows = connection.execute(
        """SELECT c.id, c.document_id, c.page_number, c.start_offset,
                  c.end_offset, p.page_text
           FROM chunks AS c
           JOIN pages AS p
             ON p.document_id = c.document_id AND p.page_number = c.page_number
           JOIN documents AS d ON d.id = c.document_id
           WHERE d.session_id = ?""",
        (session_id,),
    ).fetchall()
    if not rows:
        return []

    chunk_ids = [row[0] for row in rows]
    texts = [row[5][row[3] : row[4]] for row in rows]
    text_by_id = dict(zip(chunk_ids, texts, strict=True))
    with step(
        "keyword", "Keyword search", library="scikit-learn TF-IDF", chunks=len(rows)
    ) as info:
        vectorizer = TfidfVectorizer(stop_words="english")
        document_vectors = vectorizer.fit_transform(texts)
        query_vector_tfidf = vectorizer.transform([query])
        lexical_scores = (document_vectors @ query_vector_tfidf.T).toarray().ravel()
        tfidf_by_id = dict(zip(chunk_ids, lexical_scores, strict=True))
        tfidf_order = sorted(chunk_ids, key=tfidf_by_id.get, reverse=True)

        info["score"] = float(max(lexical_scores))
    with step("semantic", "Semantic search", library="FAISS", chunks=len(rows)) as info:
        index = indexes.load(session_id)
        query_vector = np.asarray(embedder.embed([query]), dtype=np.float32).copy()
        faiss.normalize_L2(query_vector)
        semantic_scores, semantic_ids = index.search(query_vector, len(rows))
        semantic_by_id = {
            int(chunk_id): float(score)
            for chunk_id, score in zip(semantic_ids[0], semantic_scores[0], strict=True)
            if chunk_id >= 0
        }
        if set(semantic_by_id) != set(chunk_ids):
            raise RuntimeError("The session vector index does not match its chunks.")

        semantic_order = sorted(chunk_ids, key=semantic_by_id.get, reverse=True)
        info["score"] = max(semantic_by_id.values())
    with step(
        "fusion",
        "Combine rankings",
        method="Reciprocal rank fusion",
        count=min(len(rows), MAX_RETRIEVAL_RESULTS),
    ):
        semantic_ranks = {
            chunk_id: rank for rank, chunk_id in enumerate(semantic_order, 1)
        }
        tfidf_ranks = {chunk_id: rank for rank, chunk_id in enumerate(tfidf_order, 1)}
        rrf_scores = {
            chunk_id: 1 / (60 + semantic_ranks[chunk_id])
            + 1 / (60 + tfidf_ranks[chunk_id])
            for chunk_id in chunk_ids
        }
        fused_order = sorted(chunk_ids, key=rrf_scores.get, reverse=True)
    with step(
        "relevance",
        "Check relevance",
        semantic_threshold=semantic_threshold,
        keyword_threshold=tfidf_threshold,
    ) as info:
        info["passed"] = bool(
            max(semantic_by_id.values()) >= semantic_threshold
            or max(lexical_scores) >= tfidf_threshold
        )
        if not info["passed"]:
            return []
    row_by_id = {row[0]: row for row in rows}
    return [
        RetrievalResult(
            document_id=row_by_id[chunk_id][1],
            page_number=row_by_id[chunk_id][2],
            start_offset=row_by_id[chunk_id][3],
            end_offset=row_by_id[chunk_id][4],
            text=text_by_id[chunk_id],
            semantic_score=semantic_by_id[chunk_id],
            tfidf_score=float(tfidf_by_id[chunk_id]),
            semantic_rank=semantic_ranks[chunk_id],
            tfidf_rank=tfidf_ranks[chunk_id],
            fused_rank=rank,
        )
        for rank, chunk_id in enumerate(fused_order[:MAX_RETRIEVAL_RESULTS], 1)
    ]
