from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest
from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ingest import ocr
from app.ingest.archive import expand
from app.ingest.chunk import split_pages
from app.ingest.extract import IngestionError, extract_pages
from app.ingest.service import delete_document, ingest_document
from app.retrieval.embedder import FastEmbedder
from app.retrieval.search import retrieve

OWNER = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"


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
        ("notes.xls", b"text", "Unsupported file type"),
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


def test_database_uses_document_ids_and_stores_offsets_only(connection) -> None:
    embedder = FakeEmbedder()
    first_id = ingest_document(
        connection,
        "same.txt",
        b"Shared name, first file.",
        OWNER,
        embedder,
    )
    second_id = ingest_document(
        connection,
        "same.txt",
        b"Shared name, second file.",
        OTHER,
        embedder,
    )

    assert first_id != second_id
    assert connection.execute(
        "SELECT user_id::text, filename FROM documents ORDER BY id"
    ).fetchall() == [
        (OWNER, "same.txt"),
        (OTHER, "same.txt"),
    ]
    assert "text" not in {
        col.name
        for col in connection.execute("SELECT * FROM chunks LIMIT 0").description
    }
    for document_id, page_number, text in connection.execute(
        "SELECT document_id, page_number, page_text FROM pages"
    ):
        stored_offsets = connection.execute(
            "SELECT start_offset, end_offset FROM chunks "
            "WHERE document_id = %s AND page_number = %s ORDER BY start_offset",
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

    connection.execute("DELETE FROM documents WHERE id = %s", (first_id,))
    assert connection.execute(
        "SELECT COUNT(*) FROM pages WHERE document_id = %s", (first_id,)
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT COUNT(*) FROM chunks WHERE document_id = %s", (first_id,)
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT COUNT(*) FROM pages WHERE document_id = %s", (second_id,)
    ).fetchone() == (1,)


def make_retrieval_data(connection):
    embedder = FakeEmbedder()
    orchid_id = ingest_document(
        connection,
        "same.txt",
        b"Orchid care belongs in a garden.",
        OWNER,
        embedder,
    )
    orchid_other_id = ingest_document(
        connection,
        "reference.txt",
        b"Orchid watering schedule for a garden.",
        OWNER,
        embedder,
    )
    ocean_id = ingest_document(
        connection,
        "same.txt",
        b"Ocean tides change through the day.",
        OTHER,
        embedder,
    )
    return connection, embedder, orchid_id, orchid_other_id, ocean_id


def test_retrieval_is_user_scoped_and_index_survives_reload(
    connection, database
) -> None:
    connection, embedder, orchid_id, orchid_other_id, ocean_id = make_retrieval_data(
        connection
    )
    connection = database()

    orchid_results = retrieve(connection, OWNER, "orchid", embedder, 0.5, 0.1)
    ocean_results = retrieve(connection, OTHER, "tide", embedder, 0.5, 0.1)

    assert {result.document_id for result in orchid_results} == {
        orchid_id,
        orchid_other_id,
    }
    assert [result.document_id for result in ocean_results] == [ocean_id]
    vectors = connection.execute(
        "SELECT embedding FROM chunks WHERE user_id=%s", (OWNER,)
    ).fetchall()
    assert len(vectors) == 2
    assert all(np.isclose(np.linalg.norm(v), 1) for (v,) in vectors)
    connection.close()


def test_deleted_chunks_are_removed_from_reloaded_index(connection, database):
    _, embedder, first, second, _ = make_retrieval_data(connection)
    assert delete_document(connection, first, OWNER)
    with database() as db:
        assert [r.document_id for r in retrieve(db, OWNER, "orchid", embedder)] == [
            second
        ]


def test_relevance_gate_returns_nothing_only_when_both_scores_fail(connection) -> None:
    connection, embedder, _, _, _ = make_retrieval_data(connection)

    semantic_only = retrieve(connection, OWNER, "orchid", embedder, 0.9, 1.1)
    no_match = retrieve(connection, OWNER, "spaceship", embedder, 0.5, 0.1)

    assert semantic_only
    assert semantic_only[0].semantic_score >= 0.9
    assert semantic_only[0].tfidf_score < 1.1
    assert no_match == []


def test_retrieval_preserves_unicode_offsets(connection):
    text = "\U0001f680 " + "Garden soil. " * 80 + "Orchid watering \U0001f331"
    model = FakeEmbedder()
    ingest_document(connection, "garden.txt", text.encode(), OWNER, model)
    results = retrieve(connection, OWNER, "orchid", model)
    assert any(r.start_offset > 0 and "Orchid" in r.text for r in results)
    for r in results:
        assert r.text == text[r.start_offset : r.end_offset]


def test_no_keyword_matches_preserve_semantic_order(connection) -> None:
    embedder = FakeEmbedder()
    ingest_document(connection, "plants.txt", b"Orchid care", OWNER, embedder)
    ocean = ingest_document(connection, "sea.txt", b"Ocean waves", OWNER, embedder)

    results = retrieve(connection, OWNER, "tide", embedder)

    assert all(r.tfidf_score == 0 for r in results)
    assert results[0].document_id == ocean
    assert [r.semantic_rank for r in results] == [1, 2]


def test_tfidf_ignores_common_english_words(connection) -> None:
    connection, embedder, *_ = make_retrieval_data(connection)

    results = retrieve(connection, OWNER, "what is the", embedder, 0.0, 0.0)

    assert results
    assert all(result.tfidf_score == 0.0 for result in results)


def test_default_gate_thresholds_allow_either_retriever_to_pass(connection) -> None:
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

    embedder = GateEmbedder()
    ingest_document(
        connection,
        "notes.txt",
        b"Keyword evidence supports this topic.",
        OWNER,
        embedder,
    )

    semantic_only = retrieve(connection, OWNER, "semantic question", embedder)
    tfidf_only = retrieve(connection, OWNER, "keyword evidence", embedder)
    no_match = retrieve(connection, OWNER, "unrelated question", embedder)

    assert semantic_only[0].semantic_score >= 0.10
    assert semantic_only[0].tfidf_score < 0.25
    assert tfidf_only[0].semantic_score < 0.10
    assert tfidf_only[0].tfidf_score >= 0.25
    assert no_match == []


def test_failed_ingestion_rolls_back(connection):
    class Broken(FakeEmbedder):
        def embed(self, texts):
            return np.zeros((2, 3), dtype=np.float32)

    with pytest.raises(ValueError):
        ingest_document(connection, "a.txt", b"Orchid", OWNER, Broken())
    assert connection.execute("SELECT count(*) FROM documents").fetchone() == (0,)


def test_failed_deletion_rolls_back(connection):
    _, embedder, first, second, _ = make_retrieval_data(connection)
    with pytest.raises(RuntimeError), connection.transaction():
        assert delete_document(connection, first, OWNER)
        raise RuntimeError
    assert {r.document_id for r in retrieve(connection, OWNER, "orchid", embedder)} == {
        first,
        second,
    }


def image_bytes(fmt="PNG", size=(500, 200), color="white"):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def reads(monkeypatch):
    calls = []

    def recognize(image, lang, timeout):
        assert lang == "eng" and timeout == 10
        calls.append(image.size)
        return "Scanned evidence"

    monkeypatch.setattr(ocr.pytesseract, "image_to_string", recognize)
    return calls


@pytest.mark.parametrize(
    "ext,fmt", [("jpg", "JPEG"), ("webp", "WEBP"), ("tiff", "TIFF"), ("png", "PNG")]
)
def test_image_formats(ext, fmt, reads):
    assert extract_pages("image." + ext, image_bytes(fmt)) == ["Scanned evidence"]
    assert len(reads) == 1


def test_text_formats():
    assert extract_pages("a.md", b"# Title\n\nBody") == ["# Title\n\nBody"]
    assert extract_pages("a.csv", b'Name,Value\n"One, two",3') == [
        "Name | Value\nOne, two | 3"
    ]
    assert extract_pages("a.html", b"<p>Visible</p><script>hidden()</script>") == [
        "Visible"
    ]


def test_office_images_and_locations(reads):
    doc = Document()
    doc.add_paragraph("Introduction")
    doc.add_picture(BytesIO(image_bytes()))
    doc.add_picture(BytesIO(image_bytes(size=(20, 20))))
    buf = BytesIO()
    doc.save(buf)
    assert extract_pages("a.docx", buf.getvalue()) == [
        "Introduction\n\nScanned evidence"
    ]
    deck = Presentation()
    for _ in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = "Header"
        slide.shapes.add_picture(BytesIO(image_bytes()), 0, 0)
    buf = BytesIO()
    deck.save(buf)
    assert extract_pages("a.pptx", buf.getvalue()) == [
        "Header\n\nScanned evidence",
        "Header",
    ]
    assert len(reads) == 2
    book = Workbook()
    book.create_sheet().append(["Total", 0])
    buf = BytesIO()
    book.save(buf)
    assert extract_pages("a.xlsx", buf.getvalue()) == ["", "Total | 0"]


def test_scanned_and_mixed_pdf(reads):
    from pypdf import PdfReader

    writer = PdfWriter()
    writer.append(BytesIO(image_bytes("PDF")))
    text = "Native text remains in its original location on the second page."
    writer.append(BytesIO(make_pdf([text])))
    writer.pages[1].merge_page(
        PdfReader(BytesIO(image_bytes("PDF", color="gray"))).pages[0]
    )
    buf = BytesIO()
    writer.write(buf)
    pages = extract_pages("scan.pdf", buf.getvalue())
    assert pages == ["Scanned evidence", text + "\n\nScanned evidence"]
    assert len(reads) == 2 and reads[1] == (500, 200)
    for c in split_pages(pages):
        assert pages[c.page_number - 1][c.start_offset : c.end_offset] == c.text
    assert ocr.combine("Native text", "native TEXT\nExtra") == "Native text\n\nExtra"


def test_ocr_limits(monkeypatch, reads):
    monkeypatch.setattr(ocr, "MAX_PIXELS", 100)
    with pytest.raises(IngestionError, match="megapixels"):
        extract_pages("big.png", image_bytes())
    monkeypatch.setattr(ocr, "MAX_READS", 0)
    with pytest.raises(IngestionError, match="OCR limit"):
        extract_pages("tiny.png", image_bytes(size=(5, 5)))
    assert not reads
    monkeypatch.setattr(ocr, "MAX_READS", 1)

    def timeout(*args, **kwargs):
        raise RuntimeError("timeout")

    monkeypatch.setattr(ocr.pytesseract, "image_to_string", timeout)
    with pytest.raises(IngestionError, match="10 seconds"):
        extract_pages("tiny.png", image_bytes(size=(5, 5)))


def zipped(files):
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buf.getvalue()


def test_unsafe_archives(monkeypatch):
    data = zipped(
        {
            "folder/a.txt": b"ok",
            "../b.txt": b"unsafe",
            "nested.zip": zipped({"x.txt": b"x"}),
        }
    )
    good, unsafe, nested = expand("a.zip", data)
    assert good == ("a.txt", b"ok")
    assert "Unsafe" in unsafe[1] and "Nested" in nested[1]
    many = zipped({str(i): b"x" for i in range(6)})
    assert "5 files" in next(expand("many.zip", many))[1]
    monkeypatch.setattr("app.ingest.archive.MAX_UNPACKED", 1)
    assert "25 MB" in next(expand("big.zip", data))[1]


def test_fastembedder_limits_onnx_threads_and_memory_arena(monkeypatch):
    arguments = {}

    class FakeTextEmbedding:
        def __init__(self, **kwargs):
            arguments.update(kwargs)

    monkeypatch.setattr("app.retrieval.embedder.TextEmbedding", FakeTextEmbedding)

    FastEmbedder()

    assert arguments["threads"] == 1
    assert arguments["enable_cpu_mem_arena"] is False
