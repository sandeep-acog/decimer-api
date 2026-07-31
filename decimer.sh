#!/bin/bash
#SBATCH --job-name=decimer_api
#SBATCH --output=decimer_api_%j.out
#SBATCH --partition=pgpu
#SBATCH --gpus=1
#SBATCH --nodes=1
#SBATCH --nodelist=own5
#SBATCH --ntasks=1
#SBATCH --time=96:00:00

# DECIMER SMILES API — long-running FastAPI server.
# The container serves until the job's --time runs out or the job is cancelled.
#
# Both models are TensorFlow (DECIMER V2 transformer + Mask R-CNN segmentation),
# so the job takes a GPU. This requires the image to be built with the
# tensorflow[and-cuda] extra — see Dockerfile. Without it TF falls back to CPU
# silently even though --gpus all succeeds.

set -euo pipefail

IMAGE="decimer-api"
PORT=8000                                    # host port on the compute node
MODEL_VOLUME="decimer-models"                # caches the ~1 GB weights between runs
CONTAINER="decimer-api-${SLURM_JOB_ID:-manual}"   # :-manual so it also runs outside sbatch

# Build context: the repo checkout containing Dockerfile, main.py and static/.
BUILD_DIR_HOST="/shared/Slurm-Cluster/sandeep/decimer-api"

# Slurm sets CUDA_VISIBLE_DEVICES to the GPUs it allocated (e.g. "0"). Docker
# does not inherit that, so `--gpus all` would grab every GPU on the node and
# trample other jobs. Pass through only what we were given; fall back to "all"
# when run by hand outside sbatch.
DOCKER_GPUS="all"
if [[ -n "${CUDA_VISIBLE_DEVICES:-}" ]]; then
  DOCKER_GPUS="device=${CUDA_VISIBLE_DEVICES}"
fi

# Mount directories (Host -> Container)
DATA_DIR_HOST="/shared/Slurm-Cluster/sandeep/decimer/data"  # PDFs/images to process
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
  --label user="sandeep" \
  --label description="DECIMER SMILES extraction API" \
  --label port="${PORT}" \
  --gpus "${DOCKER_GPUS}" \
  -v ${MODEL_VOLUME}:/root/.data \
  -v ${DATA_DIR_HOST}:/data \
  ${IMAGE}
