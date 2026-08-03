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

# Import DECIMER at build time. This is the exact step that has been failing at
# container start: it downloads the SavedModels and runs tf.saved_model.load. Do
# it here and a bad dependency set fails the build instead of the first request,
# and the model files are baked into the image instead of fetched on every cold
# start.
RUN python -c "from DECIMER import predict_SMILES; print('DECIMER import OK')"

COPY main.py .
COPY app ./app
COPY static ./static

EXPOSE 8000

# liveness only; /readyz is what reports whether the models finished loading
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

# one worker on purpose: the models are ~3 GB and a second copy would not fit
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]