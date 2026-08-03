const redisUrl = new URL(Bun.env.REDIS_URL ?? "redis://localhost:6379");

export const config = {
  apiUrl: Bun.env.DECIMER_API_URL ?? "http://localhost:8000",
  inputDir: Bun.env.INPUT_DIR ?? "./input",
  outputDir: Bun.env.OUTPUT_DIR ?? "./output",
  processedDir: Bun.env.PROCESSED_DIR ?? "./processed",

  // Session cookie for the reverse proxy in front of the service. Empty when
  // talking to a local container.
  authCookieName: Bun.env.DECIMER_AUTH_COOKIE_NAME ?? "rp_auth",
  authCookie: Bun.env.DECIMER_AUTH_COOKIE ?? "",

  redisHost: redisUrl.hostname,
  redisPort: Number(redisUrl.port || 6379),
  queueName: Bun.env.QUEUE_NAME ?? "smiles",

  // One at a time. The service holds a single inference slot and answers 429 if
  // you exceed it, so anything higher just wastes uploads.
  concurrency: Number(Bun.env.CONCURRENCY ?? 1),
  attempts: Number(Bun.env.ATTEMPTS ?? 3),

  // Longer than the service's own DECIMER_DOCUMENT_TIMEOUT_S (1800s default) so
  // its deadline fires first and we get a JSON error instead of a dead socket.
  requestTimeoutMs: Number(Bun.env.REQUEST_TIMEOUT_MS ?? 2_400_000),

  // Headroom for the job lock. BullMQ renews this on a timer and `await fetch`
  // doesn't block the event loop, so a long request stays healthy regardless.
  lockDurationMs: Number(Bun.env.LOCK_DURATION_MS ?? 300_000),

  includeTokens: (Bun.env.INCLUDE_TOKENS ?? "true") !== "false",
  force: Bun.env.FORCE === "1",
} as const;
