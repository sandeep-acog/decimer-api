# Architecture

How documents flow from our TypeScript project through the Python DECIMER module and back,
and why the pieces are arranged the way they are.

---

## In short , a quick Summary.

Our TypeScript project owns a BullMQ queue. It sends one document at a time to the Python
container over plain HTTP and waits for the answer. The Python container extracts the chemical
structures and returns them, remembering nothing.

The whole design follows from one decision: **there is only one queue, and it is BullMQ.** The
Python side is a pure function — bytes in, JSON out — so a restart can never strand work that
the queue believes is still running.

| Question | Answer |
|---|---|
| Sync or async? | **Synchronous.** The request stays open until the document is done. |
| Why? | It keeps the Python side stateless: no job table, nothing lost on restart, and scaling is just more containers. |
| Concurrent requests? | **One document at a time.** The models need ~3 GB; a second caller is rejected instantly as busy rather than left waiting. |
| A page fails? | The document continues. The failure is recorded against that page and everything else is still returned. |
| Takes too long? | Two deadlines (30 min per document, 5 min per page). On expiry it **returns what it extracted so far**, flagged — it does not discard the work. |
| Can HTTP time out? | Yes, and the timers are ordered so the Python deadline (30 min) always fires before our client timeout (40 min). We get a structured JSON answer, never a dead socket. |
| Does a 20-minute request break BullMQ? | No. The job lock is renewed on its own timer, and waiting on the network does not block it. |
| Something goes wrong? | Errors are split into **retryable** (busy, still loading, network) — retried 3× with backoff — and **permanent** (bad file, too large, auth) — failed immediately, no wasted attempts. |
| What is `partial`? | **A success.** Some pages failed, the rest worked. It is stored, not retried. |
| Are files safe? | A file leaves the input folder only after its result is written. Anything still there has not been fully processed. |

The rest of this document explains why each of these is the right trade, and what happens in
the cases where it is not.

---

## The shape of the system , detailed architecture and why they matter

```
TypeScript project                    Python module (Docker)
------------------                    ----------------------
files arrive
      |
      v
  BullMQ queue  ---- HTTP POST /predict ---->  extract SMILES
  (Redis)       <---- JSON response ---------  (one document at a time)
      |
      v
  results stored
```

Two independent processes, connected by one plain HTTP call. The queue lives entirely on the
TypeScript side. The Python side holds nothing.

**The single most important decision:** there is only **one queue** in this system.

It would have been natural to keep a queue on the Python side too — it already had one for its
browser test page. We deliberately did not use it for integration. Two queues means two retry
policies, two definitions of "in flight", and two things to reconcile after a crash. If the
Python container restarts while it believes ten documents are queued, those documents are gone,
but BullMQ still thinks they are being worked on. Nobody is responsible for noticing.

With one queue, BullMQ is the only thing that tracks work, and the Python module is a pure
function: bytes in, JSON out, nothing remembered.

---

## The Python module

### How it handles a file

A request arrives with a PDF or image attached. The file is streamed to a temporary file on
disk in small chunks rather than read into memory, so a large upload cannot exhaust RAM, and
the size limit is enforced *as the bytes arrive* rather than after they have all landed.

For a PDF, the module first reads only the page count — this does not render anything. It then
walks the document **one page at a time**: render that page to an image, find the chemical
structures on it, read each structure into a SMILES string, discard the page image, move on.

Rendering all pages up front would be simpler and is the obvious way to write it. It is also
what exhausts memory on a long PDF, because every page image exists at once before any work
starts. Page-by-page keeps memory flat regardless of document length.

Single images take the same path, treated as a one-page document.

When the last page is done, the temporary file is deleted. It is deleted whether the request
succeeded, failed, or timed out.

### Is it synchronous or asynchronous?

**Synchronous.** The caller sends a file and the connection stays open until the whole document
is finished. A forty-page PDF can hold that connection for many minutes.

This looks like the wrong choice at first glance. It is the right one here, for three reasons.

**It makes the service stateless.** Nothing is stored between requests. There is no job table,
no expiry, no cleanup, no "unknown job" errors, no work stranded by a restart. Restarting the
container mid-request costs exactly one document, which BullMQ will simply send again.

**It avoids the second queue.** An asynchronous submit-and-poll API would require the Python
side to remember jobs, which is precisely the state we are trying not to have.

