"""Runtime settings. Every value can be overridden by environment variable."""
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


PDF_SUFFIX = ".pdf"
SUPPORTED_SUFFIXES = {PDF_SUFFIX, ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}

DPI = _int("DECIMER_DPI", 200)
INCLUDE_TOKENS = _bool("DECIMER_INCLUDE_TOKENS", True)

# Caps. Every one of these turns an unbounded document into a bounded one.
MAX_UPLOAD_BYTES = _int("DECIMER_MAX_UPLOAD_MB", 100) * 1024 * 1024
MAX_PAGES = _int("DECIMER_MAX_PAGES", 200)
MAX_STRUCTURES_PER_PAGE = _int("DECIMER_MAX_STRUCTURES_PER_PAGE", 50)

# Deadlines, checked between pages and between structures.
DOCUMENT_TIMEOUT_S = _float("DECIMER_DOCUMENT_TIMEOUT_S", 1800.0)
PAGE_TIMEOUT_S = _float("DECIMER_PAGE_TIMEOUT_S", 300.0)

# How long a synchronous request waits for the inference slot before giving up
# with 429. Zero means fail immediately so the caller can back off.
SYNC_QUEUE_WAIT_S = _float("DECIMER_SYNC_QUEUE_WAIT_S", 0.0)

# Job store for the test page only.
JOB_TTL_S = _float("DECIMER_JOB_TTL_S", 3600.0)
MAX_JOBS = _int("DECIMER_MAX_JOBS", 200)

# ECFP (Morgan) fingerprint. Radius 2 is the standard "ECFP4" diameter-4 flavor.
ECFP_RADIUS = _int("DECIMER_ECFP_RADIUS", 2)
ECFP_N_BITS = _int("DECIMER_ECFP_NBITS", 2048)

STATIC_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static"
)
