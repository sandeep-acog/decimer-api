import { appendFile, mkdir, rename, unlink } from "node:fs/promises";
import { extname, join } from "node:path";

import { config } from "./config.ts";
import type { PredictResponse } from "./types.ts";

const SUMMARY = "summary.jsonl";

export function outputPathFor(name: string): string {
  return join(config.outputDir, `${name.replace(/\.[^.]+$/, "")}.smiles.json`);
}

/** Full response per file, plus one summary line per file for quick scanning. */
export async function writeResult(name: string, result: PredictResponse): Promise<string> {
  await mkdir(config.outputDir, { recursive: true });

  const out = outputPathFor(name);
  await Bun.write(out, JSON.stringify(result, null, 2));

  const summary = {
    file: name,
    status: result.status,
    structure_count: result.structure_count,
    pages_with_structures: result.pages
      .filter((p) => p.structure_count > 0)
      .map((p) => p.page),
    weakest_confidence: weakest(result),
    truncated: result.truncated,
    timed_out: result.timed_out,
    error_count: result.errors.length,
    duration_ms: result.duration_ms,
    finished_at: new Date().toISOString(),
  };
  await appendFile(join(config.outputDir, SUMMARY), `${JSON.stringify(summary)}\n`);

  return out;
}

/** Move a finished file out of the drop directory. Returns where it landed. */
export async function moveToProcessed(sourcePath: string, name: string): Promise<string> {
  await mkdir(config.processedDir, { recursive: true });
  const target = await freeName(config.processedDir, name);

  try {
    await rename(sourcePath, target);
  } catch (e) {
    // rename can't cross filesystems, which happens as soon as INPUT_DIR is a
    // mount; copy and unlink instead
    if ((e as NodeJS.ErrnoException).code !== "EXDEV") throw e;
    await Bun.write(target, Bun.file(sourcePath));
    await unlink(sourcePath);
  }
  return target;
}

/** Never clobber an earlier file of the same name. */
async function freeName(dir: string, name: string): Promise<string> {
  const target = join(dir, name);
  if (!(await Bun.file(target).exists())) return target;

  const ext = extname(name);
  const stem = ext ? name.slice(0, -ext.length) : name;
  return join(dir, `${stem}-${Date.now()}${ext}`);
}

/** Lowest min_token across the document — the first thing to eyeball. */
function weakest(result: PredictResponse): number | null {
  const mins = result.pages
    .flatMap((p) => p.structures)
    .map((s) => s.confidence.min_token)
    .filter((v): v is number => v !== null);
  return mins.length > 0 ? Math.min(...mins) : null;
}
