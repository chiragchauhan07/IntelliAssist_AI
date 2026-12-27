from dataclasses import dataclass

import faiss
import numpy as np
from psycopg import Connection
from sklearn.feature_extraction.text import TfidfVectorizer

from app.progress import step
from app.retrieval.embedder import Embedder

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


def _ranks(scores: np.ndarray) -> np.ndarray:
    order = (-scores).argsort(kind="stable")
    ranks = np.empty_like(order)
    ranks[order] = np.arange(1, len(scores) + 1)
    return ranks


def retrieve(
    connection: Connection,
    user_id: str,
    query: str,
    embedder: Embedder,
    semantic_threshold: float = SEMANTIC_THRESHOLD,
    tfidf_threshold: float = TFIDF_THRESHOLD,
) -> list[RetrievalResult]:
    rows = connection.execute(
        """SELECT c.embedding,c.document_id,c.page_number,c.start_offset,
                  c.end_offset,substring(p.page_text from c.start_offset + 1
                                         for c.end_offset - c.start_offset)
           FROM chunks c JOIN pages p USING (user_id,document_id,page_number)
           WHERE c.user_id=%s ORDER BY c.document_id,c.page_number,c.start_offset""",
        (user_id,),
    ).fetchall()
    if not rows:
        return []

    texts = [row[5] for row in rows]
    with step(
        "keyword", "Keyword search", library="scikit-learn TF-IDF", chunks=len(rows)
    ) as info:
        vectorizer = TfidfVectorizer(stop_words="english")
        document_vectors = vectorizer.fit_transform(texts)
        keywords = (
            (document_vectors @ vectorizer.transform([query]).T).toarray().ravel()
        )
        info["score"] = float(keywords.max())
    with step("semantic", "Semantic search", library="FAISS", chunks=len(rows)) as info:
        vectors = np.asarray([row[0] for row in rows], dtype=np.float32)
        index = faiss.IndexFlatIP(vectors.shape[1])
        index.add(vectors)
        query_vector = np.asarray(embedder.embed([query]), dtype=np.float32).copy()
        faiss.normalize_L2(query_vector)
        scores, ids = index.search(query_vector, len(rows))
        semantic = np.empty(len(rows), dtype=np.float32)
        semantic[ids[0]] = scores[0]
        info["score"] = float(semantic.max())
    with step(
        "fusion",
        "Combine rankings",
        method="Reciprocal rank fusion",
        count=min(len(rows), MAX_RETRIEVAL_RESULTS),
    ):
        semantic_ranks = _ranks(semantic)
        keyword_ranks = _ranks(keywords)
        fusion = 1 / (60 + semantic_ranks) + 1 / (60 + keyword_ranks)
        top = (-fusion).argsort(kind="stable")[:MAX_RETRIEVAL_RESULTS]
    with step(
        "relevance",
        "Check relevance",
        semantic_threshold=semantic_threshold,
        keyword_threshold=tfidf_threshold,
    ) as info:
        info["passed"] = bool(
            float(semantic.max()) >= semantic_threshold
            or float(keywords.max()) >= tfidf_threshold
        )
        if not info["passed"]:
            return []

    return [
        RetrievalResult(
            *rows[i][1:],
            semantic_score=float(semantic[i]),
            tfidf_score=float(keywords[i]),
            semantic_rank=int(semantic_ranks[i]),
            tfidf_rank=int(keyword_ranks[i]),
            fused_rank=rank,
        )
        for rank, i in enumerate(top, 1)
    ]
