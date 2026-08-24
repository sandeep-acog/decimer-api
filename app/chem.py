"""RDKit adapter: one SMILES string -> canonical form, InChI, InChIKey, ECFP.

Everything version-specific about RDKit is contained here, mirroring the role
app/recognition.py plays for the DECIMER libraries. Used both per-structure in
the extraction pipeline and directly by POST /properties, so a caller who edits
a returned SMILES gets the exact same derived values back.
"""
from typing import Any

from rdkit import Chem, RDLogger
from rdkit.Chem import rdFingerprintGenerator

from .config import ECFP_N_BITS, ECFP_RADIUS
from .errors import InvalidSmiles

# RDKit reports parse/InChI problems through its own C++ logger, not `logging`,
# straight to stderr. A malformed SMILES is an expected, per-item outcome here
# (an edited SMILES, an unusual DECIMER read) not a bug, so it shouldn't spam
# the container log on every occurrence the way an uncaught warning would.
RDLogger.DisableLog("rdApp.*")

_morgan = rdFingerprintGenerator.GetMorganGenerator(radius=ECFP_RADIUS, fpSize=ECFP_N_BITS)


def parse(smiles: str) -> Chem.Mol:
    smiles = (smiles or "").strip()
    if not smiles:
        raise InvalidSmiles("empty SMILES string")
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise InvalidSmiles(f"could not parse SMILES: {smiles!r}")
    return mol


def properties(smiles: str) -> dict[str, Any]:
    """Every derived property for one SMILES string.

    Raises InvalidSmiles if RDKit cannot parse it at all. inchi/inchikey are
    None rather than raising when the structure parses but InChI's own
    algorithm can't represent it (e.g. some organometallics) -- that is a
    property of the molecule, not a request failure.
    """
    mol = parse(smiles)
    inchi = _inchi(mol)
    return {
        "canonical_smiles": Chem.MolToSmiles(mol, isomericSmiles=False),
        "isomeric_smiles": Chem.MolToSmiles(mol, isomericSmiles=True),
        "inchi": inchi,
        "inchikey": _inchikey(inchi),
        "ecfp": _ecfp(mol),
    }


def _inchi(mol: Chem.Mol) -> str | None:
    try:
        value = Chem.MolToInchi(mol)
    except Exception:
        return None
    return value or None


def _inchikey(inchi: str | None) -> str | None:
    if not inchi:
        return None
    try:
        key = Chem.InchiToInchiKey(inchi)
    except Exception:
        return None
    return key or None


def _ecfp(mol: Chem.Mol) -> dict[str, Any]:
    """Sparse (on-bit) form of the Morgan fingerprint.

    n_bits + bits is enough to reconstruct the full bit vector and is what
    similarity search and storage layers expect; the dense 2048-bit string
    itself would just be mostly zeros.
    """
    fp = _morgan.GetFingerprint(mol)
    return {
        "radius": ECFP_RADIUS,
        "n_bits": ECFP_N_BITS,
        "bits": sorted(fp.GetOnBits()),
    }
