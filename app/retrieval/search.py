import re
from dataclasses import dataclass
from pathlib import PurePath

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
class Passage:
    document_id: int
    page_number: int
    start_offset: int
    end_offset: int
    text: str


@dataclass(frozen=True)
class RetrievalResult(Passage):
    semantic_score: float
    tfidf_score: float
    semantic_rank: int
    tfidf_rank: int
    fused_rank: int


def target_document(names: dict[int, str], question: str) -> int | None:
    if len(names) == 1:
        return next(iter(names))
    words = set(re.findall(r"[^\W_]+", question.casefold()))
    scores = {}
    for doc, name in names.items():
        tokens = set(re.findall(r"[^\W_]+", PurePath(name).stem.casefold()))
        if matches := words & tokens:
            scores[doc] = len(matches)
    best = max(scores.values(), default=0)
    winners = [doc for doc in scores if scores[doc] == best]
    return winners[0] if len(winners) == 1 else None


def small_document(connection: Connection, user: str, doc: int) -> list[Passage]:
    rows = connection.execute(
        """WITH spans AS (
               SELECT user_id,document_id,page_number,end_offset,
                      lag(end_offset,1,0) OVER (
                          PARTITION BY page_number ORDER BY start_offset
                      ) AS first_char
               FROM chunks WHERE user_id=%s AND document_id=%s
           )
           SELECT page_number,first_char,end_offset,
                  substring(page_text from first_char+1 for end_offset-first_char)
           FROM spans JOIN pages USING (user_id,document_id,page_number)
           ORDER BY page_number,first_char""",
        (user, doc),
    ).fetchall()
    return [Passage(doc, *row) for row in rows]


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
        fusion = 1 / (60 + semantic_ranks) + (keywords > 0) / (60 + keyword_ranks)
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
