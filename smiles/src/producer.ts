import { readdir, stat } from "node:fs/promises";
import { extname, join } from "node:path";

import { config } from "./config.ts";
import { log } from "./logger.ts";
import { queue } from "./queue.ts";
import { outputPathFor } from "./results.ts";

const SUPPORTED = new Set([".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"]);

export async function enqueueAll(): Promise<number> {
  let entries: string[];
  try {
    entries = await readdir(config.inputDir);
  } catch {
    log.warn(`input directory ${config.inputDir} not found — nothing to do`);
    return 0;
  }

  let queued = 0;
  for (const entry of entries.sort()) {
    if (!SUPPORTED.has(extname(entry).toLowerCase())) continue;

    const path = join(config.inputDir, entry);
    const info = await stat(path);
    if (!info.isFile()) continue;

    // an existing output file is the durable "already done" marker; it survives
    // a flushed Redis, which the job history does not
    if (!config.force && (await Bun.file(outputPathFor(entry)).exists())) {
      log.info(`skip ${entry} (already has output; FORCE=1 to redo)`);
      continue;
    }

    // keying the job id on size+mtime means re-running is a no-op for unchanged
    // files but picks up one that was replaced in the drop directory
    const jobId = `${entry}:${info.size}:${Math.floor(info.mtimeMs)}`;
    if (await queue.getJob(jobId)) {
      log.info(`skip ${entry} (already queued)`);
      continue;
    }

    await queue.add(
      "predict",
      { path, name: entry },
      {
        jobId,
        attempts: config.attempts,
        backoff: { type: "exponential", delay: 5_000 },
        removeOnComplete: 100,
        removeOnFail: 500,
      },
    );
    log.info(`queued ${entry}`);
    queued++;
  }

  return queued;
}
