from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from decimer_segmentation import segment_chemical_structures
from DECIMER import predict_SMILES
from pdf2image import convert_from_path, pdfinfo_from_path
from pdf2image.exceptions import PDFPageCountError, PDFSyntaxError
import tempfile, shutil, os, gc, logging, queue, threading, time, uuid, sys
import numpy as np

# Configure this logger directly rather than via logging.basicConfig(): the
# TensorFlow import above pulls in absl.logging, which attaches a handler to the
# root logger, and basicConfig() is documented to do nothing when root already
# has handlers. That left root at its default WARNING level and silently
# swallowed every logger.info() below.
logger = logging.getLogger("decimer-api")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(name)s] %(message)s", datefmt="%H:%M:%S"))
    logger.addHandler(_handler)
logger.propagate = False        # our own handler emits; don't double-print via root

SUPPORTED = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
DPI = 200

# psutil is deliberately NOT a dependency. Adding anything to the Dockerfile's
# install line re-resolves every unpinned package in it, and this image is
# version-fragile (see the pinning note there). /proc/self/statm is what the
# container actually uses; psutil is only picked up if it happens to be present.
try:
    import psutil
    _proc = psutil.Process()
except ImportError:
    _proc = None


def _rss_mb() -> float:
    """Resident memory of this process in MB, or 0.0 if it can't be measured."""
    if _proc is not None:
        return _proc.memory_info().rss / (1024 * 1024)
    try:
        # Linux: field 2 of statm is the resident set size, in pages.
        with open("/proc/self/statm") as f:
            pages = int(f.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except (OSError, ValueError, IndexError):
        return 0.0

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI()


# ----------------------------------------------------------------------------
# upload handling
# ----------------------------------------------------------------------------

def _validated_suffix(file: UploadFile) -> str:
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided.")
    suffix = os.path.splitext(file.filename)[1].lower()
    if suffix not in SUPPORTED:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Supported: {sorted(SUPPORTED)}",
        )
    return suffix


def _save_upload(file: UploadFile, suffix: str) -> str:
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            shutil.copyfileobj(file.file, tmp)
            return tmp.name
    except Exception as e:
        logger.exception("Failed to save upload")
        raise HTTPException(status_code=500, detail=f"Could not save upload: {e}")


# ----------------------------------------------------------------------------
# core recognition pipeline
# ----------------------------------------------------------------------------

def _noop(**kwargs):
    pass


def _pdf_page_count(path: str) -> int:
    """Page count, without rasterizing anything."""
    try:
        return int(pdfinfo_from_path(path)["Pages"])
    except (PDFPageCountError, PDFSyntaxError) as e:
        raise HTTPException(status_code=400, detail=f"Invalid or corrupt PDF: {e}")
    except Exception as e:
        # poppler missing, etc. — this is a server-side problem
        logger.exception("Could not read PDF page count")
        raise HTTPException(status_code=500, detail=f"Failed to read PDF: {e}")


def _render_page(path: str, page_no: int):
    """Rasterize exactly one page.

    Deliberately not `convert_from_path(path)` — that form renders the whole
    document into memory at once, which defeats the page-by-page loop below and
    exhausts RAM on long PDFs.
    """
    pages = convert_from_path(path, dpi=DPI, first_page=page_no, last_page=page_no)
    if not pages:
        raise RuntimeError("page could not be rendered")
    return pages[0]


def _process(path: str, suffix: str, progress=_noop, label: str = ""):
    """Extract SMILES from a saved file.

    `progress(**fields)` is called after each page so callers can report status.
    Per-page failures are collected rather than aborting the whole document.

    Wall time and resident memory are logged per page and for the document as a
    whole. Peak RSS is sampled at page boundaries, so it tracks what the process
    settles at between pages rather than the true intra-page high-water mark.
    """
    results = []
    page_errors = []

    tag = label or os.path.basename(path)
    doc_t0 = time.perf_counter()
    rss_start = _rss_mb()
    rss_peak = rss_start

    if suffix == ".pdf":
        total = _pdf_page_count(path)
        if total < 1:
            raise HTTPException(status_code=400,
                                detail="PDF contained no readable pages.")
        progress(stage="processing", page=0, total=total, count=0)

        # --- one page at a time; isolate per-page failures ---
        for i in range(1, total + 1):
            page_img = None
            page_t0 = time.perf_counter()
            found_before = len(results)
            try:
                page_img = _render_page(path, i)
                page_arr = np.array(page_img)[:, :, ::-1]  # RGB -> BGR
                segments = segment_chemical_structures(page_arr, expand=True)
                for seg in segments:
                    try:
                        results.append(predict_SMILES(seg))
                    except Exception as e:
                        logger.warning(f"predict failed on page {i}: {e}")
                        page_errors.append({"page": i, "error": str(e)})
            except Exception as e:
                logger.warning(f"page {i} failed: {e}")
                page_errors.append({"page": i, "error": str(e)})
            finally:
                if page_img is not None:
                    page_img.close()
                del page_img
                gc.collect()
                rss = _rss_mb()                 # after gc, so it reflects what stuck
                rss_peak = max(rss_peak, rss)
                logger.info(
                    f"[{tag}] page {i}/{total} | {time.perf_counter() - page_t0:.2f}s "
                    f"| structures={len(results) - found_before} "
                    f"| rss={rss:.1f}MB"
                )
                progress(stage="processing", page=i, total=total,
                         count=len(results))
    else:
        # --- single image ---
        progress(stage="processing", page=0, total=1, count=0)
        try:
            results = [predict_SMILES(path)]
        except Exception as e:
            logger.exception("Prediction failed on image")
            raise HTTPException(status_code=500, detail=f"Prediction failed: {e}")
        rss_peak = max(rss_peak, _rss_mb())
        progress(stage="processing", page=1, total=1, count=len(results))

    rss_end = _rss_mb()
    logger.info(
        f"[{tag}] DONE | {time.perf_counter() - doc_t0:.2f}s "
        f"| structures={len(results)} | page_errors={len(page_errors)} "
        f"| rss {rss_start:.1f} -> {rss_end:.1f}MB "
        f"(delta {rss_end - rss_start:+.1f}, peak {rss_peak:.1f})"
    )

    return results, page_errors


