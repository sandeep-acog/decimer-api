"""Adapters around DECIMER and DECIMER-Segmentation.

Everything version-specific about those libraries is contained here. The imports
are deferred because they load ~3 GB of TensorFlow SavedModels as a side effect.
"""
import threading
from typing import Any

from .errors import ModelUnavailable
from .logging_setup import logger

_load_lock = threading.Lock()
_segment_fn: Any = None
_predict_fn: Any = None
_load_error: str | None = None


def load() -> None:
    """Import the libraries, loading their models. Safe to call repeatedly."""
    global _segment_fn, _predict_fn, _load_error

    with _load_lock:
        if _predict_fn is not None:
            return
        try:
            from DECIMER import predict_SMILES
            from decimer_segmentation import segment_chemical_structures
        except Exception as e:
            _load_error = str(e)
            logger.exception("model load failed")
            raise ModelUnavailable(f"models could not be loaded: {e}")

        _segment_fn = segment_chemical_structures
        _predict_fn = predict_SMILES
        _load_error = None
        logger.info("models loaded")


def is_ready() -> bool:
    return _predict_fn is not None


def load_error() -> str | None:
    return _load_error


def segment(page_bgr) -> list[Any]:
    """Crop every chemical structure found on a page image."""
    load()
    segments = _segment_fn(page_bgr, expand=True)
    return list(segments) if segments is not None else []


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
