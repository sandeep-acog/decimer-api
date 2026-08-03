import { Queue } from "bullmq";
import type { ConnectionOptions } from "bullmq";

import { config } from "./config.ts";

export interface SmilesJob {
  /** Path to the file on disk. */
  path: string;
  /** Basename, used for the output filename and log lines. */
  name: string;
}

export const connection: ConnectionOptions = {
  host: config.redisHost,
  port: config.redisPort,
  // required by BullMQ workers: ioredis' default retry cap aborts the blocking
  // commands the worker uses to wait for jobs
  maxRetriesPerRequest: null,
};

export const queue = new Queue<SmilesJob>(config.queueName, { connection });

/** Resolves once nothing is waiting, active, delayed or paused. */
export async function waitUntilIdle(): Promise<void> {
  for (;;) {
    const counts = await queue.getJobCounts("waiting", "active", "delayed", "prioritized");
    const outstanding =
      (counts.waiting ?? 0) + (counts.active ?? 0) + (counts.delayed ?? 0) + (counts.prioritized ?? 0);
    if (outstanding === 0) return;
    await Bun.sleep(1_000);
  }
}
