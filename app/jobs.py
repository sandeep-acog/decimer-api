"""In-memory job queue behind the browser test page.

Not the integration contract. State lives in this process and is lost on restart;
machine consumers should call POST /predict and let their own queue own retries.
"""
import gc
import queue
import threading
import time
import uuid
from typing import Any

from . import pipeline, uploads
from .concurrency import inference_slot
from .config import JOB_TTL_S, MAX_JOBS
from .errors import DecimerError, JobNotFound
from .logging_setup import logger

_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()
_queue: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None


def start_worker() -> None:
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_run, daemon=True, name="decimer-jobs")
        _worker.start()


def submit(path: str, suffix: str, filename: str | None) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "filename": filename,
        "status": "queued",  # queued | running | done | error
        "stage": "queued",
        "page": 0,
        "total": None,  # unknown until the PDF is opened
        "count": 0,
        "result": None,
        "error": None,
        "error_code": None,
        "created_at": time.time(),
        "started_at": None,
        "finished_at": None,
        "_path": path,
        "_suffix": suffix,
    }

    with _lock:
        _prune()
        _jobs[job_id] = job
        ahead = _queued_behind(job)

    _queue.put(job_id)
    return {"id": job_id, "status": "queued", "queued_behind": ahead}


def get(job_id: str) -> dict[str, Any]:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            raise JobNotFound("unknown job; results are kept for one hour")
        payload = _public(job)
        if job["status"] == "queued":
            payload["queued_behind"] = _queued_behind(job)
    return payload


def _run() -> None:
    while True:
        job_id = _queue.get()
        try:
            _run_one(job_id)
        except Exception:
            logger.exception(f"job {job_id} crashed")
        finally:
            _queue.task_done()


def _run_one(job_id: str) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return  # evicted before it ever ran
        path, suffix = job["_path"], job["_suffix"]
        label = job["filename"] or job_id
        job.update(status="running", stage="processing", started_at=time.time())

    try:
        # background work waits its turn rather than failing with 429
        with inference_slot(wait_s=None):
            result = pipeline.process_document(
                path, suffix, filename=label,
                progress=lambda **kw: _update(job_id, **kw),
            )
        _update(job_id, status="done", stage="done", result=result,
                count=result["structure_count"], finished_at=time.time())
    except DecimerError as e:
        _update(job_id, status="error", stage="error", error=e.message,
                error_code=e.code, finished_at=time.time())
    except Exception as e:
        logger.exception(f"job {job_id} failed")
        _update(job_id, status="error", stage="error", error=str(e),
                error_code="internal_error", finished_at=time.time())
    finally:
        uploads.remove(path)
        gc.collect()


def _update(job_id: str, **fields: Any) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _prune() -> None:
    """Drop expired jobs, then trim to MAX_JOBS. Caller holds _lock."""
    now = time.time()
    for job_id in [j["id"] for j in _jobs.values()
                   if j["finished_at"] and now - j["finished_at"] > JOB_TTL_S]:
        del _jobs[job_id]

    if len(_jobs) > MAX_JOBS:
        finished = sorted((j for j in _jobs.values() if j["finished_at"]),
                          key=lambda j: j["finished_at"])
        for job in finished[: len(_jobs) - MAX_JOBS]:
            del _jobs[job["id"]]


def _queued_behind(job: dict[str, Any]) -> int:
    """How many jobs are ahead of this one. Caller holds _lock."""
    return sum(1 for j in _jobs.values()
               if j["status"] in ("queued", "running")
               and j["created_at"] < job["created_at"])


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if not k.startswith("_")}
