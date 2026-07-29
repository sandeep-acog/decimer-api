from fastapi import FastAPI, UploadFile, HTTPException
from decimer_segmentation import segment_chemical_structures
from DECIMER import predict_SMILES
from pdf2image import convert_from_path
from pdf2image.exceptions import PDFPageCountError, PDFSyntaxError
import tempfile, shutil, os, gc, logging
import numpy as np

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("decimer-api")

SUPPORTED = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}

app = FastAPI()

@app.post("/predict")
def predict(file: UploadFile):
    # --- validate input ---
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided.")
    suffix = os.path.splitext(file.filename)[1].lower()
    if suffix not in SUPPORTED:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Supported: {sorted(SUPPORTED)}",
        )

    # --- save upload to a temp file ---
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            shutil.copyfileobj(file.file, tmp)
            path = tmp.name
    except Exception as e:
        logger.exception("Failed to save upload")
        raise HTTPException(status_code=500, detail=f"Could not save upload: {e}")

    results = []
    page_errors = []

    try:
        if suffix == ".pdf":
            # --- rasterize: catch corrupt / unreadable PDFs as client errors ---
            try:
                pages = convert_from_path(path, dpi=200)
            except (PDFPageCountError, PDFSyntaxError) as e:
                raise HTTPException(status_code=400,
                                    detail=f"Invalid or corrupt PDF: {e}")
            except Exception as e:
                # poppler missing, etc. — this is a server-side problem
                logger.exception("PDF rasterization failed")
                raise HTTPException(status_code=500,
                                    detail=f"Failed to render PDF: {e}")

            if not pages:
                raise HTTPException(status_code=400,
                                    detail="PDF contained no readable `pages.")

            # --- process one page at a time; isolate per-page failures ---
            for i, page_img in enumerate(pages, start=1):
                try:
                    page_arr = np.array(page_img)[:, :, ::-1]  # RGB -> BGR
                    segments = segment_chemical_structures(page_arr, expand=True)
                    for seg in segments:
                        try:
                            results.append(predict_SMILES(seg))
                        except Exception as e:
                            logger.warning(f"predict failed on page {i}: {e}")
                            page_errors.append({"page": i, "error": str(e)})
                except Exception as e:
                    logger.warning(f"segmentation failed on page {i}: {e}")
                    page_errors.append({"page": i, "error": str(e)})
                finally:
                    page_img.close()
                    del page_img
                    gc.collect()
        else:
            # --- single image ---
            try:
                results = [predict_SMILES(path)]
            except Exception as e:
                logger.exception("Prediction failed on image")
                raise HTTPException(status_code=500,
                                    detail=f"Prediction failed: {e}")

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