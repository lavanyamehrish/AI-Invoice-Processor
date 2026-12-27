import io
import subprocess
from dataclasses import dataclass
from threading import Lock

import pymupdf
from PIL import Image

MAX_BYTES = 12 * 1024 * 1024
MAX_PAGES = 12
MAX_PIXELS = 16_000_000
MAX_TEXT = 30_000
PDF_LOCK = Lock()  # PyMuPDF does not support concurrent calls from threads.


class DocumentError(ValueError):
    pass


@dataclass(frozen=True)
class Page:
    number: int
    source: str
    text: str


def recognize(image: Image.Image) -> str:
    png = io.BytesIO()
    image.convert("RGB").save(png, format="PNG")
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", "6"],
            input=png.getvalue(), capture_output=True, timeout=20, check=True,
        )
    except FileNotFoundError as error:
        raise DocumentError("Tesseract is not installed.") from error
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        raise DocumentError("OCR failed or timed out.") from error
    return result.stdout.decode("utf-8", errors="replace")[:MAX_TEXT]


def read_pages(data: bytes) -> list[Page]:
    if not data or len(data) > MAX_BYTES:
        raise DocumentError("Upload must be nonempty and at most 12 MiB.")
    if data.startswith(b"%PDF-"):
        try:
            with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as document:
                if document.needs_pass or not 1 <= len(document) <= MAX_PAGES:
                    raise DocumentError("PDF must be unlocked and have 1–12 pages.")
                pages = []
                for index, page in enumerate(document, 1):
                    raw = page.get_text(sort=True)[:MAX_TEXT]
                    if sum(char.isalnum() for char in raw) >= 40:
                        pages.append(Page(index, "pdf_text", raw))
                        continue
                    scale = min(3, (MAX_PIXELS / max(1, page.rect.get_area())) ** 0.5 * 0.98)
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
                    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                    pages.append(Page(index, "ocr", recognize(image)))
                return pages
        except (pymupdf.FileDataError, RuntimeError) as error:
            raise DocumentError("PDF could not be read.") from error

    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "TIFF"]) as image:
            if image.width * image.height > MAX_PIXELS or image.n_frames != 1:
                raise DocumentError("Image must be single-frame and at most 16 megapixels.")
            return [Page(1, "ocr", recognize(image))]
    except (OSError, Image.DecompressionBombError) as error:
        raise DocumentError("Expected a readable PDF, PNG, JPEG or TIFF.") from error
