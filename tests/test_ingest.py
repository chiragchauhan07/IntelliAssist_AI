from io import BytesIO

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ingest.chunk import split_pages
from app.ingest.extract import IngestionError, extract_pages
from app.ingest.service import ingest_document
from app.storage.db import connect, initialize_database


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


def test_database_uses_document_ids_and_stores_offsets_only() -> None:
    connection = connect(":memory:")
    initialize_database(connection)
    first_id = ingest_document(
        connection, "same.txt", b"Shared name, first file.", "session-a"
    )
    second_id = ingest_document(
        connection, "same.txt", b"Shared name, second file.", "session-b"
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
