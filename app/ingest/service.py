import faiss
import numpy as np
from psycopg import Connection

from app.ingest.chunk import split_pages
from app.ingest.extract import IngestionError, extract_pages
from app.progress import step
from app.retrieval.embedder import Embedder

MAX_DOCUMENTS = 5


def ingest_document(
    connection: Connection,
    filename: str,
    content: bytes,
    user_id: str,
    embedder: Embedder,
) -> int:
    pages = extract_pages(filename, content)
    with step("chunking", "Split passages", library="LangChain") as info:
        chunks = split_pages(pages)
        info["chunks"] = len(chunks)
    with step(
        "embedding",
        "Embed passages",
        model=getattr(embedder, "name", type(embedder).__name__),
    ) as info:
        vectors = embedder.embed([chunk.text for chunk in chunks])
        info["count"] = len(vectors)
        vectors = np.asarray(vectors, dtype=np.float32).copy()
        faiss.normalize_L2(vectors)
    with step("indexing", "Save passages", count=len(chunks)), connection.transaction():
        # Serialize the quota check across concurrent workers for this account.
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (user_id,)
        )
        count = connection.execute(
            "SELECT count(*) FROM documents WHERE user_id=%s", (user_id,)
        ).fetchone()[0]
        if count >= MAX_DOCUMENTS:
            raise IngestionError("An account can contain at most 5 documents.")
        doc = connection.execute(
            "INSERT INTO documents(user_id,filename) VALUES (%s,%s) RETURNING id",
            (user_id, filename),
        ).fetchone()[0]
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO pages VALUES (%s,%s,%s,%s)",
                ((user_id, doc, n, page) for n, page in enumerate(pages, 1)),
            )
            cursor.executemany(
                "INSERT INTO chunks VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    (
                        user_id,
                        doc,
                        c.page_number,
                        c.start_offset,
                        c.end_offset,
                        v.tolist(),
                    )
                    for c, v in zip(chunks, vectors, strict=True)
                ),
            )
        return doc


def delete_document(connection: Connection, document_id: int, user_id: str) -> bool:
    return bool(
        connection.execute(
            "DELETE FROM documents WHERE id=%s AND user_id=%s", (document_id, user_id)
        ).rowcount
    )
