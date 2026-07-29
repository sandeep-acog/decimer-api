# DECIMER SMILES API

A small FastAPI service that extracts chemical structures from PDFs and images and returns their **SMILES** strings. It wraps two tools from the [DECIMER](https://decimer.ai) project:

- **DECIMER-Segmentation** — finds and crops chemical-structure depictions on a page (Mask R-CNN).
- **DECIMER** — converts each cropped structure image into a SMILES string (EfficientNet-V2 + Transformer).

You send a file, it returns the SMILES for every structure found.

---

## What it does

```
PDF / image  ──▶  rasterize (poppler)  ──▶  segment structures  ──▶  predict SMILES  ──▶  JSON
```

For PDFs, pages are processed **one at a time** to keep memory low, so multi-page documents don't exhaust RAM.

**pdf2image** is used to convert PDF pages into images. It convert each page into a high-resolution image (300 DPI) and passes it to the segmentation model(decimer-segmentation). Each cropped structure is then passed to the SMILES prediction model(decimer).

---

## Requirements

- **Docker** (this is the only thing you install on your own machine).

Everything else — Python, TensorFlow, poppler, the models — lives inside the container. No local Python setup needed.

---

## Setup

The project is two files: `Dockerfile` and `main.py`. Put them in a folder together.

### 1. Build the image

```bash
docker build -t decimer-api .
```

First build pulls 1.5~2.5 GB of dependencies (TensorFlow is the bulk) and takes a few minutes. Later builds that change only `main.py` are fast, because the dependency layer is cached.

### 2. Run the container

```bash
docker run -d -p 8000:8000 -v decimer-models:/root/.data --memory=5g decimer-api
```

- `-d` runs it in the background so you get your terminal back.
- `-v decimer-models:/root/.data` is a named volume that caches the model weights (~1 GB). This means the models download **once** and survive restarts.
- `--memory=5g` caps container memory. See [Memory](#memory) below — on macOS this is also bounded by Docker Desktop's VM size.

### 3. Wait for it to be ready

```bash
docker ps                 # get the container name
docker logs -f <name>     # watch startup
```

**On the very first run**, the logs will show the models downloading:

```
Downloading trained model to /root/.data/DECIMER-V2
... done downloading trained model!
```

Wait for these two lines, which mean it's ready:

```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000
```

On later runs the download is skipped (weights are cached in the volume).

---

## Usage

### Option A — Browser (easiest)

Open **http://localhost:8000/docs** — an interactive Swagger UI. Expand `POST /predict`, click **Try it out**, choose a file, and **Execute**. The JSON response appears below.

### Option B — curl

```bash
curl -X POST -F "file=@yourfile.pdf" http://localhost:8000/predict
```

Run from the folder containing the file, or give a full path. On macOS you can drag a file into the terminal after typing `-F "file=@` to auto-fill the path.

### Response format

```json
{
  "count": 2,
  "smiles": [
    "CC1=NC=C(C(=O)O)S1",
    "CC(C)(C)OC(=O)NC1=C(C2=C(N=C1)SC(=N2)SC)Cl"
  ],
  "pages_with_errors": []
}
```

- `count` — number of structures recognized across the whole document.
- `smiles` — the SMILES strings, in page order.
- `pages_with_errors` — any pages that failed individually (empty when everything worked). One bad page does **not** discard the rest of the document.

---

## Supported file formats

| Type | Extensions | Notes |
|------|-----------|-------|
| PDF | `.pdf` | Multi-page supported; processed page by page. |
| Images | `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.bmp` | One image = one page. |

Any other extension is rejected with a `400` error.

**Best input:** clean, machine-drawn (printed/published) structures. DECIMER's default model is trained on published depictions, so crisp images with clear bonds and atom labels work best. Hand-drawn sketches are a separate, weaker case here.

---

## Nuances and known issues

### Recognition is good, not perfect
DECIMER is strong but can misread a bond, ring closure, or atom label — especially on low-resolution images or unusual depiction styles. **Always spot-check** important SMILES by pasting them into a viewer (e.g. the PubChem sketcher) and comparing against the original drawing. Stereochemistry (the `@`/`@@` markers) is the most error-prone part.

### Duplicate structures
If the same molecule is drawn more than once in a document (e.g. in a scheme and again in a table), it appears more than once in `smiles`. Deduplicate downstream if needed.

### Non-chemistry documents return `count: 0`
This is correct behavior, not a failure. A document with no chemical structures (a plain report, an invoice) yields `{"count": 0, "smiles": []}`.

### First request / first run is slow
The first container run downloads ~1 GB of model weights. As long as you keep the `decimer-models` volume, you pay this only once. Deleting the volume forces a re-download.

### Zenodo / model-download timeouts
The weights are hosted on Zenodo and Google Cloud Storage. Zenodo occasionally returns `504 Gateway Time-out` when busy. If a request fails with a download error, **retry** — it's usually transient. For a deployment that must never depend on Zenodo at runtime, bake the weights into the image instead of downloading them lazily.

### GPU warnings in the logs are harmless
Lines like `Could not find cuda drivers`, `Unable to register cuDNN/cuFFT/cuBLAS factory`, and `Could not find TensorRT` are just TensorFlow noticing there's no GPU and running on CPU. They are informational, not errors.

### Memory
The models sit at roughly **3 GB** resident once loaded; a request adds several hundred MB on top. Give the container **at least 5–6 GB**.

- **macOS:** `--memory` cannot exceed Docker Desktop's VM allocation (**Settings → Resources → Memory**). If you set `--memory=6g` but the VM is capped at 4 GB, the container is silently limited to ~4 GB and can be killed mid-request. Raise the VM memory to match.
- **Symptom of running out:** memory pegged near 100% with CPU near 0% and heavy disk I/O — that's swap thrashing, not progress. The page-by-page processing in `main.py` is what prevents this on multi-page PDFs; do not revert to processing whole documents at once.
- Running multiple server workers multiplies the model memory per worker. One worker is the safe default.

### `def` vs `async def`
The `/predict` handler is a plain `def` on purpose. FastAPI runs it in a threadpool, so the blocking TensorFlow call doesn't freeze the server. Changing it to `async def` would serialize all requests. Leave it as `def`.

---

## Architecture / deployment notes

- Pinned to **TensorFlow 2.14.0** (what the DECIMER stack resolves to). This requires **numpy < 2** — numpy 2.x causes an ABI crash on import. The `Dockerfile` pins this explicitly.
- Build for the architecture you deploy to. If your server is x86_64 Linux, build with `--platform linux/amd64`. Don't build an ARM image locally and ship it to an x86 host.
- On a normal Linux server (8–16 GB RAM, no Docker Desktop VM overhead), the memory constraints above are far less tight than on a laptop.

---

## Quick reference

```bash
# build
docker build -t decimer-api .

# run
docker run -d -p 8000:8000 -v decimer-models:/root/.data --memory=5g decimer-api

# logs
docker logs -f <name>

# test
curl -X POST -F "file=@yourfile.pdf" http://localhost:8000/predict

# stop / remove
docker stop <name> && docker rm <name>
```