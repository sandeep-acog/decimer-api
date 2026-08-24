# Data Shape

The two endpoints that produce data (as opposed to `/healthz`/`/readyz`, which are
liveness/readiness checks, and `/jobs`, which just wraps `/predict` for polling):

- `POST /predict` — file in, extracted structures out.
- `POST /properties` — SMILES string in, RDKit-derived properties out.

Both return the same error envelope on failure (see [Errors](#errors) at the bottom).
Field types below use TypeScript-style notation (`string | null`, `T[]`) since the
consuming project is TypeScript.

---

## `POST /predict`

Extracts every chemical structure from a PDF or image and returns their SMILES,
confidence, location, and RDKit-derived properties. Blocks until the whole
document is processed.

### Request

`multipart/form-data`

| Field | Type | Where | Required | Notes |
|---|---|---|---|---|
| `file` | binary | form field | yes | `.pdf`, `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.bmp` |
| `include_tokens` | boolean | query string | no | default `true`. Set `false` to drop the per-token confidence arrays and shrink the response. |

```
POST /predict?include_tokens=true
Content-Type: multipart/form-data; boundary=...

file: <binary>
```

### Response — `200 OK` (or `206`-style "partial" via `status`, still HTTP 200)

```ts
type PredictResponse = {
  status: "ok" | "partial";        // "partial" = some pages/structures failed; the rest is still valid
  document: {
    filename: string | null;
    kind: "pdf" | "image";
    page_count: number;            // pages in the source file
    pages_processed: number;       // pages actually processed (<= page_count if truncated/timed out)
    dpi: number | null;            // rasterization DPI for PDFs; null for images (used at native size)
  };
  structure_count: number;         // total structures found, across all pages
  smiles: string[];                // flat convenience list, in page order (== pages[].structures[].smiles)
  pages: PageResult[];             // only pages actually processed
  errors: PageError[];             // every page/structure error, aggregated here too
  truncated: boolean;              // true if page_count > DECIMER_MAX_PAGES and the tail was skipped
  timed_out: boolean;              // true if the document-wide deadline was hit before finishing
  duration_ms: number;
};

type PageResult = {
  page: number;                    // 1-based
  width: number | null;            // page image width in px; null if the page failed to render
  height: number | null;
  structure_count: number;
  structures: Structure[];
  errors: PageError[];             // errors scoped to this page
  duration_ms: number;
};

type Structure = {
  page: number;                    // repeated here so a flattened list stays traceable
  index: number;                   // position within the page, in detection order
  smiles: string;                  // DECIMER's raw output
  bbox: BoundingBox | null;        // null if the segmenter couldn't supply a location
  confidence: ConfidenceSummary;
  tokens: TokenConfidence[] | null;    // null when include_tokens=false was requested
  properties: MoleculeProperties | null;   // null if RDKit couldn't parse this SMILES
};

type BoundingBox = {
  x1: number;   // left edge, px
  y1: number;   // top edge, px
  x2: number;   // right edge, px
  y2: number;   // bottom edge, px
  // origin is top-left; coordinates are only meaningful against this page's width/height
};

type ConfidenceSummary = {
  geometric_mean: number | null;   // token probabilities averaged in log space (standard sequence score)
  arithmetic_mean: number | null;  // plain average of token probabilities
  min_token: number | null;        // weakest single token -- the one worth gating on
  min_token_index: number | null;  // position of that weakest token
  token_count: number;             // 0 and all fields above null if no confidence was reported
};

type TokenConfidence = {
  token: string;
  confidence: number;              // 0.0-1.0
};

type MoleculeProperties = {
  canonical_smiles: string;        // RDKit canonical form, stereochemistry stripped
  isomeric_smiles: string;         // RDKit canonical form, stereochemistry retained
  inchi: string | null;            // null if RDKit's InChI algorithm can't represent this structure
  inchikey: string | null;         // null whenever inchi is null
  ecfp: {
    radius: number;                // Morgan radius; 2 = standard "ECFP4"
    n_bits: number;                // length of the folded bit vector
    bits: number[];                // sorted indices of set bits (sparse form)
  };
};

type PageError = {
  page: number;                    // 0 for document-level problems
  stage: "render" | "segment" | "predict" | "properties" | "deadline" | "limit";
  message: string;
};
```

### Example

```json
{
  "status": "ok",
  "document": { "filename": "paper.pdf", "kind": "pdf", "page_count": 12, "pages_processed": 12, "dpi": 200 },
  "structure_count": 1,
  "smiles": ["CC1=NC=C(C(=O)O)S1"],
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

---

## `POST /properties`

Recomputes `canonical_smiles` / `isomeric_smiles` / `inchi` / `inchikey` / `ecfp`
for one SMILES string, independent of `/predict`. This is the endpoint to call
when a user edits a SMILES that came back from `/predict`. Stateless, no file
upload, doesn't touch the DECIMER models — always answers immediately, never
`429 busy`.

### Request

`application/json`

```ts
type SmilesRequest = {
  smiles: string;   // e.g. one returned by /predict, possibly user-edited
};
```

```json
{ "smiles": "CC1=NC=C(C(=O)O)S1" }
```

### Response — `200 OK`

```ts
type PropertiesResponse = {
  smiles: string;               // echoes the input as received
  properties: MoleculeProperties;   // same shape as Structure.properties above
};
```

### Example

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

### Failure — `400 invalid_smiles`

If RDKit can't parse the string at all (as opposed to parsing but failing InChI,
which just yields `inchi`/`inchikey`: `null` inside a `200`), this endpoint
returns the shared error envelope below.

---

## Errors

Every non-2xx response from either endpoint, or any other route, uses one shape:

```ts
type ErrorResponse = {
  error: {
    code: string;      // machine-readable, branch on this
    message: string;   // human-readable
  };
};
```

| code | status | applies to |
|---|---|---|
| `unsupported_file_type` | 400 | `/predict` — extension not in the supported list |
| `invalid_document` | 400 | `/predict` — empty upload, or a PDF/image that can't be read |
| `invalid_smiles` | 400 | `/properties` — RDKit can't parse the string |
| `file_too_large` | 413 | `/predict` — over `DECIMER_MAX_UPLOAD_MB` |
| `busy` | 429 | `/predict` — another document holds the inference slot (`Retry-After` header set); never happens on `/properties` |
| `model_unavailable` | 503 | `/predict` — DECIMER models still loading or failed to load; never happens on `/properties`, which doesn't use them |
| `timeout` | 504 | `/predict` — document deadline hit before any work completed |
| `internal_error` | 500 | either — unexpected; traceback is in the container log, not the response |

```json
{ "error": { "code": "invalid_smiles", "message": "could not parse SMILES: 'not a smiles'" } }
```
