import { basename } from "node:path";

import { config } from "./config.ts";
import type { ApiErrorBody, PredictResponse } from "./types.ts";

/** Codes the service documents as worth retrying. */
const RETRYABLE = new Set(["busy", "model_unavailable", "internal_error", "timeout"]);

export class DecimerError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status: number,
    readonly retryable: boolean,
  ) {
    super(message);
    this.name = "DecimerError";
  }
}

function authHeaders(): Record<string, string> {
  if (!config.authCookie) return {};
  return { Cookie: `${config.authCookieName}=${config.authCookie}` };
}

/**
 * The proxy answers an unauthenticated request with a redirect to its login
 * page, or with the page itself. Following that would hand us a 200 full of
 * HTML, so treat both as a clear auth failure instead.
 */
function assertAuthenticated(res: Response): void {
  if (res.status >= 300 && res.status < 400) {
    throw new DecimerError(
      `redirected to ${res.headers.get("location") ?? "(no location)"} — ` +
        "the auth cookie was rejected; it may have expired",
      "auth_failed",
      res.status,
      false,
    );
  }
  if (res.status === 401 || res.status === 403) {
    throw new DecimerError(
      "authentication rejected — check DECIMER_AUTH_COOKIE, it may have expired",
      "auth_failed",
      res.status,
      false,
    );
  }
}

async function assertJson(res: Response): Promise<void> {
  const type = res.headers.get("content-type") ?? "";
  if (type.includes("application/json")) return;

  const preview = (await res.text()).slice(0, 160).replace(/\s+/g, " ");
  throw new DecimerError(
    `expected JSON but got ${type || "no content-type"} — this is usually the ` +
      `auth portal rather than the API: ${preview}`,
    "unexpected_response",
    res.status,
    false,
  );
}

/** Block until the models have finished loading. 503 until then. */
export async function waitForReady(timeoutMs = 300_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let announced = false;

  while (Date.now() < deadline) {
    try {
      const res = await fetch(new URL("/readyz", config.apiUrl), {
        headers: authHeaders(),
        redirect: "manual",
        signal: AbortSignal.timeout(10_000),
      });
      assertAuthenticated(res); // don't spin for five minutes on a dead token
      if (res.ok) return;
      if (!announced) {
        console.log(`waiting for ${config.apiUrl} to load its models...`);
        announced = true;
      }
    } catch (e) {
      if (e instanceof DecimerError) throw e;
      if (!announced) {
        console.log(`waiting for ${config.apiUrl} to come up...`);
        announced = true;
      }
    }
    await Bun.sleep(2_000);
  }
  throw new Error(`${config.apiUrl} was not ready within ${timeoutMs / 1000}s`);
}

export async function predict(filePath: string): Promise<PredictResponse> {
  const file = Bun.file(filePath);
  if (!(await file.exists())) {
    throw new DecimerError(`file not found: ${filePath}`, "missing_file", 0, false);
  }

  // the filename carries the extension the service validates against
  const form = new FormData();
  form.append("file", file, basename(filePath));

  const url = new URL("/predict", config.apiUrl);
  if (!config.includeTokens) url.searchParams.set("include_tokens", "false");

  let res: Response;
  try {
    res = await fetch(url, {
      method: "POST",
      body: form,
      headers: authHeaders(),
      redirect: "manual",
      signal: AbortSignal.timeout(config.requestTimeoutMs),
    });
  } catch (e) {
    // connection refused, reset, TLS failure, or our own timeout — retry
    const reason = e instanceof Error ? e.message : String(e);
    throw new DecimerError(`request failed: ${reason}`, "network_error", 0, true);
  }

  assertAuthenticated(res);

  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as ApiErrorBody | null;
    const code = body?.error?.code ?? "http_error";
    const message = body?.error?.message ?? `HTTP ${res.status}`;
    throw new DecimerError(message, code, res.status, RETRYABLE.has(code) || res.status >= 500);
  }

  await assertJson(res);
  return (await res.json()) as PredictResponse;
}
