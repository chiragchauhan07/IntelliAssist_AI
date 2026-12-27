from hashlib import sha256
from io import BytesIO
from threading import Lock

import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageSequence, UnidentifiedImageError
from pypdf import PdfReader

from app.progress import IngestionError, step

MAX_PIXELS = 12_000_000
MAX_READS = 20
TIMEOUT = 10
PDF_RENDER_SCALE = 2.0
# PDFium cannot run concurrently even on different documents.
_pdf_lock = Lock()


def check_size(width: int, height: int) -> None:
    if width * height > MAX_PIXELS:
        raise IngestionError("Image exceeds 12 megapixels. Resize it and retry.")


class OCR:
    def __init__(self) -> None:
        self.seen: set[bytes] = set()

    def read(self, image: Image.Image) -> str:
        check_size(*image.size)
        rgb = image.convert("RGB")
        digest = sha256(rgb.tobytes()).digest()
        if digest in self.seen:
            return ""
        if len(self.seen) >= MAX_READS:
            raise IngestionError("OCR limit is 20 pages or images. Split the file.")
        self.seen.add(digest)
        with step("ocr", "Read image with OCR", image=len(self.seen)):
            try:
                return pytesseract.image_to_string(rgb, lang="eng", timeout=TIMEOUT)
            except pytesseract.TesseractNotFoundError as exc:
                raise IngestionError(
                    "Tesseract is unavailable. Check the server PATH."
                ) from exc
            except RuntimeError as exc:
                raise IngestionError(
                    "OCR failed or exceeded 10 seconds. Try a smaller image."
                ) from exc

    def picture(self, data: bytes) -> str:
        try:
            with Image.open(BytesIO(data)) as image:
                return self.read(image) if meaningful(*image.size) else ""
        except UnidentifiedImageError:
            # Office documents can include vector drawings.
            return ""


def meaningful(width: int, height: int) -> bool:
    return min(width, height) >= 60 and width * height >= 16000


def image_text(data: bytes) -> str:
    ocr = OCR()
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP", "TIFF"]) as image:
        return "\n\n".join(ocr.read(frame) for frame in ImageSequence.Iterator(image))


def combine(text: str, recognized: str) -> str:
    known = " ".join(text.lower().split())
    extra = [
        line
        for line in recognized.splitlines()
        if " ".join(line.lower().split()) not in known
    ]
    return "\n\n".join(filter(None, [text.rstrip(), "\n".join(extra)]))


def pdf_pages(data: bytes) -> list[str]:
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise IngestionError("This PDF is encrypted and cannot be read.")
    ocr = OCR()
    pages = []
    with _pdf_lock, pdfium.PdfDocument(data) as pdf:
        for index, source in enumerate(reader.pages):
            text = source.extract_text() or ""
            page = pdf[index]
            images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
            sizes = [image.get_px_size() for image in images]
            for size in sizes:
                check_size(*size)
            if len(text.strip()) < 40 and (
                not images or any(meaningful(*s) for s in sizes)
            ):
                check_size(*(int(x * PDF_RENDER_SCALE + 1) for x in page.get_size()))
                text = combine(
                    text, ocr.read(page.render(scale=PDF_RENDER_SCALE).to_pil())
                )
            else:
                for image, size in zip(images, sizes):
                    if meaningful(*size):
                        text = combine(text, ocr.read(image.get_bitmap().to_pil()))
            pages.append(text)
            page.close()
    return pages
