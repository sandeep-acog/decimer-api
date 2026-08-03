"""Turning an uploaded file into page images."""
import numpy as np
from pdf2image import convert_from_path, pdfinfo_from_path
from pdf2image.exceptions import PDFPageCountError, PDFSyntaxError
from PIL import Image, UnidentifiedImageError

from .config import DPI
from .errors import DecimerError, InvalidDocument
from .logging_setup import logger


def pdf_page_count(path: str) -> int:
    """Page count without rasterizing anything."""
    try:
        return int(pdfinfo_from_path(path)["Pages"])
    except (PDFPageCountError, PDFSyntaxError) as e:
        raise InvalidDocument(f"invalid or corrupt PDF: {e}")
    except Exception as e:
        logger.exception("could not read PDF page count")
        raise DecimerError(f"failed to read PDF: {e}")


def render_page(path: str, page_no: int) -> np.ndarray:
    """Rasterize exactly one page.

    Never convert_from_path(path) without a range: that renders the whole
    document into memory at once and exhausts RAM on long PDFs.
    """
    pages = convert_from_path(path, dpi=DPI, first_page=page_no, last_page=page_no)
    if not pages:
        raise RuntimeError("page could not be rendered")
    return _to_bgr(pages[0], close=True)


def load_image(path: str) -> np.ndarray:
    """Read a standalone image file."""
    try:
        with Image.open(path) as img:
            return _to_bgr(img, close=False)
    except (UnidentifiedImageError, OSError) as e:
        raise InvalidDocument(f"invalid or corrupt image: {e}")


def _to_bgr(img, close: bool) -> np.ndarray:
    try:
        return np.array(img.convert("RGB"))[:, :, ::-1]
    finally:
        if close:
            img.close()
