"""Published haplotype direction rows for gene lookup."""

from collections import defaultdict
import csv
from pathlib import Path


def load_curated(path):
    path = Path(path)
    by_id = defaultdict(list)
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            if not row["gene_id"] or not row["label"] or not row["direction"]:
                continue
            by_id[row["gene_id"]].append({
                "haplotype": row["label"], "control": row["control_label"],
                "trait": row["trait"], "function": row["effect"],
                "direction": row["direction"], "judgment": row["judgment"],
                "context": row["context"], "doi": row["doi"],
            })
    return dict(by_id)


def attach_directions(result, curated):
    if result is not None:
        gene = result["gene"]
        gene["curated_haplotypes"] = curated.get(gene.get("rap")) or curated.get(gene.get("id"), [])
    return result
