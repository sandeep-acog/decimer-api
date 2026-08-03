import { waitForReady } from "./src/client.ts";
import { config } from "./src/config.ts";
import { log } from "./src/logger.ts";
import { enqueueAll } from "./src/producer.ts";
import { queue, waitUntilIdle } from "./src/queue.ts";
import { startWorker } from "./src/worker.ts";

type Mode = "run" | "watch" | "enqueue" | "worker";

const mode = (Bun.argv[2] ?? "run") as Mode;
const WATCH_INTERVAL_MS = 5_000;

async function main(): Promise<void> {
  log.info(`mode=${mode} api=${config.apiUrl} in=${config.inputDir} out=${config.outputDir}`);

  if (mode === "enqueue") {
    const n = await enqueueAll();
    log.info(`queued ${n} file(s)`);
    await queue.close();
    return;
  }

  await waitForReady();
  log.info("service is ready");

  const worker = startWorker();
  const shutdown = async () => {
    log.info("shutting down...");
    await worker.close();
    await queue.close();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);

  if (mode === "worker") {
    log.info("consuming until interrupted");
    return; // the worker keeps the process alive
  }

  const queued = await enqueueAll();
  log.info(`queued ${queued} file(s)`);

  if (mode === "watch") {
    log.info(`watching ${config.inputDir} every ${WATCH_INTERVAL_MS / 1000}s — ctrl-c to stop`);
    for (;;) {
      await Bun.sleep(WATCH_INTERVAL_MS);
      await enqueueAll();
    }
  }

  await waitUntilIdle();
  log.info("queue drained");
  await worker.close();
  await queue.close();
}

main().catch((e) => {
  log.error(e instanceof Error ? e.message : String(e));
  process.exit(1);
});