**It scales the obvious way.** Because there is no shared state, adding capacity is adding
identical containers behind a round-robin. Nothing needs coordinating.

The usual objection to long synchronous requests is that connections die. That is mostly a
story about load balancers and proxies with sixty-second idle defaults. Our TypeScript worker
talks to the container directly, so there is nothing in the middle to time us out. Where a
proxy is unavoidable, its read timeout has to be raised to match.

### A note on how requests are handled internally

The request handlers are ordinary blocking functions, not async ones. The web framework runs
them on a thread pool. This matters: the heavy TensorFlow work happens off the main event loop,
so a long-running extraction does not freeze the server. Health checks still answer instantly
while a document is being processed.

### What happens when multiple requests arrive at once

Only **one document is processed at a time**, enforced by a single shared slot that every entry
point must pass through.

This is not a limitation we tolerated — it is the correct behaviour. The models occupy roughly
3 GB of memory, and each page being worked on adds hundreds of megabytes more. Processing two
documents concurrently does not double throughput; it pushes the container into swap, where
everything slows down together and may be killed by the memory limit.

When a second request arrives while one is in flight, it is **rejected immediately** with a
"busy" response and a hint of how long to wait, rather than being queued or made to wait. Fast
rejection is deliberate: the caller already has a queue and knows how to back off, and a
rejected request costs nothing, whereas a request left hanging occupies a connection and
disguises the real capacity of the system.

The browser test page behaves differently — it waits its turn rather than being rejected —
because a human watching a progress bar prefers waiting to an error.

### How it handles failure

Failure is isolated to the smallest unit that makes sense.

**A page that cannot be rendered** does not stop the document. It is recorded as an error
against that page number and the remaining pages continue.

**A structure that cannot be read** does not stop the page. Other structures on the same page
are still extracted.

**Anything that fails** is recorded with the page number, the stage it failed at, and the
message. These are returned alongside the successful results, not instead of them.

The response therefore has a status of either `ok` (nothing went wrong) or `partial` (some
pages had problems, and here is everything that worked anyway). **`partial` is a success, not a
failure.** A hundred-page document with two unreadable pages should return ninety-eight pages of
results, not an error.

Every error the caller sees uses one consistent shape — a machine-readable code and a human
message — so the caller can branch on the code rather than parsing English. Unexpected internal
errors are logged in full inside the container but returned as a generic message, so stack
traces are never exposed to the caller.

### What if a document takes too long

Two time budgets, both enforced.

A **whole-document budget** (30 minutes by default) and a **per-page budget** (5 minutes),
where the per-page budget can never outlive what remains of the document budget.

When a budget runs out, processing **stops and returns everything extracted so far**, marked
with a flag saying the deadline was hit. It does not throw away the work. A caller receiving
results from the first eighteen pages of a twenty-page document is better off than one
receiving an error.

The budgets are checked between pages and between structures — at the boundaries between units
of work. This is an honest limitation worth stating: if a single call into the model were to
hang forever, the deadline could not interrupt it, because that work cannot be cancelled from
outside once it has started. In practice the decoder has a maximum output length and always
terminates. Guaranteeing preemption would require running the extraction in a separate process
that could be killed outright; the code is structured so this could be added later without
rewriting the extraction logic.

### Other limits that make it predictable

Very large uploads are rejected outright. Documents longer than the page cap are processed up
to the cap and flagged as truncated rather than refused. A page that somehow yields hundreds of
detected structures reads the first fifty and records the rest as skipped.

Each of these turns an unbounded input into a bounded amount of work. That is the difference
between a service that degrades and one that falls over.

### Startup and readiness

The models take 30–60 seconds to load. The service accepts connections immediately and loads
them in the background, exposing two separate health signals:

- **liveness** — the process is running.
- **readiness** — the models are loaded and it can actually do work.

They are separate because they answer different questions. During startup the process is alive
but useless; a single combined check cannot express that. The TypeScript worker waits for
readiness before sending anything, so a deploy does not produce a burst of failures.

If the models fail to load entirely, requests return a clear "model unavailable" error and the
next request retries the load, rather than the container sitting in a permanently broken state.

---

## The TypeScript side

### How it handles files

Files are dropped into an input directory. A producer scans it and puts one job on the BullMQ
queue per file. A worker takes jobs one at a time, sends the file to the Python module, waits
for the response, writes it out, and moves the original file into a `processed` directory.

