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


class BoundingBox(BaseModel):
    """Where the structure sits on the page, in page-image pixels.

    Origin is the top-left corner: x runs right, y runs down. Coordinates are
    only meaningful against that page's width and height.
    """

    x1: int = Field(description="Left edge.")
    y1: int = Field(description="Top edge.")
    x2: int = Field(description="Right edge.")
    y2: int = Field(description="Bottom edge.")


class ECFPFingerprint(BaseModel):
    radius: int = Field(description="Morgan radius; 2 is the standard ECFP4 diameter-4 flavor.")
    n_bits: int = Field(description="Length of the folded bit vector `bits` indexes into.")
    bits: list[int] = Field(description="Sorted indices of set bits (sparse form).")


class MoleculeProperties(BaseModel):
    canonical_smiles: str = Field(description="RDKit canonical form, stereochemistry stripped.")
    isomeric_smiles: str = Field(description="RDKit canonical form, stereochemistry retained.")
    inchi: str | None = Field(
        default=None,
        description="Null when RDKit's InChI algorithm can't represent this structure.",
    )
    inchikey: str | None = Field(default=None, description="Null whenever inchi is null.")
    ecfp: ECFPFingerprint


class Structure(BaseModel):
    page: int
    index: int = Field(description="Position within the page, in detection order.")
    smiles: str
    bbox: BoundingBox | None = Field(
        default=None, description="Null if the segmenter could not supply a location."
    )
    confidence: ConfidenceSummary
    tokens: list[TokenConfidence] | None = Field(
        default=None, description="Omitted when include_tokens=false."
    )
    properties: MoleculeProperties | None = Field(
        default=None, description="Null if RDKit could not parse DECIMER's own SMILES output."
    )


class PageError(BaseModel):
    page: int = Field(description="0 for document-level problems.")
    stage: str = Field(description="render | segment | predict | properties | deadline | limit")
    message: str


class PageResult(BaseModel):
    page: int
    width: int | None = Field(
        default=None, description="Page image width in pixels; the frame bbox refers to."
    )
    height: int | None = Field(default=None, description="Page image height in pixels.")
    structure_count: int
    structures: list[Structure] = Field(default_factory=list)
    errors: list[PageError] = Field(default_factory=list)
    duration_ms: int


class DocumentInfo(BaseModel):
    filename: str | None = None
    kind: str = Field(description="pdf | image")
    page_count: int
    pages_processed: int
    dpi: int | None = Field(
        default=None, description="Resolution PDF pages were rendered at. Null for images."
    )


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


class SmilesRequest(BaseModel):
    smiles: str = Field(description="A SMILES string, e.g. one returned by /predict, possibly edited.")


class PropertiesResponse(BaseModel):
    smiles: str = Field(description="Echoes the input string as received.")
    properties: MoleculeProperties
