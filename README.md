# DECIMER SMILES API

A small FastAPI service that extracts chemical structures from PDFs and images and returns their **SMILES** strings. It wraps two tools from the [DECIMER](https://decimer.ai) project:

- **DECIMER-Segmentation** — finds and crops chemical-structure depictions on a page (Mask R-CNN).
- **DECIMER** — converts each cropped structure image into a SMILES string (EfficientNetV2-M encoder + Transformer decoder).
- **RDKit** — derives canonical/isomeric SMILES, InChI, InChIKey and an ECFP fingerprint from each SMILES.

You send a file, it returns the SMILES for every structure found, plus the RDKit properties derived from each one.

---

## What it does

```
PDF / image  ──▶  rasterize (poppler)  ──▶  segment structures  ──▶  predict SMILES  ──▶  RDKit properties  ──▶  JSON
```

For PDFs, pages are rasterized and processed **strictly one at a time** to keep memory low, so multi-page documents don't exhaust RAM.

**pdf2image** is used to convert PDF pages into images. It renders each page into an image at 200 DPI and passes it to the segmentation model (decimer-segmentation). Each cropped structure is then passed to the SMILES prediction model (decimer).

There are two ways in: a **web page** at `/` for humans, and a **JSON API** for scripts.

---

## Requirements

- **Docker** (this is the only thing you install on your own machine).

Everything else — Python, TensorFlow, poppler, the models — lives inside the container. No local Python setup needed.

---

## Setup

Layout:

```
main.py                FastAPI app, error envelope, startup warmup
app/config.py          every tunable, all environment-overridable
app/uploads.py         validation + streaming to a temp file, size cap
app/rendering.py       PDF page counting and one-page-at-a-time rasterizing
app/recognition.py     the only module that knows about DECIMER's API surface
app/confidence.py      geometric / arithmetic / weakest-token summaries
app/chem.py            the only module that knows about RDKit's API surface
app/pipeline.py        document -> pages -> structures; no HTTP, no threads
app/concurrency.py     the single inference slot every entry point shares
app/deadline.py        document and page budgets, checked between units of work
app/jobs.py            in-memory job queue, used only by the test page
app/errors.py          domain errors, each carrying its HTTP status and code
app/schemas.py         response models; these generate /openapi.json
app/logging_setup.py   logger configuration
app/api.py             routes
static/index.html      test page
```

`app/pipeline.py` is deliberately free of FastAPI and threading assumptions, so it can be
moved into a supervised subprocess later without touching the extraction logic.

### 1. Build the image

```bash
docker build -t decimer-api .
```

First build pulls 1.5~2.5 GB of dependencies (TensorFlow is the bulk) **and downloads ~830 MB of
model weights**, so expect several minutes. Later builds that change only `main.py`, `app/` or
`static/` are fast, because the dependency and model layers are cached.

**The build needs internet. The container does not** — see [Models are baked into the
image](#models-are-baked-into-the-image). If your deployment host can't reach PyPI and Zenodo,
build on a machine that can and ship the image:

```bash
docker save decimer-api | gzip > decimer-api.tar.gz   # on the build machine
gunzip -c decimer-api.tar.gz | docker load            # on the target host
```

### 2. Run the container

```bash
docker run -d -p 8000:8000 --memory=5g decimer-api
```

- `-d` runs it in the background so you get your terminal back.
- `--memory=5g` caps container memory. See [Memory](#memory) below — on macOS this is also bounded by Docker Desktop's VM size.
- **No model volume.** The weights are inside the image. If you have a `decimer-models` volume left over from an older version, delete it (`docker volume rm decimer-models`) — mounting it over `/root/.data` does nothing now, and older docs told you to.

### 3. Wait for it to be ready

```bash
docker ps                 # get the container name
docker logs -f <name>     # watch startup
```

Startup loads ~3 GB of weights from disk in a background thread, which takes roughly 30–60 s.
Nothing is downloaded. Wait for these lines:

```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000
decimer-api  models loaded (bounding boxes: True)
```

The port binds before the models finish, so a 200 from `/healthz` does **not** mean it can work
yet. `GET /readyz` is the one to gate on.

---

## Usage

### Option A — Web page (easiest)

Open **http://localhost:8000/**. Drop a file on the page (or click to choose one). It shows a
progress bar with the current page number, a running structure count, and a rough time
estimate; when it finishes you get the SMILES list with copy-to-clipboard and a JSON download.

The page does **not** hold a connection open while your document is processed — see
[Long-running requests](#long-running-requests) below for why that matters.

### Option B — curl

```bash
curl -X POST -F "file=@yourfile.pdf" http://localhost:8000/predict
```

Run from the folder containing the file, or give a full path. On macOS you can drag a file into the terminal after typing `-F "file=@` to auto-fill the path.

This call **blocks until the whole document is done**, which can be many minutes. Add
`--max-time 3600` to stop curl timing out on you, or use the job API below.

### Option C — Swagger UI

Open **http://localhost:8000/docs**. Expand `POST /predict`, click **Try it out**, choose a file, and **Execute**. Same blocking behavior as curl.

### Response format

```json
{
  "status": "ok",
  "document": {
    "filename": "paper.pdf", "kind": "pdf",
    "page_count": 12, "pages_processed": 12, "dpi": 200
  },
  "structure_count": 2,
  "smiles": ["CC1=NC=C(C(=O)O)S1", "CC(C)(C)OC(=O)NC1=C(C2=C(N=C1)SC(=N2)SC)Cl"],
  "pages": [
    {
      "page": 4,
      "width": 1700,
      "height": 2200,
      "structure_count": 1,
      "duration_ms": 8120,
      "errors": [],
      "structures": [
        {
          "page": 4,
          "index": 0,
          "smiles": "CC1=NC=C(C(=O)O)S1",
          "bbox": { "x1": 412, "y1": 208, "x2": 751, "y2": 389 },
          "confidence": {
            "geometric_mean": 0.947,
            "arithmetic_mean": 0.961,
            "min_token": 0.612,
            "min_token_index": 7,
            "token_count": 18
          },
          "tokens": [{ "token": "C", "confidence": 0.998 }],
          "properties": {
            "canonical_smiles": "CC1=NC=C(C(=O)O)S1",
            "isomeric_smiles": "CC1=NC=C(C(=O)O)S1",
            "inchi": "InChI=1S/C6H7NO2S/c1-4-5(6(8)9)3-10-2-7-4/h2-3H,1H3,(H,8,9)",
            "inchikey": "MFRCZYUUKMFJQP-UHFFFAOYSA-N",
            "ecfp": { "radius": 2, "n_bits": 2048, "bits": [33, 80, 294, 807] }
          }
        }
      ]
    }
  ],
  "errors": [],
  "truncated": false,
  "timed_out": false,
  "duration_ms": 94210
}
```

Top level:

- `status` — `ok` when nothing went wrong, `partial` when `errors` is non-empty. A `partial`
  response still contains every structure that *was* read; it is not a failure.
- `structure_count` / `smiles` — totals across the document, in page order. `smiles` is the
  flat convenience list; `pages` is the authoritative, page-attributed version.
- `document.dpi` — the resolution PDF pages were rasterized at, and therefore the scale `bbox`
  coordinates are in. `null` for image uploads, which are used at their native size.
- `pages` — only pages that were actually processed. Each carries its own `errors`,
  `duration_ms`, and `width`/`height` in pixels (the frame `bbox` refers to; `null` if the page
  could not be rendered).
- `errors` — every page error aggregated, so a caller can check one field. Each entry is
  `{page, stage, message}` with `stage` one of `render`, `segment`, `predict`, `properties`,
  `deadline`, `limit`. `page` is `0` for document-level problems.
- `truncated` — the document was longer than `DECIMER_MAX_PAGES` and the tail was skipped.
- `timed_out` — the document budget ran out; processing stopped early and kept what it had.

Per structure:

- `page` is repeated inside each structure so a flattened list stays traceable.
- `bbox` is where the structure sits on the page, in that page's pixels, origin at the **top-left**
  with x running right and y running down. Enough to draw a highlight over a re-rendered page or
  point a reviewer at the right molecule. It is `null` — never absent — when the segmenter could
  not supply a location, so you only branch on one thing. Boxes come from the *expanded* masks, so
  they sit slightly outside the drawing rather than clipping it. If every structure in a document
  has `bbox: null`, the deployed segmentation package predates `return_bboxes`; the container logs
  `models loaded (bounding boxes: False)` at startup in that case.
- `confidence` summarizes the per-token probabilities three ways. **`geometric_mean`** is the
  principled sequence score — token probabilities averaged in log space, so long SMILES don't
  underflow the way a raw product would. **`arithmetic_mean`** is the plain average.
  **`min_token`** is the weakest link, and it is usually the one worth gating on: a single
  uncertain ring junction or stereo bond can invalidate the whole string while the average
  still looks healthy.
- `tokens` is the full token-by-token breakdown. Pass `?include_tokens=false` to drop it when
  you only need the summaries — on a structure-dense document it is most of the payload.
- `properties` is what RDKit derives from `smiles`: `canonical_smiles` (stereochemistry
  stripped), `isomeric_smiles` (stereochemistry retained), `inchi`, `inchikey`, and `ecfp`
  (`{radius, n_bits, bits}` — `bits` is the sorted list of set positions in the folded Morgan
  fingerprint, radius 2 / "ECFP4" by default). `inchi` and `inchikey` are `null` together on the
  rare structure InChI's algorithm can't represent (e.g. some organometallics); `properties`
  itself is `null` only if RDKit couldn't parse DECIMER's own SMILES output at all, which is
  recorded as a `properties`-stage error on that page. See [Editing a SMILES](#editing-a-smiles)
  to recompute this for a corrected string.

### Editing a SMILES

`POST /properties` takes a bare SMILES string and returns the same `properties` block described
above, independently of `/predict`. Use it when a caller lets a user edit a SMILES returned
earlier and needs canonical/isomeric SMILES, InChI, InChIKey and ECFP recomputed for the
corrected string.

```bash
curl -X POST -H "Content-Type: application/json" \
     -d '{"smiles": "CC1=NC=C(C(=O)O)S1"}' \
     http://localhost:8000/properties
```

```json
{
  "smiles": "CC1=NC=C(C(=O)O)S1",
  "properties": {
    "canonical_smiles": "CC1=NC=C(C(=O)O)S1",
    "isomeric_smiles": "CC1=NC=C(C(=O)O)S1",
    "inchi": "InChI=1S/C6H7NO2S/c1-4-5(6(8)9)3-10-2-7-4/h2-3H,1H3,(H,8,9)",
    "inchikey": "MFRCZYUUKMFJQP-UHFFFAOYSA-N",
    "ecfp": { "radius": 2, "n_bits": 2048, "bits": [33, 80, 294, 807] }
  }
}
```

An unparseable string returns `400 invalid_smiles` through the same error envelope as every
other endpoint. This route never touches the DECIMER models or the single inference slot, so
it always answers immediately and is never rejected as `busy`.

### Error format

Every non-2xx response uses one envelope:

```json
{ "error": { "code": "unsupported_file_type", "message": "unsupported file type '.docx'; ..." } }
```

| code | status | meaning |
|---|---|---|
| `unsupported_file_type` | 400 | extension not in the supported list |
| `invalid_document` | 400 | empty upload, or a PDF/image poppler or PIL can't read |
| `invalid_smiles` | 400 | `POST /properties` got a string RDKit can't parse |
| `file_too_large` | 413 | over `DECIMER_MAX_UPLOAD_MB` |
| `busy` | 429 | another document holds the inference slot; `Retry-After` is set |
| `job_not_found` | 404 | job expired or the server restarted |
| `model_unavailable` | 503 | models still loading, or the load failed |
| `timeout` | 504 | deadline hit before any work completed |
| `internal_error` | 500 | unexpected; the traceback is in the container log, not the response |

Retry `busy`, `model_unavailable` and `internal_error`. Do not retry the 400s — the same file
will fail the same way.

### Health

- `GET /healthz` — liveness. 200 as soon as the process is up; says nothing about the models.
- `GET /readyz` — readiness. 503 until the models finish loading, then
  `{"status": "ready", "busy": false}`. Gate your queue on this after a deploy.

### Configuration

All environment variables, with defaults:

| Variable | Default | Purpose |
|---|---|---|
| `DECIMER_DPI` | `200` | PDF rasterization resolution |
| `DECIMER_MAX_UPLOAD_MB` | `100` | rejected with 413 above this |
| `DECIMER_MAX_PAGES` | `200` | longer documents are truncated, not rejected |
| `DECIMER_MAX_STRUCTURES_PER_PAGE` | `50` | guards against a page that segments into noise |
| `DECIMER_DOCUMENT_TIMEOUT_S` | `1800` | whole-document budget |
| `DECIMER_PAGE_TIMEOUT_S` | `300` | per-page budget, never outlives the document budget |
| `DECIMER_SYNC_QUEUE_WAIT_S` | `0` | how long `/predict` waits for the slot before 429 |
| `DECIMER_INCLUDE_TOKENS` | `true` | default for `include_tokens` |
| `DECIMER_ECFP_RADIUS` | `2` | Morgan fingerprint radius (2 = "ECFP4") |
| `DECIMER_ECFP_NBITS` | `2048` | folded fingerprint length `ecfp.bits` indexes into |
| `DECIMER_JOB_TTL_S` | `3600` | test-page job retention |
| `DECIMER_MAX_JOBS` | `200` | test-page job cap |
| `PYSTOW_HOME` | `/opt/models` | where the baked model weights live; set by the Dockerfile. Changing it at runtime points the service at an empty directory and startup fails with `model_unavailable`. |

---

## Consuming this from another service

**Use `POST /predict`.** It is the integration contract; the job API exists for the test page.

The reason is that `/predict` keeps this service **stateless**. Nothing is retained between
requests, so a container restart can never strand work that your queue believes is still
running, and scaling out is just more replicas behind a round-robin. If you drive it from a
queue you already have — BullMQ, Celery, whatever — that queue owns retries, backoff and
concurrency, and you avoid the classic failure of running two queues with two different ideas
of what "in flight" means.

Concretely, from a BullMQ worker:

- **Worker `concurrency: 1` per replica.** The service enforces this anyway with a single
  inference slot and will answer `429` if you exceed it, but matching it client-side means you
  never waste an upload.
- **A long `await` is fine.** BullMQ renews the job lock on a timer, and `await fetch(...)`
  doesn't block the event loop, so a twenty-minute request stays healthy. Raise `lockDuration`
  for headroom; don't do synchronous CPU work in the same handler.
- **Set an explicit client timeout longer than `DECIMER_DOCUMENT_TIMEOUT_S`**, so the server's
  own deadline fires first. A JSON error you can branch on beats a dropped socket that tells
  you nothing.
- **Go direct, container to container.** Long-request fragility is mostly a story about
  proxies with 60-second idle defaults; if there's nothing in the middle, there's nothing to
  time you out. If a proxy is unavoidable, raise its read timeout or switch that hop to the
  job API.
- **Branch on `status`, not just HTTP 200.** A `partial` response means some pages failed and
  the rest succeeded — usually worth storing plus flagging, not retrying.

Two approaches worth explicitly *not* taking:

- **A container per file.** Starting a container per document reloads ~3 GB of weights every
  time — 30–60s of pure startup before the first page is touched, and it throws away the
  build-time model bake-in that exists precisely to avoid cold starts. Fine for a one-off
  offline batch; wrong for a queue.
- **A Python worker consuming the BullMQ queue directly.** It couples this service to Redis
  and to BullMQ's internal job format across two languages, and Redis still isn't where large
  PDFs go — so you need shared storage anyway and the queue solves nothing that HTTP didn't.
  It also costs you the ability to reproduce a failure with `curl`.

---

## Long-running requests

A single file takes anywhere from a few seconds to well over ten minutes, depending on page
count. Holding an HTTP connection open that long is fragile: the browser will usually wait,
but almost nothing between it and the server will. Typical idle timeouts:

| Layer | Default |
|---|---|
| gunicorn worker | 30 s |
| nginx `proxy_read_timeout` | 60 s |
| AWS ALB / GCP load balancer | 60 s |
| Cloudflare (free/pro) | 100 s, not raisable |
| Browsers | ~300 s idle |

Every one of those timers measures *idle* time, and `POST /predict` sends nothing until it
has finished — so a long document is minutes of dead air.

Running the container directly (`-p 8000:8000`, no proxy) avoids all of this, which is why
`/predict` is still the recommended contract for service-to-service calls — see
[Consuming this from another service](#consuming-this-from-another-service).

When a proxy is unavoidable, the **job API** never holds a connection open:

```
POST /jobs            -> 202 {"id": "a1b2c3", "status": "queued", "queued_behind": 0}
GET  /jobs/a1b2c3     -> {"status": "running", "page": 3, "total": 40, "count": 5}
GET  /jobs/a1b2c3     -> {"status": "done", "result": { ...the /predict response... }}
```

Each request returns in milliseconds, so no timeout anywhere can fire. Use it from scripts too:

```bash
ID=$(curl -s -X POST -F "file=@yourfile.pdf" http://localhost:8000/jobs | jq -r .id)
while :; do
  R=$(curl -s http://localhost:8000/jobs/$ID)
  S=$(echo "$R" | jq -r .status)
  [ "$S" = done ] || [ "$S" = error ] && { echo "$R" | jq .result; break; }
  echo "$R" | jq -r '"page \(.page)/\(.total // "?")"'
  sleep 2
done
```

Job fields: `status` (`queued` / `running` / `done` / `error`), `page` and `total` for
progress, `count` for structures found so far, `result` holding the full `/predict` payload
once done, and `error` / `error_code` when something went wrong.

**Jobs are held in memory.** They're lost on container restart and kept for **one hour**
after finishing (`DECIMER_JOB_TTL_S`), capped at 200 (`DECIMER_MAX_JOBS`). Download anything
you need to keep. This is exactly why the job API is not the integration contract: on a
restart, your queue would still believe work is in flight that no longer exists. If you do
need jobs to survive restarts, swap the `_jobs` dict in `app/jobs.py` for SQLite — the API
shape doesn't have to change.

### One document at a time

Every entry point shares a single inference slot (`app/concurrency.py`), so one document is in
the models at a time no matter how the work arrived. This is deliberate: the models are ~3 GB
resident and each in-flight page adds hundreds of MB, so concurrent documents would thrash
swap and make everything slower (see [Memory](#memory)).

The two entry points differ in what they do when the slot is taken. `POST /predict` fails fast
with `429` and a `Retry-After` header, so a queue consumer can back off rather than pile up.
The job worker waits its turn instead, and the UI reports how many documents are ahead of
yours.

---

## Supported file formats

| Type | Extensions | Notes |
|------|-----------|-------|
| PDF | `.pdf` | Multi-page supported; processed page by page. |
| Images | `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.bmp` | One image = one page. |

Any other extension is rejected with a `400` error.

**Best input:** clean, machine-drawn (printed/published) structures. DECIMER's default model is trained on published depictions, so crisp images with clear bonds and atom labels work best. Hand-drawn sketches are a separate, weaker case here.

---

## Models are baked into the image

All three weight files live inside the image. A running container makes **no outbound network
requests at all**, which matters on hosts where internet access needs an approved exception: a
blocked download does not fail quickly, it hangs on a dead socket until TCP gives up.

| File | Size |
|---|---|
| DECIMER V2 (printed structures) | 285 MB |
| DECIMER hand-drawn model | 285 MB |
| `mask_rcnn_molecule.h5` (segmentation) | 260 MB |

The hand-drawn model is downloaded and loaded into memory even though this service never uses it —
`DECIMER/decimer.py` loads both at import, and there is no flag to skip one. It is part of why the
process sits near 3 GB.

**The two libraries get their weights onto disk differently, and the Dockerfile has to know both.**

DECIMER (`predict_SMILES`) downloads its two SavedModels at *import* time via
[pystow](https://github.com/cthoyt/pystow): `DECIMER/decimer.py` runs
`tokenizer, DECIMER_V2, DECIMER_Hand_drawn = get_models(model_urls)` at module level, so simply
`import`ing it during the build is enough to put the files on disk. `ENV PYSTOW_HOME=/opt/models`
pins where pystow puts them; without it, it falls back to `$HOME/.data`, which would move if the
container ever ran as a non-root user.

`decimer-segmentation` does **not** work the same way, despite once having been assumed to here —
that mismatch was the cause of containers that built and started fine but still tried to reach
`zenodo.org` on the first real page. As of at least version 1.3.0 through the current 1.5.0, it has
never used pystow at all: `mask_rcnn_molecule.h5` is downloaded into a file sitting next to the
library's own module inside `site-packages` (`decimer_segmentation/mask_rcnn_molecule.h5`), and only
on the first real call to `segment_chemical_structures()` — `import decimer_segmentation` alone
downloads nothing. The Dockerfile now forces this by calling `get_model()` directly during the
build:

```dockerfile
RUN python -c "\
from decimer_segmentation.decimer_segmentation import get_model; \
get_model(); \
print('segmentation model loaded OK')"
```

A verification step then fails the build if any of the three files is missing — the two DECIMER
SavedModels under `PYSTOW_HOME`, and the segmentation weights resolved from
`decimer_segmentation`'s own module location via `inspect.getfile()` rather than a hardcoded path,
so a future repackaging of that library breaks the build loudly instead of silently shipping an
image that downloads at runtime.

**Startup checks before it loads.** `app/recognition.py` mirrors this same split. It verifies
DECIMER's two files exist *before* importing it (that import is what would otherwise reach for the
network), then imports both libraries, then verifies the segmentation weight file at its
dynamically-resolved `site-packages` path *after* importing `decimer_segmentation` (safe, since
that import alone never touches the network). Either check failing raises `model_unavailable` at
startup, naming the missing path, rather than leaving it to surface as a network timeout deep
inside a page's segmentation step.

**Don't mount a model volume.** Docker seeds a named volume from the image only while the volume is
empty, so a pre-existing one silently shadows the baked-in weights — this still applies to
`PYSTOW_HOME`, where DECIMER's own two files live. It does not apply to the segmentation weights,
since they live inside `site-packages` rather than under `PYSTOW_HOME` and nothing here documents
mounting a volume over the Python installation. If you upgrade the `decimer-segmentation` package,
rebuild the image either way — do not try to refresh weights in place, since the segmentation
loader only checks whether the file exists, never whether it's current.

---

## Nuances and known issues

### Recognition is good, not perfect
DECIMER is strong but can misread a bond, ring closure, or atom label — especially on low-resolution images or unusual depiction styles. **Always spot-check** important SMILES by pasting them into a viewer (e.g. the PubChem sketcher) and comparing against the original drawing. Stereochemistry (the `@`/`@@` markers) is the most error-prone part.

### Duplicate structures
If the same molecule is drawn more than once in a document (e.g. in a scheme and again in a table), it appears more than once in `smiles`. Deduplicate downstream if needed.

### Non-chemistry documents return `structure_count: 0`
This is correct behavior, not a failure. A document with no chemical structures (a plain report, an invoice) yields `structure_count: 0`, `status: "ok"` and a `pages` entry per page with no structures in it.

### Startup is slow, but nothing is downloaded
Every run loads ~3 GB of weights from disk into memory, which takes roughly 30–60 s. The port binds
first, so gate on `/readyz` rather than assuming a reachable port means a working service.

### Zenodo timeouts affect the build, not the container
The weights are hosted on Zenodo, which occasionally returns `504 Gateway Time-out` when busy. That
can now only fail a `docker build` — retry it. A running container never contacts Zenodo.

### GPU warnings in the logs are harmless
Lines like `Could not find cuda drivers`, `Unable to register cuDNN/cuFFT/cuBLAS factory`, and `Could not find TensorRT` are just TensorFlow noticing there's no GPU and running on CPU. They are informational, not errors.

### Memory
The models sit at roughly **3 GB** resident once loaded; a request adds several hundred MB on top. Give the container **at least 5–6 GB**.

- **macOS:** `--memory` cannot exceed Docker Desktop's VM allocation (**Settings → Resources → Memory**). If you set `--memory=6g` but the VM is capped at 4 GB, the container is silently limited to ~4 GB and can be killed mid-request. Raise the VM memory to match.
- **Symptom of running out:** memory pegged near 100% with CPU near 0% and heavy disk I/O — that's swap thrashing, not progress. The page-by-page loop in `app/pipeline.py` is what prevents this on multi-page PDFs; do not revert to processing whole documents at once. In particular, `render_page()` in `app/rendering.py` calls `convert_from_path(..., first_page=i, last_page=i)` on purpose — the bare `convert_from_path(path)` form renders **every page into RAM at once** before the loop even starts, which is what OOMs long PDFs.
- Running multiple server workers multiplies the model memory per worker. One worker is the safe default.

### `def` vs `async def`
The handlers are plain `def` on purpose. FastAPI runs them in a threadpool, so the blocking TensorFlow call doesn't freeze the server. Changing them to `async def` would run them on the event loop and freeze every other request — including the `GET /jobs/{id}` polls the web page depends on. Leave them as `def`.

### Web page not loading
`GET /` returns a 404 with `static/index.html is missing` if the file isn't sitting next to `main.py`. Check that the `Dockerfile` still has `COPY static ./static` and `COPY app ./app`, and that you rebuilt the image after adding it.

---

## Architecture / deployment notes

- Pinned to **TensorFlow 2.15.0.post1** via `constraints.txt`, installed on its own line before anything else. This is load-bearing: `decimer-segmentation` declares `tensorflow<=2.15.1`, and letting the resolver see that cap in the same command as the TensorFlow install lets it place a second TF over the first, leaving compiled extensions and Python sources from two versions mixed in `site-packages`. The symptom is rotating `AttributeError`s out of `tf.saved_model.load` — same Dockerfile, different failure each rebuild. TF 2.15 also isn't built against the numpy 2 ABI, hence `numpy<2`. **Adding a package to that install line re-resolves everything on it**; add new dependencies on a separate `uv pip install` line.
- Build for the architecture you deploy to. If your server is x86_64 Linux, build with `--platform linux/amd64`. Don't build an ARM image locally and ship it to an x86 host.
- The image is large, because the weights are inside it rather than in a volume. That is a deliberate trade: a bigger artefact to move once, in exchange for a container that starts with no network dependency and no cold-start download.
- On a normal Linux server (8–16 GB RAM, no Docker Desktop VM overhead), the memory constraints above are far less tight than on a laptop.

---

## Quick reference

```bash
# build
docker build -t decimer-api .

# run (no model volume — the weights are inside the image)
docker run -d -p 8000:8000 --memory=5g decimer-api

# logs
docker logs -f <name>

# is it up / are the models loaded
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz

# web page
open http://localhost:8000/

# test (blocks until done)
curl -X POST -F "file=@yourfile.pdf" http://localhost:8000/predict

# same, without the per-token breakdown
curl -X POST -F "file=@yourfile.pdf" "http://localhost:8000/predict?include_tokens=false"

# structures grouped by page, with location and weakest token
curl -s -X POST -F "file=@yourfile.pdf" http://localhost:8000/predict \
  | jq '.pages[] | select(.structure_count > 0)
        | {page, size: "\(.width)x\(.height)",
           smiles: [.structures[]
                    | {smiles, bbox, weakest: .confidence.min_token}]}'

# test (returns immediately, then poll)
curl -X POST -F "file=@yourfile.pdf" http://localhost:8000/jobs
curl http://localhost:8000/jobs/<id>

# recompute properties for an edited SMILES
curl -X POST -H "Content-Type: application/json" \
     -d '{"smiles": "CCO"}' http://localhost:8000/properties

# stop / remove
docker stop <name> && docker rm <name>
```