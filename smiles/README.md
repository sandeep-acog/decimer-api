# smiles

A test harness for the DECIMER service. Drop PDFs or images in `input/`, they go through a
BullMQ queue to `POST /predict`, and the full response for each lands in `output/`.

This exists to shake out the integration before it goes into the real TypeScript project, so
it deliberately mirrors the patterns that matter there: concurrency 1, retry only what's
retryable, and branch on `status` rather than just HTTP 200.

## Running it

```bash
bun install
bun run redis           # docker compose up -d
bun start               # process everything in input/, then exit
```

The DECIMER container needs to be up first. `bun start` blocks on `GET /readyz` until the
models finish loading, so starting both at once is fine.

| Command | What it does |
|---|---|
| `bun start` | enqueue everything in `input/`, process it, exit when drained |
| `bun run watch` | same, but keeps polling `input/` for new files |
| `bun run enqueue` | only fill the queue (no worker) |
| `bun run worker` | only consume (no producer) — run in a second terminal |
| `bun run typecheck` | `tsc --noEmit` |
| `bun run redis:stop` | tear Redis down |

Split `enqueue` and `worker` across two terminals to watch queueing and processing
independently — that's the shape the real project will have.

## Where files go

```
input/      drop files here
processed/  moved here once the response has been written
output/     <name>.smiles.json and <name>.structures.txt per file, plus summary.jsonl
```

A file leaves `input/` only after its result is safely on disk, so an interrupted run never
loses work — anything still sitting in `input/` has not been fully processed.

**Failures stay in `input/`.** They're deliberately left where you can see them. They won't be
retried in a loop: the job id is `name:size:mtime` and failed jobs are kept in the queue
history, so the producer skips them. Fix the file (or the cause) and re-drop it, which changes
the mtime and makes it a new job.

If a file of the same name is already in `processed/`, the incoming one gets a timestamp
suffix rather than overwriting it.

## Output

`output/<name>.smiles.json` holds the complete response, page-attributed, with per-token
confidences and a bounding box per structure.

`output/<name>.structures.txt` is the same thing made readable — one line per structure, for
checking a document by eye without scrolling the JSON:

```
paper.pdf — 3 structures across 12/12 pages
bbox coordinates are 200 DPI page pixels, origin top-left

page 4 (1700×2200px)
  #0   [412,208 339×181]        gm=0.981 min=0.842      CC(=O)Oc1ccccc1C(=O)O
  #1   [980,214 302×176]        gm=0.774 min=0.310      CN1C=NC2=C1C(=O)N(C)C(=O)N2C
```

`[x,y w×h]` is the top-left corner and the size, in the page pixels given on the `page` line
above it. `[no bbox]` means the service could not supply a location — if every structure shows
that, the deployed segmenter is too old for `return_bboxes` and the worker logs a warning.

`output/summary.jsonl` gets one line per file for quick scanning:

```json
{"file":"paper.pdf","status":"ok","structure_count":7,"pages_with_structures":[4,9,12],
 "weakest_confidence":0.612,"truncated":false,"timed_out":false,"error_count":0,
 "duration_ms":94210,"finished_at":"2026-08-03T10:22:41.008Z"}
```

`weakest_confidence` is the lowest `min_token` across the document — the single number worth
eyeballing first, since one uncertain token can invalidate an otherwise clean SMILES.

## Configuration

Bun loads `.env` automatically. All optional:

