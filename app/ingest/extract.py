from collections.abc import Iterable
from io import BytesIO
from pathlib import PurePath

from docx import Document
from docx.document import Document as DocumentObject
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from app.progress import IngestionError, step


def clean_text(text: str) -> str:
    lines = (
        " ".join(line.split())
        for line in text.replace("\x00", "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .split("\n")
    )
    return "\n".join(lines).strip()


def _docx_blocks(document: DocumentObject) -> Iterable[str]:
    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, document)
            yield paragraph.text
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            seen_cells: set[object] = set()
            rows = []
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    cell_element = cell._tc
                    if cell_element not in seen_cells:
                        seen_cells.add(cell_element)
                        cells.append(cell.text)
                rows.append(" | ".join(cells))
            yield "\n".join(rows)


def validate_file(filename: str, content: bytes) -> str:
    extension = PurePath(filename).suffix.lower()
    if extension not in {".pdf", ".txt", ".docx"}:
        raise IngestionError("Unsupported file type. Upload a PDF, TXT, or DOCX file.")
    if not content:
        raise IngestionError("The file is empty.")

    return extension


def extract_pages(filename: str, content: bytes) -> list[str]:
    extension = validate_file(filename, content)
    with step("extraction", "Extract text", format=extension) as info:
        raw_pages = _extract(extension, content)
        info["pages"] = len(raw_pages)
    with step("cleaning", "Clean text") as info:
        pages = [clean_text(page) for page in raw_pages]
        info["characters"] = sum(map(len, pages))
        if not any(pages):
            raise IngestionError(
                "This PDF has no selectable text."
                if extension == ".pdf"
                else "The file contains no readable text."
            )
    return pages


def _extract(extension: str, content: bytes) -> list[str]:
    try:
        if extension == ".pdf":
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise IngestionError("This PDF is encrypted and cannot be read.")
            raw_pages = [page.extract_text() or "" for page in reader.pages]
        elif extension == ".txt":
            raw_pages = [content.decode("utf-8-sig")]
        else:
            document = Document(BytesIO(content))
            raw_pages = ["\n\n".join(_docx_blocks(document))]
    except Exception as error:
        if isinstance(error, IngestionError):
            raise
        raise IngestionError("The file is corrupt or cannot be read.") from error

    return raw_pages
