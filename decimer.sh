#!/bin/bash
#SBATCH --job-name=decimer_api
#SBATCH --output=decimer_api_%j.out
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --time=96:00:00

# DECIMER SMILES API — long-running FastAPI server.
# The container serves until the job's --time runs out or the job is cancelled.
#
# Both models are TensorFlow (DECIMER V2 transformer + Mask R-CNN segmentation).
#
# CPU-ONLY: runs on a CPU node, and the image is built with plain `tensorflow`
# (see Dockerfile). No --partition/--nodelist, so this lands on the cluster
# default partition. Expect page processing to be substantially slower than the
# GPU runs — the timing in the decimer-api log lines is the thing to watch.
#
# To restore GPU: re-add `#SBATCH --partition=pgpu`, `#SBATCH --gpus=1` and a
# GPU --nodelist above, uncomment the DOCKER_GPUS block and the --gpus flag on
# docker run below, and switch the Dockerfile back to tensorflow[and-cuda].
# Without that extra TF falls back to CPU silently even though --gpus succeeds.

set -euo pipefail

IMAGE="decimer-api"
PORT=8000                                    # host port on the compute node
CONTAINER="decimer-api-${SLURM_JOB_ID:-manual}"   # :-manual so it also runs outside sbatch

# NO MODEL VOLUME, deliberately. The ~830 MB of weights live inside the image
# (see the Dockerfile's model section) so the container needs no network at all.
# The old `-v decimer-models:/root/.data` mount is gone: Docker seeds a named
# volume from the image only while the volume is empty, so an existing one would
# quietly shadow the baked-in models with whatever it happened to be holding.
# If a `decimer-models` volume is still on a node, delete it: docker volume rm decimer-models

# Build context: the repo checkout containing Dockerfile, main.py and static/.
BUILD_DIR_HOST="/shared/Slurm-Cluster/sandeep/decimer-api"

# CPU-ONLY FOR NOW — unused while no GPU is requested. Kept for the restore.
#
# Slurm sets CUDA_VISIBLE_DEVICES to the GPUs it allocated (e.g. "0"). Docker
# does not inherit that, so `--gpus all` would grab every GPU on the node and
# trample other jobs. Pass through only what we were given; fall back to "all"
# when run by hand outside sbatch.
# DOCKER_GPUS="all"
# if [[ -n "${CUDA_VISIBLE_DEVICES:-}" ]]; then
#   DOCKER_GPUS="device=${CUDA_VISIBLE_DEVICES}"
# fi

# Mount directories (Host -> Container)
DATA_DIR_HOST="/shared/Slurm-Cluster/sandeep/decimer/data"  # PDFs/images to process
mkdir -p "${DATA_DIR_HOST}"

# --- Build ---------------------------------------------------------------
# Safe to run every job: layers are cached, so a rebuild that only touches
# main.py or static/ takes seconds. The first build pulls ~1.5-2.5 GB
# (TensorFlow is the bulk) plus ~830 MB of model weights, and takes a few minutes.
#
# THE BUILD NEEDS INTERNET; the container does not. If this node cannot reach
# PyPI and zenodo.org, build on a machine that can and ship the finished image:
#   docker save decimer-api | gzip > decimer-api.tar.gz   # on the build machine
#   gunzip -c decimer-api.tar.gz | docker load            # on this node
# then comment out the docker build below.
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
  `# CPU-ONLY FOR NOW — restore with: --gpus "${DOCKER_GPUS}" \ ` \
  -v ${DATA_DIR_HOST}:/data \
  ${IMAGE}
