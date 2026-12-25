import sqlite3

from app.ingest.chunk import split_pages
from app.ingest.extract import extract_pages


def ingest_document(
    connection: sqlite3.Connection,
    filename: str,
    content: bytes,
    session_id: str,
) -> int:
    pages = extract_pages(filename, content)
    chunks = split_pages(pages)

    with connection:
        cursor = connection.execute(
            "INSERT INTO documents (session_id, filename) VALUES (?, ?)",
            (session_id, filename),
        )
        document_id = cursor.lastrowid
        connection.executemany(
            "INSERT INTO pages (document_id, page_number, page_text) VALUES (?, ?, ?)",
            ((document_id, number, text) for number, text in enumerate(pages, start=1)),
        )
        connection.executemany(
            """INSERT INTO chunks
                (document_id, page_number, start_offset, end_offset)
                VALUES (?, ?, ?, ?)""",
            (
                (document_id, chunk.page_number, chunk.start_offset, chunk.end_offset)
                for chunk in chunks
            ),
        )
    return document_id
