import sqlite3

from app.ingest.chunk import split_pages
from app.ingest.extract import extract_pages
from app.progress import step
from app.retrieval.embedder import Embedder
from app.retrieval.index import SessionIndexStore


def ingest_document(
    connection: sqlite3.Connection,
    filename: str,
    content: bytes,
    session_id: str,
    embedder: Embedder,
    indexes: SessionIndexStore,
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
    with (
        step("indexing", "Index in FAISS", count=len(chunks)),
        indexes.lock_for(session_id),
    ):
        snapshot = indexes.snapshot(session_id)
        connection.execute("BEGIN")
        try:
            cursor = connection.execute(
                "INSERT INTO documents (session_id, filename) VALUES (?, ?)",
                (session_id, filename),
            )
            document_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO pages (document_id, page_number, page_text) "
                "VALUES (?, ?, ?)",
                ((document_id, number, text) for number, text in enumerate(pages, 1)),
            )
            connection.executemany(
                "INSERT INTO chunks "
                "(document_id, page_number, start_offset, end_offset) "
                "VALUES (?, ?, ?, ?)",
                (
                    (
                        document_id,
                        chunk.page_number,
                        chunk.start_offset,
                        chunk.end_offset,
                    )
                    for chunk in chunks
                ),
            )
            chunk_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT id FROM chunks WHERE document_id = ? ORDER BY id",
                    (document_id,),
                )
            ]
            if chunk_ids:
                indexes.add(
                    session_id,
                    chunk_ids,
                    vectors,
                )
            connection.commit()
        except Exception:
            connection.rollback()
            indexes.restore(session_id, snapshot)
            raise
        return document_id


def delete_document(
    connection: sqlite3.Connection,
    document_id: int,
    session_id: str,
    indexes: SessionIndexStore,
) -> bool:
    with indexes.lock_for(session_id):
        snapshot = indexes.snapshot(session_id)
        connection.execute("BEGIN")
        try:
            chunk_ids = [
                row[0]
                for row in connection.execute(
                    """SELECT c.id FROM chunks AS c
                       JOIN documents AS d ON d.id = c.document_id
                       WHERE c.document_id = ? AND d.session_id = ?""",
                    (document_id, session_id),
                )
            ]
            cursor = connection.execute(
                "DELETE FROM documents WHERE id = ? AND session_id = ?",
                (document_id, session_id),
            )
            if not cursor.rowcount:
                connection.rollback()
                return False
            indexes.remove(session_id, chunk_ids)
            connection.commit()
            return True
        except Exception:
            connection.rollback()
            indexes.restore(session_id, snapshot)
            raise
