"""Document -> per-page structures.

Deliberately free of FastAPI and threading assumptions, so this can be moved into
a supervised subprocess later without touching the pipeline itself.
"""
import gc
import os
import time
from collections.abc import Callable
from typing import Any

from . import chem, confidence, recognition, rendering
from .config import (
    DOCUMENT_TIMEOUT_S,
    DPI,
    INCLUDE_TOKENS,
    MAX_PAGES,
    MAX_STRUCTURES_PER_PAGE,
    PAGE_TIMEOUT_S,
    PDF_SUFFIX,
)
from .deadline import Deadline
from .errors import InvalidDocument
from .logging_setup import logger

# psutil is deliberately not a dependency: anything added to the Dockerfile's
# install line re-resolves every unpinned package and breaks the model load.
try:
    import psutil

    _proc = psutil.Process()
except ImportError:
    _proc = None


def _rss_mb() -> float:
    """Resident memory in MB, or 0.0 if it can't be measured."""
    if _proc is not None:
        return _proc.memory_info().rss / (1024 * 1024)
    try:
        with open("/proc/self/statm") as f:
            pages = int(f.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except (OSError, ValueError, IndexError):
        return 0.0


def _noop(**kwargs: Any) -> None:
    pass


def process_document(
    path: str,
    suffix: str,
    filename: str | None = None,
    progress: Callable[..., None] = _noop,
    include_tokens: bool | None = None,
) -> dict[str, Any]:
    """Extract SMILES from a saved file, one page at a time.

    Page failures are collected rather than aborting the document; the caller
    always gets a result. progress(**fields) is called after each page.
    """
    if include_tokens is None:
        include_tokens = INCLUDE_TOKENS

    started = time.perf_counter()
    deadline = Deadline(DOCUMENT_TIMEOUT_S)
    is_pdf = suffix == PDF_SUFFIX
    tag = filename or os.path.basename(path)

    if is_pdf:
        page_count = rendering.pdf_page_count(path)
        if page_count < 1:
            raise InvalidDocument("PDF contains no readable pages")
    else:
        page_count = 1

    to_process = min(page_count, MAX_PAGES)
    truncated = to_process < page_count

    errors: list[dict[str, Any]] = []
    if truncated:
        errors.append(
            _error(0, "limit", f"only the first {MAX_PAGES} of {page_count} pages were processed")
        )

    pages: list[dict[str, Any]] = []
    found = 0
    timed_out = False
    rss_start = _rss_mb()
    rss_peak = rss_start

    progress(stage="processing", page=0, total=to_process, count=0)

    for page_no in range(1, to_process + 1):
        if deadline.expired():
            timed_out = True
            errors.append(
                _error(page_no, "deadline",
                       f"document budget of {DOCUMENT_TIMEOUT_S:.0f}s spent; stopped before this page")
            )
            break

        page = _process_page(path, page_no, is_pdf, deadline, include_tokens)
        pages.append(page)
        errors.extend(page["errors"])
        found += page["structure_count"]

        gc.collect()
        rss = _rss_mb()  # sampled after gc, so it reflects what actually stuck
        rss_peak = max(rss_peak, rss)
        logger.info(
            f"[{tag}] page {page_no}/{to_process} | {page['duration_ms'] / 1000:.2f}s "
            f"| structures={page['structure_count']} | rss={rss:.1f}MB"
        )
        progress(stage="processing", page=page_no, total=to_process, count=found)

    duration_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        f"[{tag}] done | {duration_ms / 1000:.2f}s | structures={found} "
        f"| pages={len(pages)}/{page_count} | errors={len(errors)} "
        f"| rss {rss_start:.1f} -> {_rss_mb():.1f}MB (peak {rss_peak:.1f})"
    )

    return {
        "status": "partial" if errors else "ok",
        "document": {
            "filename": filename,
            "kind": "pdf" if is_pdf else "image",
            "page_count": page_count,
            "pages_processed": len(pages),
            "dpi": DPI if is_pdf else None,  # what bbox pixels are measured in
        },
        "structure_count": found,
        "smiles": [s["smiles"] for p in pages for s in p["structures"]],
        "pages": pages,
        "errors": errors,
        "truncated": truncated,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
    }


def _process_page(
    path: str,
    page_no: int,
    is_pdf: bool,
    deadline: Deadline,
    include_tokens: bool,
) -> dict[str, Any]:
    started = time.perf_counter()
    budget = deadline.child(PAGE_TIMEOUT_S)
    structures: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    try:
        image = rendering.render_page(path, page_no) if is_pdf else rendering.load_image(path)
    except Exception as e:
        logger.warning(f"page {page_no} could not be rendered: {e}")
        return _page(page_no, structures, [_error(page_no, "render", e)], started)

    height, width = int(image.shape[0]), int(image.shape[1])

    try:
        crops, boxes = recognition.segment(image)
    except Exception as e:
        logger.warning(f"page {page_no} segmentation failed: {e}")
        crops, boxes = [], None
        errors.append(_error(page_no, "segment", e))
    finally:
        del image

    if len(crops) > MAX_STRUCTURES_PER_PAGE:
        errors.append(
            _error(page_no, "limit",
                   f"{len(crops)} structures detected; only the first {MAX_STRUCTURES_PER_PAGE} were read")
        )
        crops = crops[:MAX_STRUCTURES_PER_PAGE]
        if boxes is not None:
            boxes = boxes[:MAX_STRUCTURES_PER_PAGE]  # stay aligned with the crops

    for index, crop in enumerate(crops):
        if budget.expired():
            errors.append(
                _error(page_no, "deadline",
                       f"page budget spent after {index} of {len(crops)} structures")
            )
            break
        try:
            smiles, tokens = recognition.predict(crop)
        except Exception as e:
            logger.warning(f"page {page_no} structure {index} failed: {e}")
            errors.append(_error(page_no, "predict", e))
            continue

        if not smiles:
            continue

        try:
            props = chem.properties(smiles)
        except Exception as e:
            logger.warning(f"page {page_no} structure {index} property extraction failed: {e}")
            errors.append(_error(page_no, "properties", e))
            props = None

        structures.append({
            "page": page_no,
            "index": index,
            "smiles": smiles,
            "bbox": boxes[index] if boxes is not None else None,
            "confidence": confidence.summarize([p for _, p in tokens]),
            "tokens": ([{"token": t, "confidence": p} for t, p in tokens]
                       if include_tokens else None),
            "properties": props,
        })

    return _page(page_no, structures, errors, started, width, height)


def _page(
    page_no: int,
    structures: list,
    errors: list,
    started: float,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    return {
        "page": page_no,
        "width": width,  # bbox coordinates are in these pixels
        "height": height,
        "structure_count": len(structures),
        "structures": structures,
        "errors": errors,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def _error(page_no: int, stage: str, detail: Any) -> dict[str, Any]:
    return {"page": page_no, "stage": stage, "message": str(detail)}
