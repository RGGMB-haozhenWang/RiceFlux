"""Read the released V2 evidence view without opening a deployment database."""

import csv
import io
import json


PATH = "/formats/ontology/v2/evidence.json"
SCHEMA = "riceflux.evidence.v2"
COLUMNS = (
    "evidence_id", "gene_id", "rap_id", "gene_name", "haplotype", "definition_id",
    "definition_iri_v1", "trait_id", "trait", "direction", "finding", "context",
    "locator", "doi", "source_url", "components", "phase_requirement",
    "assertion_kind", "scope", "evidence_grade", "visibility", "workbench_path",
)
PUBLIC_VISIBILITY = {"public_detail", "public_summary"}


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
    if evidence_id is not None:
        selected = [row for row in rows if row["evidence_id"] == evidence_id.strip()]
    else:
        name = gene.strip().casefold()
        selected = [row for row in rows if name in {
            row["gene_id"].casefold(), row["rap_id"].casefold(), row["gene_name"].casefold()
        }]
    return {**data, "evidence": selected}


def tsv(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({**row, "components": json.dumps(row["components"], ensure_ascii=False,
                                                       separators=(",", ":"))})
    return out.getvalue()
