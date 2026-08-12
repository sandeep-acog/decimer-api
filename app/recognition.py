"""Adapters around DECIMER and DECIMER-Segmentation.

Everything version-specific about those libraries is contained here. The imports
are deferred because they load ~3 GB of TensorFlow SavedModels as a side effect.
"""
import inspect
import os
import threading
from pathlib import Path
from typing import Any

from .errors import ModelUnavailable
from .logging_setup import logger

# Where the Dockerfile bakes the weights. pystow falls back to $HOME/.data when
# PYSTOW_HOME is unset, which is what a local run outside the image would use.
MODEL_ROOT = os.environ.get("PYSTOW_HOME") or str(Path.home() / ".data")

# Checked before importing the libraries. They download missing models at import
# time, and on a host with no outbound access that hangs on a dead socket instead
# of failing — so an absent file has to be caught here, while we can still say
# something useful about it. The Dockerfile asserts the same paths at build time.
_EXPECTED_MODELS = (
    "DECIMER-V2/DECIMER_model/saved_model.pb",
    "DECIMER-V2/DECIMER_HandDrawn_model/saved_model.pb",
    "DECIMER-Segmentation_model/mask_rcnn_molecule.h5",
)

_load_lock = threading.Lock()
_segment_fn: Any = None
_predict_fn: Any = None
_load_error: str | None = None
_supports_bboxes = False


def load() -> None:
    """Import the libraries, loading their models. Safe to call repeatedly."""
    global _segment_fn, _predict_fn, _load_error, _supports_bboxes

    with _load_lock:
        if _predict_fn is not None:
            return

        _require_models()
        try:
            from DECIMER import predict_SMILES
            from decimer_segmentation import segment_chemical_structures
        except Exception as e:
            _load_error = str(e)
            logger.exception("model load failed")
            raise ModelUnavailable(f"models could not be loaded: {e}")

        _segment_fn = segment_chemical_structures
        _predict_fn = predict_SMILES
        _supports_bboxes = _has_bbox_support(segment_chemical_structures)
        _load_error = None
        logger.info(f"models loaded (bounding boxes: {_supports_bboxes})")


def _require_models() -> None:
    """Fail loudly now rather than let the libraries reach for the network."""
    global _load_error

    missing = [p for p in _EXPECTED_MODELS if not os.path.exists(os.path.join(MODEL_ROOT, p))]
    if not missing:
        return

    _load_error = f"missing model files under {MODEL_ROOT}: {', '.join(missing)}"
    logger.error(
        f"{_load_error}. They are baked in at build time; this image was built "
        "without them, and this host may not be able to download them."
    )
    raise ModelUnavailable(_load_error)


def _has_bbox_support(fn: Any) -> bool:
    """Older segmenter builds have no return_bboxes; ask before passing it."""
    try:
        return "return_bboxes" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def is_ready() -> bool:
    return _predict_fn is not None


def load_error() -> str | None:
    return _load_error


def segment(page_bgr) -> tuple[list[Any], list[dict[str, int]] | None]:
    """Crop every chemical structure on a page, with each crop's box.

    Boxes are None when this build can't supply them or returned them in a shape
    we can't trust; the crops themselves are unaffected either way.
    """
    load()
    if not _supports_bboxes:
        return _as_list(_segment_fn(page_bgr, expand=True)), None

    segments, raw = _segment_fn(page_bgr, expand=True, return_bboxes=True)
    crops = _as_list(segments)
    return crops, _boxes(raw, len(crops))


def _as_list(value: Any) -> list[Any]:
    return list(value) if value is not None else []


def _boxes(raw: Any, expected: int) -> list[dict[str, int]] | None:
    """Swap the segmenter's (y0, x0, y1, x1) into named pixel coordinates.

    Boxes track the expanded masks, so they match the crops we return. A count
    mismatch means we can no longer say which box belongs to which structure —
    drop them all rather than label a structure with someone else's location.
    """
    boxes = _as_list(raw)
    if len(boxes) != expected:
        logger.warning(f"{len(boxes)} boxes for {expected} structures; dropping boxes")
        return None

    try:
        return [
            {"x1": int(x0), "y1": int(y0), "x2": int(x1), "y2": int(y1)}
            for y0, x0, y1, x1 in boxes
        ]
    except (TypeError, ValueError):
        logger.warning("unexpected bbox format from DECIMER-Segmentation; dropping boxes")
        return None


def predict(image) -> tuple[str, list[tuple[str, float]]]:
    """SMILES plus per-token confidence for one cropped structure.

    With confidence=True DECIMER returns (smiles, [(token, score), ...]), the
    scores being the decoder's own per-token probabilities.
    """
    load()
    return _normalize(_predict_fn(image, confidence=True))


def _normalize(raw: Any) -> tuple[str, list[tuple[str, float]]]:
    # a bare string means this build ignored confidence=True
    if isinstance(raw, str):
        logger.warning("DECIMER returned no confidence scores")
        return raw.strip(), []

    smiles, pairs = raw
    return str(smiles).strip(), _tokens(pairs)


def _tokens(pairs: Any) -> list[tuple[str, float]]:
    """Keep the SMILES even if the confidence list is shaped unexpectedly."""
    tokens: list[tuple[str, float]] = []
    try:
        for token, score in pairs:
            tokens.append((str(token), float(score)))  # score is a numpy float32
    except (TypeError, ValueError):
        logger.warning("unexpected confidence format from DECIMER; dropping token scores")
        return []
    return tokens
