from io import BytesIO

import faiss
import numpy as np
import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ingest.chunk import split_pages
from app.ingest.extract import IngestionError, extract_pages
from app.ingest.service import delete_document, ingest_document
from app.retrieval.index import SessionIndexStore
from app.retrieval.search import retrieve
from app.storage.db import connect, initialize_database


class FakeEmbedder:
    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = []
        for text in texts:
            lowered = text.lower()
            if "orchid" in lowered or "garden" in lowered:
                vectors.append([1.0, 0.0, 0.0])
            elif "ocean" in lowered or "tide" in lowered:
                vectors.append([0.0, 1.0, 0.0])
            else:
                vectors.append([0.0, 0.0, 1.0])
        return np.asarray(vectors, dtype=np.float32)


def make_docx() -> bytes:
    document = Document()
    document.add_paragraph("Paragraph before the table")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "First cell"
    table.cell(0, 1).text = "Second cell"
    document.add_paragraph("Paragraph after the table")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def make_merged_docx() -> bytes:
    document = Document()
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Merged cell"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def make_pdf(texts: list[str]) -> bytes:
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_extracts_pdf_pages_and_keeps_them_separate() -> None:
    pages = extract_pages(
        "notes.PDF", make_pdf(["First page text", "Second page text"])
    )
    chunks = split_pages(pages)

    assert pages == ["First page text", "Second page text"]
    assert {chunk.page_number for chunk in chunks} == {1, 2}


def test_extracts_txt_and_docx_in_reading_order() -> None:
    assert extract_pages("notes.txt", b"  First   line\n\nSecond line  ") == [
        "First line\n\nSecond line"
    ]
    assert extract_pages("notes.docx", make_docx()) == [
        "Paragraph before the table\n\nFirst cell | Second cell\n\n"
        "Paragraph after the table"
    ]


def test_merged_docx_cells_are_included_once() -> None:
    assert extract_pages("merged.docx", make_merged_docx()) == ["Merged cell"]


def test_chunks_map_to_exact_page_text_and_never_cross_pages() -> None:
    pages = ["A " * 650, "B " * 650]
    chunks = split_pages(pages)

    assert len(chunks) > 2
    for chunk in chunks:
        page_text = pages[chunk.page_number - 1]
        assert page_text[chunk.start_offset : chunk.end_offset] == chunk.text
        assert chunk.end_offset - chunk.start_offset <= 900
    assert {chunk.page_number for chunk in chunks} == {1, 2}


def test_chunks_skip_whitespace_only_text_and_keep_exact_offsets() -> None:
    pages = ["First passage.\n\n" + " " * 950 + "\n\nLast passage."]

    chunks = split_pages(pages)

    assert chunks
    assert all(chunk.text.strip() for chunk in chunks)
    assert all(
        pages[chunk.page_number - 1][chunk.start_offset : chunk.end_offset]
        == chunk.text
        for chunk in chunks
    )


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("notes.csv", b"text", "Unsupported file type"),
        ("empty.txt", b"", "file is empty"),
        ("broken.pdf", b"not a pdf", "corrupt or cannot be read"),
        ("locked.pdf", make_encrypted_pdf(), "PDF is encrypted"),
        ("empty.txt", b"  \n\t", "no readable text"),
        ("scan.pdf", make_pdf([""]), "no selectable text"),
        ("broken.docx", b"not a docx", "corrupt or cannot be read"),
    ],
)
def test_reports_clear_file_errors(filename: str, content: bytes, message: str) -> None:
    with pytest.raises(IngestionError, match=message):
        extract_pages(filename, content)