The file moves **only after its result is safely written**. That ordering is deliberate:
anything still sitting in the input directory has not been fully processed, so an interrupted
run is always safe to simply re-run.

Failed files are left in the input directory where they are visible.

### Why the queue is here and not there

BullMQ already provides everything a job system needs — persistence, retries, backoff,
concurrency control, and visibility into what is waiting. Rebuilding that in the Python module
would duplicate it badly. Putting it here means the Python module can stay simple.

### Concurrency

The worker runs **one job at a time**, matching the Python module's single slot. Running more
would achieve nothing: the extra requests would be rejected as busy, and we would have uploaded
files for no reason.

When we add Python replicas, this number rises to match. That is the intended way to scale.

### Can an HTTP timeout happen?

Yes, and it is handled on purpose rather than avoided.

Three timers could fire during a long request. We set them so they fire in a deliberate order.

| Timer | Setting | Why |
|---|---|---|
| Python document budget | 30 minutes | fires **first** |
| Our HTTP client timeout | 40 minutes | fires second |
| BullMQ job lock | renewed continuously | never fires |

Because the Python budget is shortest, a document that runs long comes back as a **proper JSON
response** containing partial results, rather than as a dead socket. A dropped connection tells
us nothing — we cannot tell a slow document from a crashed container from a network fault. A
structured response tells us exactly what happened.

Our client timeout exists as a backstop for the case where the container dies or the network
drops and no response is ever coming.

### Does a long request break the queue?

No, and this is worth being explicit about because it is a common worry.

BullMQ protects against a worker dying mid-job by making the worker hold a lock that must be
renewed periodically; if renewal stops, the job is considered stalled and given to someone
else. The concern is that a twenty-minute request would miss its renewals and cause the same
document to be processed twice.

It does not, because renewal happens on an independent timer and waiting for an HTTP response
does not block that timer from running. The worker is idle while waiting, not busy. We also
raise the lock duration well above the default for headroom.

The rule this implies: never do heavy synchronous computation inside the worker, because that
*would* block renewal. Waiting on the network is fine.

### What happens when something goes wrong

Errors are sorted into two groups, and the distinction drives everything.

**Worth retrying** — the service was busy, still loading, hit an internal error, or the network
failed. These are transient. The job is retried up to three times with exponential backoff.

**Not worth retrying** — the file type is unsupported, the file is too large, the document is
corrupt, or authentication was rejected. These will fail identically on every attempt. The job
is failed immediately and permanently.

Spending three attempts and two backoff delays on a corrupt PDF helps nobody. Distinguishing
the two cases is the difference between a queue that recovers and a queue that wastes an hour
discovering the obvious.

A `partial` result is **not** an error. Some pages failed, most succeeded. The worker logs the
page-level problems and stores the result. Retrying would re-run the pages that already worked
and produce the same partial answer.

### Specific failure scenarios

**The Python container restarts mid-document.** The connection drops, the client reports a
network error, that is classified as retryable, and BullMQ sends the document again. The whole
document is reprocessed. This is the price of statelessness and it is the right trade: the
alternative is a half-finished job recorded somewhere that nobody cleans up.


**Redis becomes unavailable.** Queued jobs are held in Redis and survive as long as it does.
The worker reconnects when it returns. Anything genuinely lost is recoverable because the
source files are still in the input directory — the durable record of what needs doing is the
files themselves, not the queue.

**The result cannot be written or the file cannot be moved.** The document has already been
processed successfully. Failing the job would cause a full reprocess for a filesystem problem,
so a failed move is logged as a warning and the job still succeeds.

**The same file is submitted twice.** Each job is identified by file name, size and
modification time, so re-running skips unchanged files and picks up genuinely replaced ones.
A file whose result already exists is skipped unless explicitly forced.

---

## What we would change as this grows

The current design assumes moderate volume and one extraction container. The pieces that would
change first, in order:

**More throughput** — run several Python containers behind a round-robin and raise the worker
concurrency to match. Nothing in either codebase needs restructuring, because the service
holds no state.

**Guaranteed preemption** — move extraction into a supervised child process that can be killed
on a deadline. This closes the one honest gap in the timeout story. The extraction logic is
already isolated from the web layer so it can move without being rewritten.

**Very large documents** — split a PDF into page ranges on the TypeScript side and submit them
as separate jobs, so progress is visible and a failure costs one chunk rather than the whole
document.

None of these are needed now. They are listed so it is clear the design has somewhere to go.
