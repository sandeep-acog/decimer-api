#!/bin/bash
#SBATCH --job-name=decimer_api
#SBATCH --output=decimer_api_%j.out
#SBATCH --nodes=1
#SBATCH --nodelist=own3
#SBATCH --ntasks=1
#SBATCH --time=96:00:00

# DECIMER SMILES API — long-running FastAPI server.
# The container serves until the job's --time runs out or the job is cancelled.
#
# NOTE: no --gpus here. The image is python:3.10-slim with plain TensorFlow 2.14
# (no CUDA runtime), so it runs on CPU regardless. Requesting a GPU would just
# hold one idle. Give it CPUs and RAM instead (models are ~3 GB resident).

set -euo pipefail

IMAGE="decimer-api"
PORT=8000                                    # host port on the compute node
MODEL_VOLUME="decimer-models"                # caches the ~1 GB weights between runs
CONTAINER="decimer-api-${SLURM_JOB_ID:-manual}"   # :-manual so it also runs outside sbatch

# Build context: the repo checkout containing Dockerfile, main.py and static/.
BUILD_DIR_HOST="/shared/sandeep/decimer-api"

# Mount directories (Host -> Container)
DATA_DIR_HOST="/shared/sandeep/decimer/data"  # PDFs/images to process
mkdir -p "${DATA_DIR_HOST}"

# --- Build ---------------------------------------------------------------
# Safe to run every job: layers are cached, so a rebuild that only touches
# main.py or static/ takes seconds. The first build pulls ~1.5-2.5 GB
# (TensorFlow is the bulk) and takes a few minutes.
echo "Building ${IMAGE} from ${BUILD_DIR_HOST} ..."
docker build --platform linux/amd64 -t "${IMAGE}" "${BUILD_DIR_HOST}"
echo "Build complete."

# Stop the container if the job is cancelled or hits its time limit.
cleanup() { docker rm -f "${CONTAINER}" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM

echo "DECIMER API starting on $(hostname) : ${PORT}"
echo "  web page : http://$(hostname):${PORT}/"
echo "  api docs : http://$(hostname):${PORT}/docs"
echo "  tunnel   : ssh -N -L ${PORT}:$(hostname):${PORT} <user>@<cluster-login-host>"

docker run --rm --name "${CONTAINER}" \
  --label user="sandeep" --label description="DECIMER SMILES extraction API" --gpus all \
  -p ${PORT}:8000 \
  -v ${MODEL_VOLUME}:/root/.data \
  -v ${DATA_DIR_HOST}:/data \
  ${IMAGE}