def test_database_uses_document_ids_and_stores_offsets_only(tmp_path) -> None:
    connection = connect(":memory:")
    initialize_database(connection)
    indexes = SessionIndexStore(tmp_path / "indexes")
    embedder = FakeEmbedder()
    first_id = ingest_document(
        connection,
        "same.txt",
        b"Shared name, first file.",
        "session-a",
        embedder,
        indexes,
    )
    second_id = ingest_document(
        connection,
        "same.txt",
        b"Shared name, second file.",
        "session-b",
        embedder,
        indexes,
    )

    assert first_id != second_id
    assert connection.execute(
        "SELECT session_id, filename FROM documents ORDER BY id"
    ).fetchall() == [
        ("session-a", "same.txt"),
        ("session-b", "same.txt"),
    ]
    assert "text" not in {
        row[1] for row in connection.execute("PRAGMA table_info(chunks)")
    }
    for document_id, page_number, text in connection.execute(
        "SELECT document_id, page_number, page_text FROM pages"
    ):
        stored_offsets = connection.execute(
            "SELECT start_offset, end_offset FROM chunks "
            "WHERE document_id = ? AND page_number = ? ORDER BY start_offset",
            (document_id, page_number),
        ).fetchall()
        expected_chunks = split_pages([text])
        assert stored_offsets == [
            (chunk.start_offset, chunk.end_offset) for chunk in expected_chunks
        ]
        assert all(
            text[start:end] == chunk.text
            for (start, end), chunk in zip(stored_offsets, expected_chunks, strict=True)
        )

    connection.execute("DELETE FROM documents WHERE id = ?", (first_id,))
    assert connection.execute(
        "SELECT COUNT(*) FROM pages WHERE document_id = ?", (first_id,)
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (first_id,)
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT COUNT(*) FROM pages WHERE document_id = ?", (second_id,)
    ).fetchone() == (1,)


def make_retrieval_data(tmp_path):
    connection = connect(":memory:")
    initialize_database(connection)
    indexes = SessionIndexStore(tmp_path / "indexes")
    embedder = FakeEmbedder()
    orchid_id = ingest_document(
        connection,
        "same.txt",
        b"Orchid care belongs in a garden.",
        "session-orchid",
        embedder,
        indexes,
    )
    orchid_other_id = ingest_document(
        connection,
        "reference.txt",
        b"Orchid watering schedule for a garden.",
        "session-orchid",
        embedder,
        indexes,
    )
    ocean_id = ingest_document(
        connection,
        "same.txt",
        b"Ocean tides change through the day.",
        "session-ocean",
        embedder,
        indexes,
    )
    return connection, indexes, embedder, orchid_id, orchid_other_id, ocean_id


def test_retrieval_is_session_scoped_and_index_survives_reload(tmp_path) -> None:
    connection, indexes, embedder, orchid_id, orchid_other_id, ocean_id = (
        make_retrieval_data(tmp_path)
    )
    reloaded = SessionIndexStore(tmp_path / "indexes")

    orchid_results = retrieve(
        connection, "session-orchid", "orchid", embedder, reloaded, 0.5, 0.1
    )
    ocean_results = retrieve(
        connection, "session-ocean", "tide", embedder, reloaded, 0.5, 0.1
    )

    assert {result.document_id for result in orchid_results} == {
        orchid_id,
        orchid_other_id,
    }
    assert [result.document_id for result in ocean_results] == [ocean_id]
    assert reloaded.path_for("session-orchid") != reloaded.path_for("session-ocean")
    orchid_index = reloaded.load("session-orchid")
    assert isinstance(orchid_index, faiss.IndexIDMap2)
    assert isinstance(faiss.downcast_index(orchid_index.index), faiss.IndexFlatIP)
    assert orchid_results[0].text == "Orchid care belongs in a garden."
    assert (orchid_results[0].semantic_rank, orchid_results[0].tfidf_rank) == (1, 1)
    assert orchid_results[0].fused_rank == 1
    index = orchid_index
    for (chunk_id,) in connection.execute(
        "SELECT c.id FROM chunks AS c JOIN documents AS d ON d.id = c.document_id "
        "WHERE d.session_id = ?",
        ("session-orchid",),
    ):
        assert np.linalg.norm(index.reconstruct(chunk_id)) == pytest.approx(1.0)


def test_deleted_chunks_are_removed_from_reloaded_index(tmp_path) -> None:
    connection, indexes, embedder, orchid_id, orchid_other_id, _ = make_retrieval_data(
        tmp_path
    )
    before = indexes.load("session-orchid")
    assert before.ntotal == 2
    deleted_ids = [
        row[0]
        for row in connection.execute(
            "SELECT id FROM chunks WHERE document_id = ?", (orchid_id,)
        )
    ]

    assert delete_document(connection, orchid_id, "session-orchid", indexes)

    after = SessionIndexStore(tmp_path / "indexes").load("session-orchid")
    assert after.ntotal == 1
    assert not set(deleted_ids).intersection(faiss.vector_to_array(after.id_map))
    results = retrieve(
        connection,
        "session-orchid",
        "orchid",
        embedder,
        SessionIndexStore(tmp_path / "indexes"),
        0.5,
        0.1,
    )
    assert [result.document_id for result in results] == [orchid_other_id]
    assert connection.execute(
        "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (orchid_id,)
    ).fetchone() == (0,)


