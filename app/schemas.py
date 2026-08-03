"""Response models. These are what generate the schema at /docs and /openapi.json."""
from pydantic import BaseModel, Field


class TokenConfidence(BaseModel):
    token: str
    confidence: float


class ConfidenceSummary(BaseModel):
    geometric_mean: float | None = Field(
        default=None, description="Sequence probability averaged in log space."
    )
    arithmetic_mean: float | None = Field(
        default=None, description="Plain average of the token probabilities."
    )
    min_token: float | None = Field(
        default=None, description="Lowest single-token probability in the string."
    )
    min_token_index: int | None = None
    token_count: int = 0


class Structure(BaseModel):
    page: int
    index: int = Field(description="Position within the page, in detection order.")
    smiles: str
    confidence: ConfidenceSummary
    tokens: list[TokenConfidence] | None = Field(
        default=None, description="Omitted when include_tokens=false."
    )


class PageError(BaseModel):
    page: int = Field(description="0 for document-level problems.")
    stage: str = Field(description="render | segment | predict | deadline | limit")
    message: str


class PageResult(BaseModel):
    page: int
    structure_count: int
    structures: list[Structure] = Field(default_factory=list)
    errors: list[PageError] = Field(default_factory=list)
    duration_ms: int


class DocumentInfo(BaseModel):
    filename: str | None = None
    kind: str = Field(description="pdf | image")
    page_count: int
    pages_processed: int


class PredictResponse(BaseModel):
    status: str = Field(description="ok when nothing failed, otherwise partial.")
    document: DocumentInfo
    structure_count: int
    smiles: list[str] = Field(
        default_factory=list, description="Flat list across all pages, in page order."
    )
    pages: list[PageResult] = Field(default_factory=list)
    errors: list[PageError] = Field(
        default_factory=list, description="Every page error, aggregated."
    )
    truncated: bool = False
    timed_out: bool = False
    duration_ms: int


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class JobAccepted(BaseModel):
    id: str
    status: str
    queued_behind: int
