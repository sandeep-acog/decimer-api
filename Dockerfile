FROM python:3.10-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

RUN apt-get update && apt-get install -y --no-install-recommends \
        poppler-utils libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY constraints.txt .

# TensorFlow goes in first, on its own. Installing it in the same command as
# decimer-segmentation let the resolver satisfy that package's
# `tensorflow<=2.15.1` cap with a different TF build and overwrite part of this
# one, leaving compiled extensions and Python sources from two versions mixed in
# site-packages. That mismatch is what produced the rotating AttributeErrors in
# tf.saved_model.load ('FuncGraph' object has no attribute 'is_set',
# EagerContextThreadLocalData, "Can not convert a FuncGraph into a Operation") —
# same Dockerfile, different failure each rebuild.
#
# CPU-ONLY FOR NOW. Plain `tensorflow` has no CUDA and runs on CPU. This also
# drops the ~2 GB of nvidia-* wheels from the image.
RUN uv pip install --system --no-cache -c constraints.txt \
        "tensorflow==2.15.0.post1" "numpy<2"

# To go back to GPU: swap the line above for the one below and restore
# `--gpus` in decimer.sh. tensorflow[and-cuda] pulls the CUDA + cuDNN wheels
# that match the TF version; without the extra, TF falls back to CPU silently
# even when --gpus succeeds. Only the NVIDIA driver + nvidia-container-toolkit
# need to exist on the host.
# RUN uv pip install --system --no-cache -c constraints.txt \
#         "tensorflow[and-cuda]==2.15.0.post1" "numpy<2"

# Everything else, with TensorFlow and numpy held by the same constraints. A
# transitive requirement that disagrees now fails the build loudly instead of
# silently replacing files underneath the TensorFlow installed above.
RUN uv pip install --system --no-cache -c constraints.txt \
        decimer decimer-segmentation \
        fastapi "uvicorn[standard]" python-multipart pdf2image

# RDKit: derives canonical/isomeric SMILES, InChI, InChIKey and ECFP fingerprints
# from a SMILES string. Self-contained wheel with no TensorFlow-affecting
# transitive deps, but kept on its own line anyway per the rule above.
RUN uv pip install --system --no-cache -c constraints.txt rdkit

# Some RDKit builds silently omit InChI support (MolToInchi returns '' instead
# of failing), which would only surface later as every inchi/inchikey field
# quietly going null. Catch that at build time instead.
RUN python -c "from rdkit import Chem; m = Chem.MolFromSmiles('CCO'); \
assert Chem.MolToInchi(m), 'RDKit built without InChI support'; print('RDKit import OK')"

# --- Models -------------------------------------------------------------
# Every weight file must be inside the image. The target hosts cannot reach the
# internet without an approved exception, so anything not baked here is not a
# slow first request — it is a container that never becomes ready, because a
# blocked outbound connection hangs until TCP gives up and then raises.
#
# Both libraries download at *import* time, not on first use
# (DECIMER/decimer.py:111 and decimer_segmentation.py:180 are module-level), so
# importing them during the build is what puts the files on disk.
#
# PYSTOW_HOME pins where they land. Without it pystow uses $HOME/.data, which
# would move if the container ever ran as a non-root user and send the libraries
# looking for models that are not there.
ENV PYSTOW_HOME=/opt/models

# DECIMER: ~570 MB, printed and hand-drawn SavedModels. This is also the step
# that has been failing at container start, so a bad dependency set fails the
# build here instead.
RUN python -c "from DECIMER import predict_SMILES; print('DECIMER import OK')"

# Segmentation: ~260 MB of Mask R-CNN weights. Previously fetched on first
# start, which is the download this image is meant to eliminate.
RUN python -c "import decimer_segmentation; print('segmentation import OK')"

# Refuse to ship an image that would download at runtime. app/recognition.py
# checks these same paths at startup; keep the two lists in step.
RUN python - <<'PY'
import os
import sys

root = os.environ["PYSTOW_HOME"]
expected = [
    "DECIMER-V2/DECIMER_model/saved_model.pb",
    "DECIMER-V2/DECIMER_HandDrawn_model/saved_model.pb",
    "DECIMER-Segmentation_model/mask_rcnn_molecule.h5",
]
missing = [p for p in expected if not os.path.exists(os.path.join(root, p))]
if missing:
    sys.exit("models missing from the image: " + ", ".join(missing))

size = sum(
    os.path.getsize(os.path.join(d, f))
    for d, _, files in os.walk(root)
    for f in files
)
print(f"baked {size / 1e9:.2f} GB of models into {root}")
PY

COPY main.py .
COPY app ./app
COPY static ./static

EXPOSE 8000

# liveness only; /readyz is what reports whether the models finished loading
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

# one worker on purpose: the models are ~3 GB and a second copy would not fit
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]