"""HTTP routes."""
import os

from fastapi import APIRouter, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import chem, concurrency, jobs, pipeline, recognition, uploads
from .concurrency import inference_slot
from .config import INCLUDE_TOKENS, STATIC_DIR, SYNC_QUEUE_WAIT_S
from .errors import ModelUnavailable
from .schemas import ErrorResponse, JobAccepted, PredictResponse, PropertiesResponse, SmilesRequest

router = APIRouter()

_ERRORS = {
    400: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


@router.post("/predict", response_model=PredictResponse, responses=_ERRORS)
def predict(
    file: UploadFile,
    include_tokens: bool = Query(
        default=INCLUDE_TOKENS,
        description="Set false to drop per-token confidences and shrink the response.",
    ),
):
    """Extract SMILES from one PDF or image. Blocks until the document is done.

    This is the endpoint for machine consumers: nothing is retained server-side,
    so a restart can never strand work that the caller's queue thinks is running.
    """
    suffix = uploads.validated_suffix(file)
    path = uploads.save_upload(file, suffix)
    try:
        with inference_slot(SYNC_QUEUE_WAIT_S):
            return pipeline.process_document(
                path, suffix, filename=file.filename, include_tokens=include_tokens
            )
    finally:
        uploads.remove(path)


@router.post("/properties", response_model=PropertiesResponse, responses=_ERRORS)
def properties(payload: SmilesRequest):
    """Canonical/isomeric SMILES, InChI, InChIKey and ECFP for one SMILES string.

    Stateless and independent of /predict: call it again with an edited SMILES
    (e.g. a user correction in the caller's UI) to get the same properties
    recomputed for the new string. Does not touch the DECIMER models or the
    inference slot, so it is never rejected as busy.
    """
    return {"smiles": payload.smiles, "properties": chem.properties(payload.smiles)}


@router.post("/jobs", status_code=202, response_model=JobAccepted, responses=_ERRORS)
def create_job(file: UploadFile):
    """Accept a file and return immediately. Poll GET /jobs/{id}. Used by the test page."""
    suffix = uploads.validated_suffix(file)
    path = uploads.save_upload(file, suffix)
    return jobs.submit(path, suffix, file.filename)


@router.get("/jobs/{job_id}", responses=_ERRORS)
def get_job(job_id: str):
    return jobs.get(job_id)


@router.get("/healthz")
def healthz():
    """Liveness: the process is up. Says nothing about the models."""
    return {"status": "ok"}


@router.get("/readyz", responses={503: {"model": ErrorResponse}})
def readyz():
    """Readiness: models loaded and able to serve. 503 while warming up."""
    if not recognition.is_ready():
        raise ModelUnavailable(recognition.load_error() or "models are still loading")
    return {"status": "ready", "busy": concurrency.busy()}


@router.get("/", include_in_schema=False)
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(path):
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "not_found", "message": "static/index.html is missing"}},
        )
    return FileResponse(path, media_type="text/html")