# ----------------------------------------------------------------------------
# synchronous API — unchanged contract, used by curl / scripts / /docs
# ----------------------------------------------------------------------------

@app.post("/predict")
def predict(file: UploadFile):
    suffix = _validated_suffix(file)
    path = _save_upload(file, suffix)

    try:
        results, page_errors = _process(path, suffix, label=file.filename or "")
    except HTTPException:
        raise                       # already a clean HTTP error, pass through
    except Exception as e:
        logger.exception("Unexpected error")
        raise HTTPException(status_code=500, detail=f"Unexpected error: {e}")
    finally:
        if os.path.exists(path):
            os.remove(path)         # always clean up temp file

    return {
        "count": len(results),
        "smiles": results,
        "pages_with_errors": page_errors,   # empty list if everything worked
    }


# ----------------------------------------------------------------------------
# job queue — used by the web UI: returns immediately, client polls
# ----------------------------------------------------------------------------

JOB_TTL = 3600          # keep finished jobs for an hour, then drop them
MAX_JOBS = 200          # hard cap so a busy day can't grow memory without bound

_jobs: dict = {}
_jobs_lock = threading.Lock()
_job_queue: queue.Queue = queue.Queue()


def _prune_jobs():
    """Drop expired jobs, then trim to MAX_JOBS. Caller must hold _jobs_lock."""
    now = time.time()
    for jid in [j["id"] for j in _jobs.values()
                if j["finished_at"] and now - j["finished_at"] > JOB_TTL]:
        del _jobs[jid]

    if len(_jobs) > MAX_JOBS:
        finished = sorted((j for j in _jobs.values() if j["finished_at"]),
                          key=lambda j: j["finished_at"])
        for j in finished[: len(_jobs) - MAX_JOBS]:
            del _jobs[j["id"]]


def _update(job_id: str, **fields):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _queued_behind(job: dict) -> int:
    """How many jobs are ahead of this one. Caller must hold _jobs_lock."""
    return sum(1 for j in _jobs.values()
               if j["status"] in ("queued", "running")
               and j["created_at"] < job["created_at"])


def _worker():
    """Single consumer: one document is processed at a time.

    The models sit at ~3 GB resident and each in-flight page adds hundreds of MB
    on top, so processing documents concurrently trades throughput for swap
    thrashing. The UI makes it easy to submit several at once — serializing here
    is what keeps that safe.
    """
    while True:
        job_id = _job_queue.get()
        try:
            with _jobs_lock:
                job = _jobs.get(job_id)
                if job is None:              # evicted before it ever ran
                    continue
                path, suffix = job["_path"], job["_suffix"]
                label = job["filename"] or job_id
                job["status"] = "running"
                job["stage"] = "processing"
                job["started_at"] = time.time()

            try:
                results, page_errors = _process(
                    path, suffix, progress=lambda **kw: _update(job_id, **kw),
                    label=label,
                )
                _update(job_id, status="done", stage="done",
                        count=len(results), smiles=results,
                        pages_with_errors=page_errors, finished_at=time.time())
            except HTTPException as e:
                _update(job_id, status="error", stage="error",
                        error=str(e.detail), status_code=e.status_code,
                        finished_at=time.time())
            except Exception as e:
                logger.exception(f"Job {job_id} failed")
                _update(job_id, status="error", stage="error",
                        error=f"Unexpected error: {e}", status_code=500,
                        finished_at=time.time())
            finally:
                if os.path.exists(path):
                    os.remove(path)
                gc.collect()
        finally:
            _job_queue.task_done()


threading.Thread(target=_worker, daemon=True, name="decimer-worker").start()


def _public(job: dict) -> dict:
    """The job minus internal bookkeeping (temp path, etc.)."""
    return {k: v for k, v in job.items() if not k.startswith("_")}


@app.post("/jobs", status_code=202)
def create_job(file: UploadFile):
    """Accept a file and return immediately. Poll GET /jobs/{id} for the result."""
    suffix = _validated_suffix(file)
    path = _save_upload(file, suffix)

    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "filename": file.filename,
        "status": "queued",         # queued | running | done | error
        "stage": "queued",
        "page": 0,
        "total": None,              # unknown until the PDF is opened
        "count": 0,
        "smiles": [],
        "pages_with_errors": [],
        "error": None,
        "created_at": time.time(),
        "started_at": None,
        "finished_at": None,
        "_path": path,
        "_suffix": suffix,
    }

    with _jobs_lock:
        _prune_jobs()
        _jobs[job_id] = job
        ahead = _queued_behind(job)

    _job_queue.put(job_id)
    return {"id": job_id, "status": "queued", "queued_behind": ahead}


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Unknown job — it may have expired. Results are kept for one hour.",
            )
        payload = _public(job)
        if job["status"] == "queued":
            payload["queued_behind"] = _queued_behind(job)
    return payload


# ----------------------------------------------------------------------------
# web UI
# ----------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(path):
        return JSONResponse(
            status_code=404,
            content={"detail": "UI not found — expected static/index.html next to main.py."},
        )
    return FileResponse(path, media_type="text/html")