| Variable | Default | Notes |
|---|---|---|
| `DECIMER_API_URL` | `http://localhost:8000` | origin only, no path |
| `DECIMER_AUTH_COOKIE` | empty | session cookie when behind the proxy |
| `DECIMER_AUTH_COOKIE_NAME` | `rp_auth` | |
| `REDIS_URL` | `redis://localhost:6379` | |
| `INPUT_DIR` / `OUTPUT_DIR` | `./input` / `./output` | |
| `PROCESSED_DIR` | `./processed` | where files go once they succeed |
| `CONCURRENCY` | `1` | see below |
| `ATTEMPTS` | `3` | retries for retryable failures only |
| `REQUEST_TIMEOUT_MS` | `2400000` | 40 min, deliberately longer than the server's deadline |
| `LOCK_DURATION_MS` | `300000` | BullMQ job lock headroom |
| `INCLUDE_TOKENS` | `true` | `false` drops per-token confidence from the response |
| `FORCE` | unset | `FORCE=1` reprocesses files that already have output |

## Talking to the deployed service

The company deployment sits behind a reverse proxy that checks an `rp_auth` session cookie.
Put the origin and the cookie in `.env` (gitignored — start from `.env.example`):

```
DECIMER_API_URL=https://decimer-api-57184.own7.aganitha.ai:8743
DECIMER_AUTH_COOKIE=<the rp_auth value>
```

`DECIMER_API_URL` is the **origin only**, no `/predict` — the client appends the path.

The token is short-lived (72 hours). When it lapses the proxy either redirects to its login
page or returns the page directly, so `src/client.ts` sets `redirect: "manual"` and checks the
response content type. Without that, a `200` full of login HTML would surface as a JSON parse
error somewhere deep in the worker. Instead you get:

```
paper.pdf: gave up — auth_failed: authentication rejected — check DECIMER_AUTH_COOKIE, it may have expired
```

Auth failures are classified non-retryable, so BullMQ fails the job immediately rather than
spending three attempts and two backoffs on a credential that cannot come back.

Quick check that the endpoint and cookie are both good:

```bash
curl -s --cookie "rp_auth=$DECIMER_AUTH_COOKIE" \
  https://decimer-api-57184.own7.aganitha.ai:8743/readyz
# {"status":"ready","busy":false}
```

## Why it's built this way

**Concurrency 1.** The service holds a single inference slot — the models are ~3 GB resident
and concurrent documents buy swap thrashing, not throughput. Exceeding it just earns a `429`,
so matching it client-side avoids wasting an upload. Scale by adding service replicas and
raising this to match, not by raising it alone.

**A long `await` is fine.** BullMQ renews the job lock on a timer and `await fetch(...)`
doesn't block the event loop, so a twenty-minute request stays healthy. `LOCK_DURATION_MS`
is headroom, not a timeout.

**The client timeout is longer than the server's deadline.** The service caps itself at
`DECIMER_DOCUMENT_TIMEOUT_S` (1800s default) and returns partial results rather than hanging.
Setting our timeout above that means its deadline fires first and we get a JSON error we can
branch on, instead of a dropped socket that tells us nothing.

**Only retryable errors are retried.** `src/client.ts` marks `busy`, `model_unavailable`,
`internal_error`, `timeout` and network failures as retryable; everything else (`400`, `413`)
throws `UnrecoverableError` so BullMQ stops immediately. A malformed PDF will fail identically
on all three attempts — there's no point spending them.

**`partial` is a success.** It means some pages failed and the rest succeeded. The worker logs
the page errors and writes the result; it does not retry, because retrying re-runs the pages
that already worked.

**Idempotency.** The job id is `name:size:mtime`, so re-running skips unchanged files but picks
up a replaced one. An existing output file is also treated as "already done" — that marker
survives a flushed Redis, which the job history doesn't.

## Layout

```
index.ts          entry point and mode switch
src/config.ts     env-driven settings
src/types.ts      mirrors the Python response schema (app/schemas.py)
src/client.ts     HTTP client, error classification, readiness wait
src/queue.ts      BullMQ queue and connection
src/producer.ts   scans input/, enqueues
src/worker.ts     consumes, calls the API, writes results
src/results.ts    output file layout, and the move into processed/
```

`src/types.ts` is hand-mirrored from the service's Pydantic models. If the response shape
changes, the service publishes an OpenAPI schema at `/openapi.json` that can generate these
instead.
