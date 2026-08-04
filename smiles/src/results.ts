import { appendFile, mkdir, rename, unlink } from "node:fs/promises";
import { extname, join } from "node:path";

import { config } from "./config.ts";
import type { PredictResponse, Structure } from "./types.ts";

const SUMMARY = "summary.jsonl";

function stemOf(name: string): string {
  return name.replace(/\.[^.]+$/, "");
}

export function outputPathFor(name: string): string {
  return join(config.outputDir, `${stemOf(name)}.smiles.json`);
}

/** Full response per file, a readable listing, and one summary line per file. */
export async function writeResult(name: string, result: PredictResponse): Promise<string> {
  await mkdir(config.outputDir, { recursive: true });

  const out = outputPathFor(name);
  await Bun.write(out, JSON.stringify(result, null, 2));
  await Bun.write(join(config.outputDir, `${stemOf(name)}.structures.txt`), listing(name, result));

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

/** One line per structure — where it sits, how sure we are, what it read. */
function listing(name: string, result: PredictResponse): string {
  const { document: doc } = result;
  const lines = [
    `${name} — ${result.structure_count} structures across ${doc.pages_processed}/${doc.page_count} pages`,
    doc.dpi ? `bbox coordinates are ${doc.dpi} DPI page pixels, origin top-left` : "",
    "",
  ].filter(Boolean);

  for (const page of result.pages) {
    if (page.structure_count === 0) continue;
    const size = page.width && page.height ? ` (${page.width}×${page.height}px)` : "";
    lines.push(`page ${page.page}${size}`);
    for (const s of page.structures) lines.push(`  ${row(s)}`);
    lines.push("");
  }

  if (result.errors.length > 0) {
    lines.push("errors");
    for (const e of result.errors) lines.push(`  page ${e.page} (${e.stage}): ${e.message}`);
    lines.push("");
  }
  return lines.join("\n");
}

function row(s: Structure): string {
  const at = s.bbox
    ? `[${s.bbox.x1},${s.bbox.y1} ${s.bbox.x2 - s.bbox.x1}×${s.bbox.y2 - s.bbox.y1}]`
    : "[no bbox]";
  const c = s.confidence;
  const conf = c.token_count > 0 ? `gm=${fmt(c.geometric_mean)} min=${fmt(c.min_token)}` : "no conf";
  return `#${String(s.index).padEnd(3)} ${at.padEnd(24)} ${conf.padEnd(22)} ${s.smiles}`;
}

function fmt(v: number | null): string {
  return v === null ? "—" : v.toFixed(3);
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