def test_relevance_gate_returns_nothing_only_when_both_scores_fail(tmp_path) -> None:
    connection, indexes, embedder, _, _, _ = make_retrieval_data(tmp_path)

    semantic_only = retrieve(
        connection, "session-orchid", "orchid", embedder, indexes, 0.9, 1.1
    )
    no_match = retrieve(
        connection, "session-orchid", "spaceship", embedder, indexes, 0.5, 0.1
    )

    assert semantic_only
    assert semantic_only[0].semantic_score >= 0.9
    assert semantic_only[0].tfidf_score < 1.1
    assert no_match == []


def test_tfidf_ignores_common_english_words(tmp_path) -> None:
    connection, indexes, embedder, *_ = make_retrieval_data(tmp_path)

    results = retrieve(
        connection, "session-orchid", "what is the", embedder, indexes, 0.0, 0.0
    )

    assert results
    assert all(result.tfidf_score == 0.0 for result in results)


def test_default_gate_thresholds_allow_either_retriever_to_pass(tmp_path) -> None:
    class GateEmbedder:
        def embed(self, texts: list[str]) -> np.ndarray:
            return np.asarray(
                [
                    [0.0, 1.0, 0.0]
                    if text == "keyword evidence"
                    else [1.0, 0.0, 0.0]
                    if text == "semantic question"
                    or text.startswith("Keyword evidence")
                    else [0.0, 0.0, 1.0]
                    for text in texts
                ],
                dtype=np.float32,
            )

    connection = connect(":memory:")
    initialize_database(connection)
    indexes = SessionIndexStore(tmp_path / "indexes")
    embedder = GateEmbedder()
    ingest_document(
        connection,
        "notes.txt",
        b"Keyword evidence supports this topic.",
        "session",
        embedder,
        indexes,
    )

    semantic_only = retrieve(
        connection, "session", "semantic question", embedder, indexes
    )
    tfidf_only = retrieve(connection, "session", "keyword evidence", embedder, indexes)
    no_match = retrieve(connection, "session", "unrelated question", embedder, indexes)

    assert semantic_only[0].semantic_score >= 0.10
    assert semantic_only[0].tfidf_score < 0.25
    assert tfidf_only[0].semantic_score < 0.10
    assert tfidf_only[0].tfidf_score >= 0.25
    assert no_match == []


def test_failed_ingestion_restores_index_and_database(tmp_path) -> None:
    class FailingIndexStore(SessionIndexStore):
        def add(self, session_id, ids, vectors):
            super().add(session_id, ids, vectors)
            raise OSError("index write failed after replace")

    connection = connect(":memory:")
    initialize_database(connection)
    indexes = FailingIndexStore(tmp_path / "indexes")

    with pytest.raises(OSError, match="index write failed"):
        ingest_document(
            connection,
            "orchid.txt",
            b"Orchid care.",
            "session-orchid",
            FakeEmbedder(),
            indexes,
        )

    assert connection.execute("SELECT COUNT(*) FROM documents").fetchone() == (0,)
    assert not indexes.path_for("session-orchid").exists()


def test_failed_deletion_restores_index_and_database(tmp_path) -> None:
    class FailingIndexStore(SessionIndexStore):
        def remove(self, session_id, ids):
            super().remove(session_id, ids)
            raise OSError("index write failed after replace")

    connection = connect(":memory:")
    initialize_database(connection)
    indexes = SessionIndexStore(tmp_path / "indexes")
    embedder = FakeEmbedder()
    document_id = ingest_document(
        connection,
        "orchid.txt",
        b"Orchid care.",
        "session-orchid",
        embedder,
        indexes,
    )
    failing_indexes = FailingIndexStore(tmp_path / "indexes")

    with pytest.raises(OSError, match="index write failed"):
        delete_document(connection, document_id, "session-orchid", failing_indexes)

    assert connection.execute(
        "SELECT COUNT(*) FROM documents WHERE id = ?", (document_id,)
    ).fetchone() == (1,)
    assert SessionIndexStore(tmp_path / "indexes").load("session-orchid").ntotal == 1
