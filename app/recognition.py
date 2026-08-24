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

# Where the Dockerfile bakes DECIMER's own weights. pystow falls back to
# $HOME/.data when PYSTOW_HOME is unset, which is what a local run outside the
# image would use.
MODEL_ROOT = os.environ.get("PYSTOW_HOME") or str(Path.home() / ".data")

# DECIMER (predict_SMILES) downloads these at *import* time via pystow, so they
# must be checked before that import happens: on a host with no outbound
# access, a missing file becomes a hang on a dead socket instead of a clean
# error otherwise. The Dockerfile asserts the same paths at build time.
#
# decimer-segmentation is NOT in this list. Unlike DECIMER, it does not use
# pystow at all: it stores mask_rcnn_molecule.h5 next to its own module file
# and only loads it lazily, on the first real segment_chemical_structures()
# call — so `import decimer_segmentation` never touches the network, and its
# weight file can only be located (and checked) after that import. See
# _require_segmentation_model() below.
_EXPECTED_DECIMER_MODELS = (
    "DECIMER-V2/DECIMER_model/saved_model.pb",
    "DECIMER-V2/DECIMER_HandDrawn_model/saved_model.pb",
)

_SEGMENTATION_MODEL_FILENAME = "mask_rcnn_molecule.h5"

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

        _require_decimer_models()
        try:
            from DECIMER import predict_SMILES
            from decimer_segmentation import segment_chemical_structures
        except Exception as e:
            _load_error = str(e)
            logger.exception("model load failed")
            raise ModelUnavailable(f"models could not be loaded: {e}")

        # Only resolvable after the import: this is a path next to the
        # library's own module file, not a PYSTOW_HOME location. Checked now,
        # at startup, rather than left for the first real request — a missing
        # file would otherwise surface as a network timeout deep inside a
        # page's segmentation step instead of a clean model_unavailable.
        _require_segmentation_model(segment_chemical_structures)

        _segment_fn = segment_chemical_structures
        _predict_fn = predict_SMILES
        _supports_bboxes = _has_bbox_support(segment_chemical_structures)
        _load_error = None
        logger.info(f"models loaded (bounding boxes: {_supports_bboxes})")


def _require_decimer_models() -> None:
    """Fail loudly now rather than let DECIMER's import reach for the network."""
    global _load_error

    missing = [p for p in _EXPECTED_DECIMER_MODELS if not os.path.exists(os.path.join(MODEL_ROOT, p))]
    if not missing:
        return

    _load_error = f"missing model files under {MODEL_ROOT}: {', '.join(missing)}"
    logger.error(
        f"{_load_error}. They are baked in at build time; this image was built "
        "without them, and this host may not be able to download them."
    )
    raise ModelUnavailable(_load_error)


def segmentation_model_path(segment_fn: Any) -> str:
    """Where decimer-segmentation actually looks for its weights: a file next
    to its own module, resolved from the imported function itself rather than
    hardcoded, so a future repackaging can't silently desync this from reality
    the way the old PYSTOW_HOME assumption did. The Dockerfile's build-time
    verification step uses this same approach — keep the two in step.
    """
    module_dir = os.path.dirname(inspect.getfile(segment_fn))
    return os.path.join(module_dir, _SEGMENTATION_MODEL_FILENAME)


def _require_segmentation_model(segment_fn: Any) -> None:
    global _load_error

    path = segmentation_model_path(segment_fn)
    if os.path.exists(path):
        return

    _load_error = f"missing segmentation model file: {path}"
    logger.error(
        f"{_load_error}. decimer-segmentation stores its weights next to its "
        "own module rather than under PYSTOW_HOME, and loads them lazily on "
        "first use — the Dockerfile must call get_model() directly at build "
        "time (importing the module alone does not download it)."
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
