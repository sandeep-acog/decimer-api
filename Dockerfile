FROM python:3.10-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

RUN apt-get update && apt-get install -y --no-install-recommends \
        poppler-utils libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# tensorflow[and-cuda] pulls the CUDA + cuDNN wheels that match the TF version.
# Plain `tensorflow` has no CUDA and silently runs on CPU. Only the NVIDIA
# driver + nvidia-container-toolkit need to exist on the host.
#
# The version is pinned because 2.15.1 — what decimer-segmentation's
# `tensorflow<=2.15.1` cap otherwise resolves to — ships a compiled binary that
# disagrees with its own Python sources, so importing DECIMER dies in
# tf.saved_model.load with "'FuncGraph' object has no attribute 'is_set'".
# 2.15.0.post1 is the release that fixed the `and-cuda` extra in 2.15.0.
RUN uv pip install --system --no-cache \
        decimer decimer-segmentation "numpy<2" \
        "tensorflow[and-cuda]==2.15.0.post1" \
        fastapi "uvicorn[standard]" python-multipart pdf2image

COPY main.py .
COPY static ./static

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]