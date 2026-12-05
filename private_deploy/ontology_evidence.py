"""Read the released V2 evidence view without opening a deployment database."""

import csv
import gzip
import io
import json


PATH = "/formats/ontology/v2/evidence.json"
SCHEMA = "riceflux.evidence.v2"
COVERAGE_FILE = "coverage.json.gz"
COVERAGE_SCHEMA = "riceflux.evidence.coverage.v2"
COVERAGE_COLUMNS = ("gene_id", "msu_id", "rap_id", "gene_name", "status", "evidence_count", "documentation")
COVERAGE_STATUS = {"available", "definition_missing", "source_missing", "not_documented"}
COLUMNS = (
    "evidence_id", "gene_id", "rap_id", "gene_name", "haplotype", "definition_id",
    "definition_iri_v1", "trait_id", "trait", "direction", "finding", "context",
    "locator", "doi", "source_url", "components", "phase_requirement",
    "assertion_kind", "scope", "evidence_grade", "visibility", "workbench_path",
)
ADDITIONAL_COLUMNS = ("snapshot_gene_id", "definition_aliases", "provenance", "effect_provenance", "basis", "judgment")
PUBLIC_VISIBILITY = {"public_detail", "public_summary"}


class AmbiguousGeneError(ValueError):
    """The query needs a stable gene identifier."""


def load_coverage(path):
    if not path.exists():
        return []
    if path.is_symlink():
        raise ValueError("Invalid V2 coverage path.")
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("schema") != COVERAGE_SCHEMA or not isinstance(data.get("genes"), list):
        raise ValueError("Invalid V2 coverage release.")
    genes = data["genes"]
    if any(not isinstance(row, dict) or row.get("status") not in COVERAGE_STATUS
           or any(not isinstance(row.get(key), str) for key in COVERAGE_COLUMNS[:4])
           or not row["gene_id"] or type(row.get("evidence_count")) is not int
           or row["evidence_count"] < 0 or (row["evidence_count"] > 0) != (row["status"] == "available")
           for row in genes) or len({row["gene_id"] for row in genes}) != len(genes):
        raise ValueError("Invalid V2 coverage records.")
    return genes


def stable_ids(row):
    return {row[key].casefold() for key in ("gene_id", "msu_id", "rap_id") if row.get(key)}


def evidence_matches(row, gene):
    if row.get("snapshot_gene_id"):
        return row["snapshot_gene_id"] == gene["gene_id"]
    return bool(stable_ids(row) & stable_ids(gene))


def query(path, *, gene=None, evidence_id=None):
    supplied = [value for value in (gene, evidence_id) if value is not None]
    if len(supplied) != 1 or not supplied[0].strip() or len(supplied[0]) > 200:
        raise ValueError("Provide one gene or evidence ID (maximum 200 characters).")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("evidence"), list):
        raise ValueError("Invalid V2 evidence release.")
    rows = data["evidence"]
    if any(not isinstance(row, dict) or row.get("visibility") not in PUBLIC_VISIBILITY
           or not isinstance(row.get("evidence_id"), str) or not row["evidence_id"]
           or any(not isinstance(row.get(key), str) for key in ("gene_id", "rap_id", "gene_name"))
           for row in rows) or len({row["evidence_id"] for row in rows}) != len(rows):
        raise ValueError("Invalid V2 evidence records.")
    coverage = load_coverage(path.with_name(COVERAGE_FILE))
    if evidence_id is not None:
        selected = [row for row in rows if row["evidence_id"] == evidence_id.strip()]
        scope = [gene for gene in coverage if any(evidence_matches(row, gene) for row in selected)]
    else:
        name = gene.strip().casefold()
        scope = [row for row in coverage if name == row["gene_id"].casefold()]
        if not scope:
            scope = [row for row in coverage if name in stable_ids(row)]
        if not scope:
            scope = [row for row in coverage if name == row["gene_name"].casefold()]
        if len(scope) > 1:
            raise AmbiguousGeneError("Ambiguous gene name; use a stable gene ID.")
        if coverage:
            selected = [row for row in rows if scope and evidence_matches(row, scope[0])]
            if scope and len(selected) != scope[0]["evidence_count"]:
                raise ValueError("V2 evidence and gene coverage disagree.")
        else:
            selected = [row for row in rows if name in stable_ids(row) | {row["gene_name"].casefold()}]
    result = {**data, "evidence": selected}
    if coverage:
        result["coverage"] = scope
    return result


def tsv(rows, coverage=False):
    out = io.StringIO(newline="")
    extra = tuple(key for key in ADDITIONAL_COLUMNS if any(key in row for row in rows))
    columns = COVERAGE_COLUMNS if coverage else (*COLUMNS[:-1], *extra, COLUMNS[-1])
    writer = csv.DictWriter(out, fieldnames=columns, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                         if isinstance(value, (dict, list)) else value for key, value in row.items()})
    return out.getvalue()
