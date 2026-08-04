import { UnrecoverableError, Worker } from "bullmq";
import type { Job } from "bullmq";

import { DecimerError, predict } from "./client.ts";
import { config } from "./config.ts";
import { log } from "./logger.ts";
import { connection } from "./queue.ts";
import type { SmilesJob } from "./queue.ts";
import { moveToProcessed, writeResult } from "./results.ts";

async function process(job: Job<SmilesJob>): Promise<unknown> {
  const { path, name } = job.data;
  const attempt = job.attemptsMade + 1;
  log.info(`${name}: sending (attempt ${attempt}/${config.attempts})`);

  const started = Date.now();
  let result;
  try {
    result = await predict(path);
  } catch (e) {
    if (e instanceof DecimerError && !e.retryable) {
      // a 400 or 413 fails identically forever; don't burn the remaining attempts
      throw new UnrecoverableError(`${e.code}: ${e.message}`);
    }
    throw e;
  }

  const out = await writeResult(name, result);
  const seconds = ((Date.now() - started) / 1000).toFixed(1);

  const pages = result.pages.filter((p) => p.structure_count > 0).map((p) => p.page);
  log.info(
    `${name}: ${result.structure_count} structures on ${pages.length} pages ` +
      `[${pages.join(", ")}] in ${seconds}s -> ${out}`,
  );

  // no boxes at all usually means the service's segmenter predates return_bboxes
  const noBox = result.pages.flatMap((p) => p.structures).filter((s) => !s.bbox).length;
  if (noBox > 0) log.warn(`${name}: ${noBox} structures came back without a bounding box`);

  // partial means some pages failed and the rest succeeded — worth flagging,
  // not worth retrying
  if (result.status === "partial") {
    log.warn(`${name}: ${result.errors.length} page errors, kept what succeeded`);
    for (const e of result.errors.slice(0, 5)) {
      log.warn(`  page ${e.page} (${e.stage}): ${e.message}`);
    }
  }
  if (result.timed_out) log.warn(`${name}: server deadline hit, results are incomplete`);
  if (result.truncated) log.warn(`${name}: document was longer than the page cap`);

  // the result is already written, so a failed move must not fail the job — a
  // retry would reprocess the whole document for nothing
  try {
    log.info(`${name}: moved to ${await moveToProcessed(path, name)}`);
  } catch (e) {
    const reason = e instanceof Error ? e.message : String(e);
    log.warn(`${name}: processed, but could not move it out of input — ${reason}`);
  }

  return { name, status: result.status, structure_count: result.structure_count };
}

export function startWorker(): Worker<SmilesJob> {
  const worker = new Worker<SmilesJob>(config.queueName, process, {
    connection,
    concurrency: config.concurrency,
    lockDuration: config.lockDurationMs,
  });

  worker.on("failed", (job, err) => {
    const name = job?.data.name ?? "unknown";
    const attempt = (job?.attemptsMade ?? 0);
    if (err instanceof UnrecoverableError || attempt >= config.attempts) {
      log.error(`${name}: gave up — ${err.message}`);
    } else {
      log.warn(`${name}: attempt ${attempt} failed, will retry — ${err.message}`);
    }
  });

  worker.on("error", (err) => log.error(`worker error: ${err.message}`));

  return worker;
}
