"""Install the independently verified core_app tables for local preview."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

REGION_FILES = {
    "core_app_marker_notes.txt": 37,
    "core_app_vcf_regions.txt": 269,
    "core_app_known_events.txt": 47,
    "core_app_disease_candidates.txt": 10,
    "core_app_disease_marker_anchors.txt": 6,
}
POPULATION_FILES = {"population_status.txt": 111, "phenotype_stats.txt": 89}


def verified_file(path, expected, count):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) != expected["bytes"] or digest != expected["sha256"]:
        raise ValueError(f"Size or SHA256 mismatch: {path}")
    rows = list(csv.DictReader(raw.decode("utf-8").splitlines(), delimiter="\t"))
    if len(rows) != count:
        raise ValueError(f"Expected {count} data rows: {path}")
    return raw, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region-run", type=Path, required=True)
    parser.add_argument("--core-run", type=Path, required=True)
    args = parser.parse_args()
    region_run = args.region_run.resolve(strict=True)
    core_run = args.core_run.resolve(strict=True)
    receipt = json.loads((region_run / "verification.json").read_text())
    if receipt["status"] != "PASS" or receipt["queryable_msu7_markers"] != 37:
        raise ValueError("Use the verified region run with default searches for all 37 marker labels.")
    review = json.loads((core_run / "validation/region_review_manifest.json").read_text())
    version = review["gene_set_version"]
    summaries = core_run / "input/gene_sets/core_app" / version
    inputs = {}
    for name, count in REGION_FILES.items():
        inputs[name] = verified_file(region_run / name, receipt["files"][name], count)
    for name, count in POPULATION_FILES.items():
        source = summaries / name
        inputs[name] = verified_file(source, review["paths"][str(source)], count)
    base = Path(__file__).resolve().parent
    target = base / "local-data"
    provenance = {
        "gene_set_version": version,
        "region_run": region_run.name,
        "core_run": core_run.name,
        "queryable_msu7_markers": receipt["queryable_msu7_markers"],
        "file_sha256": {name: digest for name, (_, digest) in inputs.items()},
    }
    if target.exists():
        identical = all((target / name).is_file() and (target / name).read_bytes() == raw
                        for name, (raw, _) in inputs.items())
        if identical and json.loads((target / "bundle.json").read_text()) == provenance:
            print(f"Verified existing bundle: {target}")
            return
        raise FileExistsError(f"Move the existing data directory before upgrading: {target}")
    with TemporaryDirectory(dir=base, prefix=".local-data-") as workspace:
        stage = Path(workspace) / "bundle"
        stage.mkdir()
        for name, (raw, _) in inputs.items():
            (stage / name).write_bytes(raw)
        (stage / "bundle.json").write_text(json.dumps(provenance, indent=2) + "\n")
        stage.rename(target)
    print(f"Ready: {target}")


if __name__ == "__main__":
    main()
