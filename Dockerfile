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
# DECIMER (predict_SMILES) downloads its weights at *import* time via pystow
# (DECIMER/decimer.py: `tokenizer, DECIMER_V2, DECIMER_Hand_drawn =
# get_models(model_urls)` runs at module level), so importing it during the
# build is what puts those files on disk.
#
# decimer-segmentation does NOT behave the same way, despite once having been
# assumed to here: as of at least 1.3.0 through the current 1.5.0, it has never
# used pystow, and it loads its Mask R-CNN weights lazily — only the first
# time segment_chemical_structures() actually runs — into a file next to its
# own module (decimer_segmentation/mask_rcnn_molecule.h5 inside site-packages).
# `import decimer_segmentation` alone does not download anything, so it must be
# forced by calling get_model() directly, or the file is silently absent from
# the image and the first real request on a network-isolated host fails
# reaching out to Zenodo instead of using a baked-in file.
#
# PYSTOW_HOME pins where DECIMER's weights land. Without it pystow uses
# $HOME/.data, which would move if the container ever ran as a non-root user
# and send the library looking for models that are not there.
ENV PYSTOW_HOME=/opt/models

# DECIMER: ~570 MB, printed and hand-drawn SavedModels. This is also the step
# that has been failing at container start, so a bad dependency set fails the
# build here instead.
RUN python -c "from DECIMER import predict_SMILES; print('DECIMER import OK')"

# Segmentation: ~260 MB of Mask R-CNN weights. get_model() is what actually
# triggers the download and builds the Keras model (validating the weights
# load, not just that the bytes arrived) — plain `import decimer_segmentation`
# does neither.
RUN python -c "\
from decimer_segmentation.decimer_segmentation import get_model; \
get_model(); \
print('segmentation model loaded OK')"

# Refuse to ship an image that would download at runtime. app/recognition.py
# checks these same locations at startup (see segmentation_model_path() there)
# — keep this in step with it.
RUN python - <<'PY'
import inspect
import os
import sys

from decimer_segmentation.decimer_segmentation import segment_chemical_structures

root = os.environ["PYSTOW_HOME"]
missing = [
    p for p in (
        "DECIMER-V2/DECIMER_model/saved_model.pb",
        "DECIMER-V2/DECIMER_HandDrawn_model/saved_model.pb",
    )
    if not os.path.exists(os.path.join(root, p))
]

# decimer-segmentation stores its weights next to its own module file, not
# under PYSTOW_HOME.
seg_model = os.path.join(
    os.path.dirname(inspect.getfile(segment_chemical_structures)), "mask_rcnn_molecule.h5"
)
if not os.path.exists(seg_model):
    missing.append(seg_model)

if missing:
    sys.exit("models missing from the image: " + ", ".join(missing))

size = sum(
    os.path.getsize(os.path.join(d, f))
    for d, _, files in os.walk(root)
    for f in files
) + os.path.getsize(seg_model)
print(f"baked {size / 1e9:.2f} GB of models into {root} and {os.path.dirname(seg_model)}")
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