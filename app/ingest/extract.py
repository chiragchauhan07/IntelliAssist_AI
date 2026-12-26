import csv
from collections.abc import Iterable
from io import BytesIO, StringIO
from pathlib import PurePath

from bs4 import BeautifulSoup
from docx import Document
from docx.document import Document as DocumentObject
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.shapes.shapetree import SlideShapes

from app.ingest.ocr import OCR, combine, image_text, pdf_pages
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


def _docx(data: bytes) -> str:
    document = Document(BytesIO(data))
    text = "\n\n".join(_docx_blocks(document))
    ocr = OCR()
    for rel in document.part.rels.values():
        if rel.reltype == RELATIONSHIP_TYPE.IMAGE and not rel.is_external:
            text = combine(text, ocr.picture(rel.target_part.blob))
    return text


def _rows(rows: Iterable[Iterable[object]]) -> str:
    return "\n".join(
        " | ".join("" if value is None else str(value) for value in row)
        for row in rows
        if any(value is not None for value in row)
    )


def _xlsx(data: bytes) -> list[str]:
    book = load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        return [_rows(sheet.values) for sheet in book.worksheets]
    finally:
        book.close()


def _slide(shapes: SlideShapes, ocr: OCR) -> str:
    blocks, pictures = [], []
    for shape in shapes:
        if shape.has_text_frame:
            blocks.append(shape.text)
        elif shape.has_table:
            blocks.append(
                _rows([cell.text for cell in row.cells] for row in shape.table.rows)
            )
        elif shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            blocks.append(_slide(shape.shapes, ocr))
        elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            pictures.append(ocr.picture(shape.image.blob))
    return combine("\n\n".join(blocks), "\n".join(pictures))


IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"}
NUMBERED = {".pdf", ".pptx", ".xlsx"}


def validate_file(filename: str, content: bytes) -> str:
    extension = PurePath(filename).suffix.lower()
    if extension not in NUMBERED | IMAGES | {".txt", ".md", ".docx", ".csv", ".html"}:
        raise IngestionError("Unsupported file type. This format is not supported.")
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
                "This PDF has no selectable text or readable English scans."
                if extension == ".pdf"
                else "The file contains no readable text."
            )
    return pages


def _extract(extension: str, content: bytes) -> list[str]:
    try:
        if extension == ".pdf":
            return pdf_pages(content)
        if extension in IMAGES:
            return [image_text(content)]
        if extension == ".docx":
            return [_docx(content)]
        if extension == ".pptx":
            ocr = OCR()
            return [
                _slide(slide.shapes, ocr)
                for slide in Presentation(BytesIO(content)).slides
            ]
        if extension == ".xlsx":
            return _xlsx(content)
        text = content.decode("utf-8-sig")
        if extension == ".csv":
            text = _rows(csv.reader(StringIO(text)))
        elif extension == ".html":
            text = BeautifulSoup(text, "html.parser").get_text("\n", strip=True)
        return [text]
    except IngestionError:
        raise
    except Image.DecompressionBombError as error:
        raise IngestionError(
            "Image exceeds 12 megapixels. Resize it and retry."
        ) from error
    except Exception as error:
        raise IngestionError("The file is corrupt or cannot be read.") from error
