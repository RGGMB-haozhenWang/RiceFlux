"""Compute public rice panel evidence for a frozen 5,000-gene catalog."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import sqlite3
import time

import numpy as np

from prepare_release import PANEL_NAMES, digest, json_file
from scan_inputs import load_models, load_panel
from scan_statistics import bh, scan_binary


ASSEMBLY = "IRGSP-1.0/MSU7"
GENE_COUNT = 5000
MINIMUM = 10
BLOCK = 128
ORDINAL_UNITS = {"级", "0/1", "原表单位未注明"}
STATUS_ORDER = (
    "tested", "no_within_group_overlap", "low_count", "zero_residual_variance",
    "unsupported_phenotype_scale", "no_reference_haplotype", "rare_type",
)
REGIONS = {"CDS": 1, "promoter_2kb": 2, "CDS_and_promoter_2kb": 3}
NUMERICS = ("effect", "se", "ci_lower", "ci_upper", "p_value")


def table(out, name, header, rows):
    path = out / (name + ".tsv.gz")
    with path.open("xb") as file, gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0, compresslevel=6) as compressed:
        with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as text:
            writer = csv.writer(text, delimiter="\t", lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)


def load_sources(previous, before):
    receipt_path = before / "analysis/manifest.json"
    accepted = json.loads(receipt_path.read_text())
    legacy = before / "analysis/publication/riceflux.sqlite"
    if digest(legacy) != accepted["publication_sha256"]:
        raise ValueError("Prior panel database failed the receipt hash")
    registry = previous / "local_registry"
    manifest = json.loads((previous / "manifest.json").read_text())
    if manifest["status"] != "verified" or digest(previous / "manifest.json") != accepted["source_manifest_sha256"]:
        raise ValueError("Panel release differs from the admitted prior scan")
    archives = {}
    for key, item in accepted["source_archives"].items():
        path = registry / item["file"]
        if digest(path) != item["sha256"]:
            raise ValueError(f"Panel archive has drifted: {key}")
        archives[key] = path
    if set(archives) != set(PANEL_NAMES):
        raise ValueError("Use all three frozen panel archives")
    return legacy, registry, manifest, archives


def freeze_axis(legacy, models, before, n):
    with sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True) as con:
        typed = {row[0] for row in con.execute("SELECT DISTINCT gene FROM sites WHERE kind IN ('SNP','InDel')")}
    primary = {r["gene_id"] for r in json.loads((before / "plan.json").read_text())["comparisons"]}
    candidates = set(models) & typed
    axis = sorted(candidates, key=lambda key: (key not in primary, not models[key]["prior"], key))[:n]
    if len(axis) != n or len(axis) != len(set(axis)) or not (primary & candidates) <= set(axis):
        raise ValueError("Stable gene axis cannot meet the requested size or drops frozen eligible QTN genes")
    return axis, len(candidates)


def region_for(model, variant):
    if int(str(model["chr"]).lower().removeprefix("chr")) != int(str(variant["chr"]).lower().removeprefix("chr")):
        raise ValueError("Genotype marker chromosome differs from its gene model")
    pos = variant["position"]
    # The start base is the positive-strand VCF anchor; windows use 1-based closed coordinates.
    if any(int(left) <= pos <= int(right) for left, right in model["cds"]):
        return 1
    start, end = int(model["start"]), int(model["end"])
    left, right = (max(1, start-2000), start-1) if model["strand"] == "+" else (end+1, end+2000)
    return 2 if left <= pos <= right else 0


def haplotypes(gt, positions):
    """Ordered literal allele-code vectors in complete homozygotes, with zero vector reference."""
    selected = np.ascontiguousarray(gt[:, positions])
    complete = np.all(selected >= 0, axis=1)
    selected = selected[complete]
    vectors, inverse, counts = np.unique(selected, axis=0, return_inverse=True, return_counts=True)
    states = np.full(gt.shape[0], -1, dtype=np.int32)
    states[complete] = inverse
    ref = np.flatnonzero(np.all(vectors == 0, axis=1))
    return states, vectors, counts, int(ref[0]) if len(ref) else -1


def compact(values):
    return [format(float(x), ".10g") if math.isfinite(float(x)) else "" for x in values]


def write_associations(path, mode, jobs, endpoints, phen, groups, group_count, min_n):
    """The raw numeric results are spooled in local typed arrays and emitted once after BH."""
    shape = (len(jobs), len(endpoints))
    tested_scale = np.asarray([e["unit"] not in ORDINAL_UNITS for e in endpoints], dtype=bool)
    n_valid = int(tested_scale.sum())
    counts = np.zeros((*shape, 3), dtype=np.int32)
    values = np.full((*shape, len(NUMERICS) + 1), np.nan)
    codes = np.full(shape, STATUS_ORDER.index("unsupported_phenotype_scale"), dtype=np.uint8)
    shard_groups = np.asarray(groups)
    if n_valid and jobs and not group_count:
        raise ValueError("Panel lacks a source group axis")
    y = phen[:, tested_scale]
    for start in range(0, len(jobs), BLOCK):
        end = min(start + BLOCK, len(jobs))
        block = jobs[start:end]
        if not n_valid:
            continue
        a = np.column_stack([codes_for_samples == target for _, codes_for_samples, target, _ in block])
        r = np.column_stack([codes_for_samples == control for _, codes_for_samples, _, control in block])
        # A missing reference type is encoded as -1 for description only, never a genotype group.
        for i, (_, _, _, control) in enumerate(block):
            if control == -1:
                r[:, i] = False
        result = scan_binary(r, a, y, shard_groups, minimum=min_n)
        for i, key in enumerate(("target_n", "control_n", "n_groups")):
            counts[start:end, tested_scale, i] = result[key]
        for i, key in enumerate(NUMERICS):
            values[start:end, tested_scale, i] = result[key]
        statuses = result["status"]
        for i, (_, _, _, control) in enumerate(block):
            if control == -1:
                statuses[i, :] = "no_reference_haplotype"
        mapped = np.full(statuses.shape, 255, dtype=np.uint8)
        for i, status in enumerate(STATUS_ORDER):
            mapped[statuses == status] = i
        if (mapped == 255).any():
            raise ValueError(f"Unexpected statistical state: {set(statuses[mapped == 255])}")
        codes[start:end, tested_scale] = mapped
    for env in range(len(endpoints)):
        values[:, env, -1] = bh(values[:, env, -2])
    tested = np.isfinite(values[:, :, -2])
    if not np.array_equal(tested, codes == 0):
        raise ValueError("P value/fit state mismatch")
    if (values[:, :, -1][tested] < values[:, :, -2][tested] - 1e-12).any():
        raise ValueError("BH result smaller than raw p")

    def rows():
        for i, (label, _, _, _) in enumerate(jobs):
            for j, e in enumerate(endpoints):
                state = STATUS_ORDER[codes[i, j]]
                yield (*label, e["environment_id"], state, *counts[i, j], *compact(values[i, j]))

    labels = ("gene_id", "marker_id", "alt_index") if mode == "locus" else ("gene_id", "region", "target_type")
    table(path, mode + "_effects", (*labels, "environment_id", "status", "target_n", "control_n", "n_source_groups",
                                   *NUMERICS, "p_bh"), rows())
    return {"expected_rows": math.prod(shape), "comparisons": len(jobs), "tested": int(tested.sum()),
            "significant_bh_005": int((values[:, :, -1] <= .05).sum()),
            "states": {state: int((codes == i).sum()) for i, state in enumerate(STATUS_ORDER) if (codes == i).any()}}


def build_panel(out, panel, axis, models):
    manifest = panel["manifest"]
    variants, gt, endpoints = panel["variants"], panel["gt"], panel["endpoints"]
    x_by_gene = defaultdict(list)
    reg = []
    loci = []
    frequency = []
    for i, v in enumerate(variants):
        gene = v["gene"]
        screen = region_for(models[gene], v)
        reg.append(screen)
        x_by_gene[gene].append(i)
        codes = gt[:, i]
        if (codes >= len(v["alts"]) + 1).any():
            raise ValueError("Undefined ALT code")
        for j, alt in enumerate(v["alts"], start=1):
            loci.append(((gene, v["marker_id"], j), codes, j, 0))
            frequency.append((gene, v["marker_id"], v["chr"], v["position"], v["kind"],
                              screen, v["ref"], j, alt, len(codes), int((codes == 0).sum()),
                              int((codes == j).sum()), int(((codes > 0) & (codes != j)).sum()),
                              int((codes == -1).sum()), int((codes == -2).sum())))
    table(out, "locus_reference", ("gene_id", "marker_id", "chr", "position", "kind", "region_code",
                                    "ref", "alt_index", "alt", "roster_n", "ref_homozygotes",
                                    "alt_homozygotes", "other_alt_homozygotes", "missing", "heterozygous"), frequency)

    coverage, haps, definitions, region_counts = [], [], [], []
    for gene in axis:
        eligible = x_by_gene.get(gene, [])
        coverage.append((gene, len(eligible), len(endpoints),
                         "no_sites_in_panel" if not eligible else
                         "no_paired_phenotype_endpoints" if not endpoints else "site_and_endpoint_inventory"))
        seen_regions = {}
        for label, reg_code in REGIONS.items():
            chosen = [i for i in eligible if reg[i] & reg_code]
            if not chosen:
                region_counts.append((gene, label, 0, len(gt), 0, 0, 0, "no_region_sites", ""))
                continue
            chosen.sort(key=lambda i: (variants[i]["position"], variants[i]["marker_id"]))
            key = tuple(chosen)
            if key in seen_regions:
                canonical, classified, n_types, ref_n = seen_regions[key]
                region_counts.append((gene, label, len(chosen), len(gt), classified, n_types, ref_n,
                                      "same_definition", canonical))
                continue
            state, vectors, counts, reference = haplotypes(gt, chosen)
            classified = int((state >= 0).sum())
            ref_n = int(counts[reference]) if reference >= 0 else 0
            seen_regions[key] = (label, classified, len(vectors), ref_n)
            ordered = "|".join(variants[i]["marker_id"] for i in chosen)
            for code, (row, count) in enumerate(zip(vectors, counts, strict=True)):
                condition = ("reference" if code == reference else "rare_type" if count < MINIMUM
                             else "no_reference_haplotype" if reference < 0 else "candidate")
                definitions.append((gene, label, code, ordered, ",".join(map(str, row)), count, condition))
                if condition == "candidate":
                    haps.append(((gene, label, code), state, code, reference))
            region_counts.append((gene, label, len(chosen), len(gt), classified, len(vectors), ref_n,
                                  "classified" if reference >= 0 else "no_reference_haplotype", ""))
    table(out, "genes", ("gene_id", "registered_sites", "endpoints", "status"), coverage)
    table(out, "haplotype_coverage", ("gene_id", "region", "sites", "roster_n", "complete_homozygous_n",
                                       "observed_types", "reference_n", "status", "computed_region"), region_counts)
    table(out, "haplotype_definitions", ("gene_id", "region", "type", "ordered_markers", "ordered_allele_indices",
                                          "n", "status"), definitions)
    keys = ("environment_id", "trait_id", "trait_name", "assay", "site", "year", "unit")
    table(out, "endpoints", (*keys, "association_scale_supported"),
          ((*[e[key] for key in keys], int(e["unit"] not in ORDINAL_UNITS)) for e in endpoints))
    groups = panel["groups"]
    group_count = len(np.unique(groups))
    y = panel["y"]
    summary = {"name": PANEL_NAMES[manifest["id"]], "version": manifest["version"],
               "roster": len(gt), "endpoints": len(endpoints), "genes_with_sites": len(x_by_gene),
               "variants": len(variants), "genes": len(coverage), "gene_region_rows": len(region_counts),
               "observed_haplotype_types": len(definitions)}
    summary["loci"] = write_associations(out, "locus", loci, endpoints, y, groups, group_count, MINIMUM)
    summary["haplotypes"] = write_associations(out, "haplotype", haps, endpoints, y, groups, group_count, MINIMUM)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pilot-size", type=int, help="Restrict the run to a method smoke test")
    args = parser.parse_args()
    start = time.monotonic()
    old_db, registry, source_manifest, archives = load_sources(args.source, args.previous)
    models, lookup = load_models(registry, source_manifest)
    count = args.pilot_size or GENE_COUNT
    if not 1 <= count <= GENE_COUNT:
        raise ValueError("Unexpected gene count")
    axis, pool = freeze_axis(old_db, models, args.previous, count)
    free = shutil.disk_usage(args.out.parent).free
    if free < 20 * 1024**3:
        raise ValueError("Insufficient filesystem reserve for a new run")
    args.out.mkdir()
    json_file(args.out / "scan_contract.json", {
        "assembly": ASSEMBLY, "gene_ids_n": count, "phenotype_scale_exclusions": sorted(ORDINAL_UNITS),
        "reference_windows": {"promoter": "strand-aware upstream 2000 bp", "coding": "CDS intervals"},
        "locus_contrasts": "all literal ALT homozygotes versus reference homozygotes",
        "haplotype_contrasts": "distinct complete homozygous observed vectors with roster count >=10 versus reference vector",
        "min_paired_per_group": MINIMUM, "groups": "published source group intercepts", "two_sided": True,
        "multiple_testing": "BH per panel, endpoint and locus/haplotype family",
        "panel_archive_sha256": {key: digest(path) for key, path in archives.items()},
        "resident_free_bytes_start": free,
    })
    table(args.out, "gene_reference", ("gene_id", "name", "rap", "chr", "gene_start", "gene_end", "strand",
                                         "cds_intervals", "declared_prior"),
          ((key, m["name"], m["rap"], m["chr"], m["start"], m["end"], m["strand"],
            ",".join(f"{a}-{b}" for a, b in m["cds"]), int(m["prior"]))
           for key in axis for m in [models[key]]))
    for name in ("population_effects", "contrast_coverage", "definition_transfer"):
        previous = args.previous / f"analysis/tables/{name}.txt"
        with (args.out / f"previous_{name}.tsv.gz").open("xb") as out:
            with gzip.GzipFile(fileobj=out, filename="", mode="wb", mtime=0) as stream:
                with previous.open("rb") as src:
                    shutil.copyfileobj(src, stream)
    results = {}
    for panel_id in PANEL_NAMES:
        folder = args.out / panel_id
        folder.mkdir()
        print(f"Loading {PANEL_NAMES[panel_id]}", flush=True)
        panel = load_panel(archives[panel_id], lookup, set(axis))
        if panel["manifest"]["id"] != panel_id:
            raise ValueError("Panel archive identity mismatch")
        results[panel_id] = build_panel(folder, panel, axis, models)
        print(json.dumps(results[panel_id], ensure_ascii=False), flush=True)
        del panel
    manifest = dict(status="pilot" if args.pilot_size else "complete",
                    assembly=ASSEMBLY, gene_count=len(axis), mapped_typed_candidate_count=pool,
                    selection="Prior comparison and declared-prior genes before stable-ID order among mapped sequence-site genes",
                    endpoints="Version-specific numeric endpoints, categorical and undescribed scales retained as unsupported",
                    estimator="Within original source groups OLS common effect of homozygous ALT or observed haplotype vs REF",
                    tests="Two-sided Student t; BH within panel x endpoint x locus or haplotype analysis",
                    minimum_paired_per_type=MINIMUM, region_definitions=list(REGIONS),
                    reference_source_sha256=digest(args.source / "manifest.json"),
                    panel_archive_sha256={key: digest(path) for key, path in archives.items()},
                    code_sha256={name: digest(Path(__file__).with_name(name)) for name in
                                 ("scan_public_5000.py", "scan_inputs.py", "scan_statistics.py")},
                    panels=results, seconds=round(time.monotonic()-start,3),
                    sha256={str(path.relative_to(args.out)): digest(path) for path in sorted(args.out.rglob("*.tsv.gz"))})
    json_file(args.out / "scan_manifest.json", manifest)


if __name__ == "__main__":
    main()
