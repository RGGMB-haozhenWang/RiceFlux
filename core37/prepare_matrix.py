"""Assemble static, private Core 37 material matrices from verified results."""
import argparse
from collections import Counter
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

PANELS = [("6044", "6044", 6044), ("3K", "3k", 3024), ("RiceNavi", "ricenavi", 404)]
DETAIL_SIZE = 96
STATUS = {
    "identified": "identified_n", "partial_definition": "partial_definition_n",
    "supporting_only": "supporting_only_n", "unphased_heterozygous": "unphased_heterozygous_n",
    "missing_or_uncovered": "missing_or_uncovered_n", "unidentifiable": "unidentifiable_n",
    "other_observed_allele": "other_observed_allele_n",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_table(path, receipts, expected=None):
    raw = path.read_bytes()
    digest = sha(raw)
    if expected and (digest != expected["sha256"] or len(raw) != expected["bytes"]):
        raise ValueError(f"Source file differs from its frozen manifest: {path}")
    receipts[str(path)] = digest
    text = gzip.decompress(raw) if path.suffix == ".gz" else raw
    return csv.DictReader(io.StringIO(text.decode("utf-8-sig")), delimiter="\t")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def write_gzip(path, value):
    path.write_bytes(gzip.compress(json_bytes(value), compresslevel=6, mtime=0))


def metadata(root, pheno3k, receipts):
    prior = root / "public/prior"
    names = {row["accession_id"]: row["name_zh"] for row in read_table(prior / "accession_names_zh.tsv.gz", receipts) if row["name_zh"]}
    field6044 = [(r["column"], r["trait"], r["site"], r["year"], "", "10.1016/j.molp.2025.03.007")
                 for r in read_table(prior / "phenotype_dictionary.tsv", receipts)]
    field3k = [(r["environment_id"], r["trait_name"], r["site"], r["year"], r["unit"], r["source_doi"] or r["source_url"])
               for r in read_table(pheno3k / "environments.tsv", receipts)]
    fieldnavi = [
        ("amylose_percent", "直链淀粉含量", "", "", "%", "RiceNavi"),
        ("heading_days", "抽穗期", "", "", "d", "RiceNavi"),
        ("protein_percent", "蛋白质含量", "", "", "%", "RiceNavi"),
        ("yield_g_per_plant", "单株产量", "", "", "g", "RiceNavi"),
    ]
    sources = {
        "6044": (prior / "phenotypes_6044.tsv.gz", "accession_id", field6044),
        "3K": (pheno3k / "phenotypes.tsv", "sample_id", field3k),
        "RiceNavi": (root / "public/sources/ricenavi-20261025/materials.tsv", "material_id", fieldnavi),
    }
    return names, sources


def measured_values(data_file, key, fields, receipts):
    seen = {}
    for row in read_table(data_file, receipts):
        sample = row[key]
        if sample in seen or not sample:
            raise ValueError(f"Duplicate or blank phenotype ID in {data_file}: {sample}")
        values = []
        for i, (field, *_) in enumerate(fields):
            raw = row.get(field, "")
            if raw in {"", "NA", "NaN", ".", "#N/A"}:
                continue
            try:
                value = float(raw)
            except ValueError:
                continue
            if math.isfinite(value):
                values.append([i, raw])
        seen[sample] = values
    return seen


def build_panel(rows, marker_ids, panel, size, summaries, phenotypes, names):
    axis = {}
    dictionary = {}
    tally = Counter()
    for row in rows:
        marker = marker_ids[row["marker"]]
        marker_index = marker[0]
        sid = row["accession_id"]
        fields = (row["source_name"], row["source_group"])
        status = row["identification_status"]
        tally[(marker[1], STATUS[status])] += 1
        code = dictionary.setdefault((status, row["classification"]), len(dictionary))
        sample = axis.setdefault(sid, (fields, [None] * len(marker_ids), [""] * len(marker_ids)))
        if not sid or sample[0] != fields or sample[1][marker_index] is not None:
            raise ValueError(f"Invalid identity, duplicate sample or conflicting metadata: {panel}/{sid}")
        sample[1][marker_index] = code
        sample[2][marker_index] = row["raw_component_calls"]

    if len(axis) != size or any(None in sample[1] for sample in axis.values()):
        raise ValueError(f"Incomplete sample × marker axis: {panel}")
    for (i, marker_id) in marker_ids.values():
        summary = summaries[marker_id, panel]
        def expected_count(column):
            if column == "missing_or_uncovered_n" and "unidentifiable_n" not in summary:
                return tally[marker_id, column] + tally[marker_id, "unidentifiable_n"]
            return tally[marker_id, column]
        if int(summary["roster_n"]) != size or any(
                int(summary[column]) != expected_count(column) for column in set(STATUS.values())
                if column != "unidentifiable_n" or column in summary):
            raise ValueError(f"Matrix calls differ from frozen summary: {panel}/{marker_id}")

    materials, detail = [], []
    for sid, (fields, codes, calls) in axis.items():
        materials.append([sid, fields[0], fields[1], names.get(sid, ""), codes])
        detail.append([sid, calls, phenotypes.get(sid, [])])
    return list(dictionary), materials, detail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--call-run", type=Path, required=True)
    parser.add_argument("--pheno-3k", type=Path, required=True)
    parser.add_argument("--rules", type=Path, required=True)
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    data = base / "local-data"
    manifest = json.loads((args.call_run / "manifest.json").read_text())
    expected = {Path(file["path"]).name: file for file in manifest["outputs"]}
    if "350464 sample-by-marker rows" not in manifest["acceptance"]["Q1"]:
        raise ValueError("Use the verified fixed Core 37 call run.")
    receipts = {}
    marker_ids = {row["marker"]: (i, row["marker_id"]) for i, row in enumerate(
        read_table(data / "core_app_marker_notes.txt", receipts))}
    summaries = {(row["marker_id"], row["panel"]): row for row in read_table(data / "population_status.txt", receipts)}
    rules = list(read_table(args.rules, receipts))
    names, phenotype_sources = metadata(base.parent, args.pheno_3k, receipts)
    target = data / "matrix"
    if target.exists():
        raise FileExistsError(f"Move the previous matrix before rebuilding: {target}")
    with TemporaryDirectory(dir=data, prefix="matrix-stage-") as temp:
        stage = Path(temp) / "matrix"
        stage.mkdir()
        index = {
            "schema": 1, "markerIds": [mid for _, mid in marker_ids.values()],
            "panels": [], "rules": rules, "blockSize": DETAIL_SIZE,
            "version": manifest["run_id"],
            "rules_sha256": sha(args.rules.read_bytes()),
        }
        for panel, slug, size in PANELS:
            source, key, fields = phenotype_sources[panel]
            phenotypes = measured_values(source, key, fields, receipts)
            filename = "per_accession_" + slug + ".txt.gz"
            calls = read_table(args.call_run / filename, receipts, expected[filename])
            dictionary, materials, detail = build_panel(calls, marker_ids, panel, size, summaries, phenotypes,
                                                       names if panel == "6044" else {})
            folder = stage / slug
            folder.mkdir()
            write_gzip(folder / "axis.json.gz", {
                "dictionary": dictionary, "materials": materials, "phenotypes": fields,
            })
            for start in range(0, size, DETAIL_SIZE):
                write_gzip(folder / f"r{start // DETAIL_SIZE}.json.gz", detail[start:start + DETAIL_SIZE])
            index["panels"].append({"id": panel, "slug": slug, "name": panel, "samples": size})
        (stage / "index.json").write_bytes(json_bytes(index))
        checksums = {str(file.relative_to(stage)): sha(file.read_bytes()) for file in sorted(stage.rglob("*")) if file.is_file()}
        (stage / "provenance.json").write_text(json.dumps({
            "call_run": manifest["run_id"], "source_sha256": receipts, "output_sha256": checksums,
            "materials": sum(panel["samples"] for panel in index["panels"]),
            "calls": sum(panel["samples"] for panel in index["panels"]) * len(marker_ids),
        }, ensure_ascii=False, indent=2) + "\n")
        stage.rename(target)
    print(target)


if __name__ == "__main__":
    main()
