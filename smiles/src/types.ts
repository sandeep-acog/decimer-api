/** Mirrors the response models in the Python service (app/schemas.py). */

export interface TokenConfidence {
  token: string;
  confidence: number;
}

export interface ConfidenceSummary {
  /** Token probabilities averaged in log space. The principled sequence score. */
  geometric_mean: number | null;
  arithmetic_mean: number | null;
  /** Weakest link. Usually the one worth gating on. */
  min_token: number | null;
  min_token_index: number | null;
  token_count: number;
}

/**
 * Position on the page image, in pixels, origin top-left. Only meaningful
 * against that page's width/height.
 */
export interface BoundingBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface Structure {
  page: number;
  index: number;
  smiles: string;
  /** null when the segmenter could not supply a location. */
  bbox: BoundingBox | null;
  confidence: ConfidenceSummary;
  /** null when the request passed include_tokens=false. */
  tokens: TokenConfidence[] | null;
}

export interface PageError {
  /** 0 for document-level problems. */
  page: number;
  stage: "render" | "segment" | "predict" | "deadline" | "limit";
  message: string;
}

export interface PageResult {
  page: number;
  /** Page image size in pixels — the frame bbox coordinates refer to. */
  width: number | null;
  height: number | null;
  structure_count: number;
  structures: Structure[];
  errors: PageError[];
  duration_ms: number;
}

export interface DocumentInfo {
  filename: string | null;
  kind: "pdf" | "image";
  page_count: number;
  pages_processed: number;
  /** Resolution PDF pages were rendered at. null for images. */
  dpi: number | null;
}

export interface PredictResponse {
  /** "partial" means some pages failed and the rest succeeded — not a failure. */
  status: "ok" | "partial";
  document: DocumentInfo;
  structure_count: number;
  /** Flat list across all pages. `pages` is the page-attributed version. */
  smiles: string[];
  pages: PageResult[];
  errors: PageError[];
  truncated: boolean;
  timed_out: boolean;
  duration_ms: number;
}

export interface ApiErrorBody {
  error: { code: string; message: string };
}
