"""Build a private RiceFlux SQLite publication from verified public panel inputs."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import shutil
import sqlite3
import time
from zipfile import ZipFile


PANEL_NAMES = {
    "rice6044": "RiceAtlas",
    "ricenavi404": "RiceNavi",
    "rice3k": "3K Rice Genomes",
}
CLASSES = ("target", "control", "other_homozygous", "heterozygous", "missing", "unresolved_definition")
MISSING = ("", ".", "NA")
SCHEMA = """
CREATE TABLE panels(id TEXT PRIMARY KEY, name TEXT UNIQUE, version TEXT, samples INTEGER, variants INTEGER, endpoints INTEGER);
CREATE TABLE genes(id TEXT PRIMARY KEY, name TEXT, rap TEXT, aliases TEXT);
CREATE TABLE sites(gene TEXT REFERENCES genes(id), panel TEXT REFERENCES panels(name), marker_id TEXT, chr TEXT,
                   position INTEGER, ref TEXT, alt TEXT, kind TEXT, PRIMARY KEY(panel, marker_id));
CREATE INDEX sites_gene ON sites(gene, panel);
CREATE TABLE effects(gene TEXT REFERENCES genes(id), panel TEXT REFERENCES panels(name), contrast_id TEXT,
                     trait_name TEXT, source_group TEXT, site TEXT, year TEXT, unit TEXT,
                     target_n INTEGER, control_n INTEGER, delta REAL, ci95_lower REAL, ci95_upper REAL, p_holm REAL,
                     assessment TEXT, reason TEXT, record_json TEXT);
CREATE INDEX effects_gene ON effects(gene, panel);
CREATE TABLE coverage(gene TEXT REFERENCES genes(id), panel TEXT REFERENCES panels(name), status TEXT, reason TEXT,
                      PRIMARY KEY(gene, panel));
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def data_rows(content):
    return csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter="\t")


def json_file(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def checked(content, expected, label):
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"Hash mismatch: {label}")
    return content


def gene_catalog(registry, reference_hash):
    plain = checked((registry / "reference.json.gz").read_bytes(), reference_hash, "reference")
    genes = {}
    identifiers = defaultdict(set)
    for row in json.loads(gzip.decompress(plain))["genes"]:
        key, meta = row["id"], row.get("catalog") or {}
        genes[key] = [row["name"], meta.get("rap") or "", set(meta.get("aliases") or [])]
        for alias in (key, meta.get("msu"), meta.get("rap")):
            if alias:
                identifiers[alias].add(key)
    folder = registry / "cloned_catalog"
    catalog = json.loads((folder / "manifest.json").read_text())
    data = gzip.decompress((folder / "genes.tsv.gz").read_bytes())
    for row in data_rows(checked(data, catalog["sha256"], "cloned catalog")):
        key = row["gene_id"]
        record = genes.setdefault(key, [row["name"], row["rap"], set()])
        record[2].update(filter(None, row["aliases"].split(";")))
        for alias in (key, row["msu"], row["rap"]):
            if alias:
                identifiers[alias].add(key)
    if len(genes) != catalog["counts"]["catalog_total"]:
        raise ValueError("Gene catalog count mismatch")
    lookup = {alias: next(iter(keys)) for alias, keys in identifiers.items() if len(keys) == 1}
    # A declared catalog primary key keeps its identity even if another row lists it as an alias.
    lookup.update({key: key for key in genes})
    for alias, key in lookup.items():
        genes[key][2].add(alias)
    return genes, lookup


def site_key(chrom, pos, ref, kind):
    return f"MSU7:Chr{int(chrom.lower().removeprefix('chr')):02d}:{int(pos)}:{ref}:{kind}"


def parse_alleles(call, alleles):
    if call in MISSING:
        return None, None
    pair = call.replace("|", "/").split("/")
    if len(pair) != 2:
        raise ValueError(f"Invalid diploid call: {call}")
    states = tuple(None if state in MISSING else alleles[int(state)] if state.isdecimal() else state for state in pair)
    if any(state is not None and state not in alleles for state in states):
        raise ValueError(f"Undeclared allele: {call}")
    return states


def panel_table(archive, manifest, role):
    filename = manifest["files"][role]
    data = archive.read(filename)
    data = gzip.decompress(data) if filename.endswith(".gz") else data
    return data_rows(checked(data, manifest["sha256"][role], role))


def genotype_rows(archive, manifest, variants, needed, sample_ids):
    filename = manifest["files"]["genotypes"]
    hashed = hashlib.sha256()
    result = {}
    with archive.open(filename) as member:
        stream = gzip.GzipFile(fileobj=member) if filename.endswith(".gz") else member
        raw = stream.readline()
        hashed.update(raw)
        header = raw.rstrip(b"\r\n").decode().split("\t")
        if header[0] != "sample_id" or len(header) != len(variants) + 1 or set(header[1:]) != set(variants):
            raise ValueError("Genotype marker axis differs from declared variants")
        indices = [(index, marker) for index, marker in enumerate(header[1:], 1) if marker in needed]
        for raw in stream:
            hashed.update(raw)
            fields = raw.rstrip(b"\r\n").split(b"\t")
            sample = fields[0].decode()
            if len(fields) != len(header) or sample in result or sample not in sample_ids:
                raise ValueError("Genotype sample axis differs from declared roster")
            result[sample] = {marker: parse_alleles(fields[index].decode(), variants[marker]["alleles"])
                              for index, marker in indices}
    if hashed.hexdigest() != manifest["sha256"]["genotypes"] or set(result) != set(sample_ids):
        raise ValueError("Genotype table hash or sample coverage mismatch")
    return result


def open_panel(path, lookup, genes, plan, trait_registry):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        panel = manifest["id"]
        if manifest["assembly"] != "IRGSP-1.0/MSU7" or panel not in PANEL_NAMES:
            raise ValueError(f"Unsupported panel or reference: {panel}")
        variants, sites, by_site = {}, [], {}
        for row in panel_table(archive, manifest, "variants"):
            marker, raw_gene = row["marker_id"], row["gene_id"]
            gene = lookup.get(raw_gene, raw_gene)
            genes.setdefault(gene, [gene, "", {raw_gene}])
            reference = row["ref"]
            alleles = [reference, *(allele for allele in row["alt"].split(",") if allele not in MISSING)]
            kind = "SNP" if all(len(a) == 1 for a in alleles) else "InDel"
            key = site_key(row["chr"], row["position"], reference, kind)
            if marker in variants or key in by_site:
                raise ValueError("Duplicate panel site or marker")
            variants[marker] = {**row, "gene": gene, "alleles": alleles}
            by_site[key] = marker
            sites.append((gene, PANEL_NAMES[panel], marker, row["chr"], int(row["position"]), reference, row["alt"], kind))
        samples = list(panel_table(archive, manifest, "samples"))
        sample_ids = {row["sample_id"] for row in samples}
        endpoints = list(panel_table(archive, manifest, "environments"))
        for endpoint in endpoints:
            trait, assay, unit = (endpoint[key] for key in ("trait_id", "assay", "unit"))
            registered = trait_registry.get((trait, assay, unit), {})
            endpoint["method_id"] = endpoint.get("method_id") or registered.get("method_id") or f"RF:method:{trait}:{assay}"
            endpoint["scale_id"] = endpoint.get("scale_id") or registered.get("scale_id") or f"RF:scale:{unit}"
        expected = manifest["counts"]
        if len(sample_ids) != len(samples) or (len(samples), len(variants), len(endpoints)) != (
            expected["samples"], expected["variants"], expected["environments"]
        ) or len({row["environment_id"] for row in endpoints}) != len(endpoints):
            raise ValueError("Duplicate identity or unexpected panel counts")
        rows = list(panel_table(archive, manifest, "phenotypes"))
        phenotypes = {row["sample_id"]: row for row in rows}
        if len(phenotypes) != len(rows) or not set(phenotypes) <= sample_ids:
            raise ValueError("Phenotype rows have duplicate or unknown sample IDs")
        if "pav_summary" in manifest["files"]:
            for (raw_gene, marker) in sorted({(row["gene_id"], row["pav_id"])
                                               for row in panel_table(archive, manifest, "pav_summary")
                                               if row["gene_id"]}):
                gene = lookup.get(raw_gene, raw_gene)
                genes.setdefault(gene, [gene, "", {raw_gene}])
                sites.append((gene, PANEL_NAMES[panel], marker, None, None, None, None, "gene_PAV_summary"))
        needed = {
            by_site[key] for rule in plan["comparisons"] for key, *_ in contrast_components(rule)
            if key in by_site
        }
        genotypes = genotype_rows(archive, manifest, variants, needed, sample_ids)
    return manifest, sites, samples, by_site, variants, endpoints, phenotypes, genotypes


def contrast_components(rule):
    sides = []
    for name in ("target", "control"):
        components = {}
        for component in rule[name]["components"]:
            ref, state = component["ref"], component["state"]
            kind = component.get("kind") or ("SNP" if len(ref) == len(state) == 1 else "InDel")
            # The counterpart may carry the reference at a one-base anchored InDel.
            key = (int(component["pos"]), ref)
            if key in components:
                raise ValueError(f"Duplicate contrast component: {rule['id']}")
            components[key] = state, kind
        sides.append(components)
    target, control = sides
    if not target or target.keys() != control.keys() or all(target[key][0] == control[key][0] for key in target):
        raise ValueError(f"Incompatible or identical contrasts: {rule['id']}")
    for (pos, ref), (a, target_kind) in target.items():
        b, control_kind = control[pos, ref]
        kind = "InDel" if "InDel" in (target_kind, control_kind) else "SNP"
        yield site_key(rule["chrom"], pos, ref, kind), a, b


def classify(calls, links):
    if any(link["status"] != "matched" for link in links):
        return "unresolved_definition"
    pairs = [calls[link["input_marker_id"]] for link in links]
    if any(None in pair for pair in pairs):
        return "missing"
    if any(a != b for a, b in pairs):
        return "heterozygous"
    for role in ("target", "control"):
        if all(a == link[role] for (a, _), link in zip(pairs, links, strict=True)):
            return role
    return "other_homozygous"


def analysis_inputs(panel_data, plan, lookup):
    manifest, _, samples, by_site, variants, endpoints, phenotypes, genotypes = panel_data
    panel, evidence = manifest["id"], manifest["genotype_evidence"]
    contrasts = []
    for rule in plan["comparisons"]:
        gene = lookup.get(rule["gene_id"], rule["gene_id"])
        links = []
        for key, a, b in contrast_components(rule):
            marker = by_site.get(key)
            row = variants.get(marker)
            status = "matched"
            if row is None:
                status = "site_absent"
            elif row["gene"] != gene:
                status = "gene_identity_mismatch"
            elif a not in row["alleles"] or b not in row["alleles"]:
                status = "required_allele_unrepresented"
            elif evidence not in {"G_chip", "G_direct"}:
                status = "genotype_evidence_not_eligible"
            links.append({
                "site_key": key, "target": a, "control": b, "status": status,
                "available_alleles": row["alleles"] if row else [], "input_marker_id": marker,
                "genotype_evidence": evidence if row else None,
                **{k: row.get(k) or None if row else None for k in ("source_id", "source_record_id", "reference_check")},
            })
        grouped = defaultdict(list)
        for sample in samples:
            sample_id = sample["sample_id"]
            grouped[sample["source_group"] or "NA"].append((sample_id, classify(genotypes[sample_id], links)))
        relevant = [row for row in endpoints if row["trait_id"] == rule["trait_id"]
                    and row["unit"] in plan["units"][rule["trait_id"]]]
        scopes = []
        for group, members in grouped.items():
            counts = Counter(call for _, call in members)
            measured = []
            for endpoint in relevant:
                key = endpoint["environment_id"]
                observed = dict(endpoint, all_observed=0, target_values=[], control_values=[])
                for sample, call in members:
                    raw = phenotypes.get(sample, {}).get(key, "")
                    if raw in MISSING:
                        continue
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError(f"Invalid phenotype value: {key}")
                    observed["all_observed"] += 1
                    if call in ("target", "control"):
                        observed[f"{call}_values"].append([sample, value])
                measured.append(observed)
            scopes.append({"source_group": group, "counts": {"roster": len(members), **{c: counts[c] for c in CLASSES}},
                           "endpoints": measured})
        payload = {key: rule[key] for key in ("gene_name", "doi", "trait_id", "goal", "basis")}
        for role in ("target", "control"):
            payload[f"{role}_label"] = rule[role]["label"]
            payload[f"{role}_definition"] = rule[role].get("definition_id") or "rf:exact:" + "+".join(
                f"{link['site_key']}={link[role]}" for link in sorted(links, key=lambda x: int(x["site_key"].split(":")[2]))
            )
        contrasts.append(dict(payload, dataset_id=panel, contrast_id=rule["id"], gene_id=gene,
                              site_status=links, scopes=scopes))
    identity = {"dataset_id": panel, "version": manifest["version"], "supplement_version": None, "assembly": manifest["assembly"]}
    return {"schema": "RiceFlux panel analysis input 1.0", "plan": plan,
            "datasets": [{"panel": identity, "contrasts": contrasts}]}


def evaluate(evaluator, plan_path, inputs, output):
    spec = importlib.util.spec_from_file_location("riceflux_evaluator", evaluator)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply_holm = module.apply_holm
    summarize = module.context_summary

    def with_unsigned_comparisons(rows, alpha):
        families = apply_holm(rows, alpha)
        for row in rows:
            if row["goal"] == "unspecified" and "p_holm" in row and row["p_holm"] <= alpha:
                row.update(assessment="association", control_assessment="association", reason="holm_significant_no_direction_prespecified")
        return families

    def summarize_with_unsigned(panel, contrast, effects):
        summary = summarize(panel, contrast, effects)
        significant = sum(row["assessment"] == "association" for row in effects)
        summary["association_scopes"] = significant
        if significant:
            summary["tested_scopes"] += significant
            summary["direction_summary"] = "significant_association_no_direction_prespecified"
            summary["evidence_level"] = "contextual_phenotype_association"
        return summary

    module.apply_holm = with_unsigned_comparisons
    module.context_summary = summarize_with_unsigned
    module.SUMMARY_COLS += ("association_scopes",)
    module.evaluate(inputs, output, plan_path)


def fill_database(db, tables, panels, genes, sites):
    by_gene = Counter((row[0], row[1]) for row in sites)
    effects = []
    statuses = defaultdict(set)
    with (tables / "population_effects.txt").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            panel = PANEL_NAMES[row["dataset_id"]]
            gene = row["gene_id"]
            statuses[gene, panel].add(row["assessment"])
            # Preserve the source experiment and method without publishing storage locators.
            report = {k: v for k, v in row.items() if not str(v).startswith(("/Volumes/", "/Users/", "file://"))}
            labels = [row[key] for key in ("contrast_id", "trait_name", "source_group", "site", "year", "unit")]
            values = [int(row[key]) if row[key] else None for key in ("target_n", "control_n")]
            values.extend(float(row[key]) if row[key] else None for key in ("delta", "ci95_lower", "ci95_upper", "p_holm"))
            effects.append((gene, panel, *labels, *values, row["assessment"], row["reason"], json.dumps(report, ensure_ascii=False)))
    panel_rows = [
        (m["id"], PANEL_NAMES[m["id"]], m["version"], *(m["counts"][k] for k in ("samples", "variants", "environments")))
        for m in panels
    ]
    with sqlite3.connect(db) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO panels VALUES(?,?,?,?,?,?)", panel_rows)
        con.executemany("INSERT INTO genes VALUES(?,?,?,?)", [
            (key, name, rap, ";".join(sorted(aliases))) for key, (name, rap, aliases) in sorted(genes.items())
        ])
        con.executemany("INSERT INTO sites VALUES(?,?,?,?,?,?,?,?)", sites)
        con.executemany("INSERT INTO effects VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", effects)
        for gene in genes:
            for _, panel, _, _, _, endpoints in panel_rows:
                seen = statuses[gene, panel]
                if seen - {"not_estimable"}:
                    status = "has_association_results"
                elif seen:
                    status = "not_estimable"
                elif not by_gene[gene, panel]:
                    status = "site_unavailable"
                elif not endpoints:
                    status = "no_compatible_phenotypes"
                else:
                    status = "no_frozen_contrast"
                con.execute("INSERT INTO coverage VALUES(?,?,?,?)", (gene, panel, status, status))
        if con.execute("PRAGMA integrity_check").fetchone() != ("ok",) or con.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Invalid SQLite publication")
    return {"genes": len(genes), "site_rows": len(sites), "effect_rows": len(effects),
            "coverage_rows": len(genes) * len(panels)}


def main():
    started = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Verified 12-03 panel evidence run")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--evaluator", type=Path, required=True, help="Existing evaluate-panel-evidence.py")
    parser.add_argument("--out", type=Path, required=True, help="New run directory, which must not exist")
    args = parser.parse_args()
    release = json.loads((args.source / "manifest.json").read_text())
    plan = json.loads(args.plan.read_text())
    registry = args.source / "local_registry"
    traits_file = args.evaluator.resolve().parent.parent / "public/formats/traits.tsv"
    trait_registry = {}
    for row in data_rows(traits_file.read_bytes()):
        trait_registry.setdefault((row["trait_id"], row["method_label"], row["unit"]), row)
    expected = set(PANEL_NAMES)
    if release["status"] != "verified" or set(plan["panels"]) != expected or len(plan["panels"]) != len(expected):
        raise ValueError("Use the verified RiceFlux panel source and a plan declaring all three panels")
    archives = {key: args.source / item["portable_archive"] for key, item in release["datasets"].items()}
    archives["ricenavi404"] = registry / "ricenavi-v1.zip"
    for key, path in archives.items():
        if key != "ricenavi404" and digest(path) != release["sha256"][str(path.relative_to(args.source))]:
            raise ValueError(f"Verified source archive has drifted: {key}")
    genes, lookup = gene_catalog(registry, release["reference_sha256"])
    for rule in plan["comparisons"]:
        if lookup.get(rule["gene_id"]) is None:
            raise ValueError(f"Contrast has no stable gene in the catalog: {rule['id']}")
    free_before = shutil.disk_usage(args.out.parent).free
    estimated_output = 1024**3
    free_required = max(20 * 1024**3, 2 * estimated_output)
    if free_before < free_required:
        raise ValueError("Insufficient free space for analysis and temporary output")
    args.out.mkdir()
    inputs, sites, panels = [], [], []
    for key in PANEL_NAMES:
        panel_data = open_panel(archives[key], lookup, genes, plan, trait_registry)
        manifest, panel_sites, *_ = panel_data
        if manifest["id"] != key:
            raise ValueError(f"Unexpected panel archive: {key}")
        sites.extend(panel_sites)
        panels.append(manifest)
        path = args.out / f"{key}_analysis_input.json"
        json_file(path, analysis_inputs(panel_data, plan, lookup))
        inputs.append(path)
    tables = args.out / "tables"
    evaluate(args.evaluator, args.plan, inputs, tables)
    publication = args.out / "publication"
    publication.mkdir()
    database = publication / "riceflux.sqlite.partial"
    counts = fill_database(database, tables, panels, genes, sites)
    final = publication / "riceflux.sqlite"
    database.rename(final)
    manifest = {
        "scope": "All admitted, explicitly defined contrasts against the three staged panel versions",
        "plan_sha256": digest(args.plan), "source_manifest_sha256": digest(args.source / "manifest.json"),
        "source_archives": {key: {"file": path.name, "sha256": digest(path)} for key, path in archives.items()},
        "code_sha256": {path.name: digest(path) for path in (Path(__file__), args.evaluator)},
        "trait_registry_sha256": digest(traits_file),
        "analysis_receipt_sha256": digest(tables / "analysis_receipt.json"), "publication_sha256": digest(final),
        "publication_bytes": final.stat().st_size,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "storage": {"estimated_peak_bytes": estimated_output, "required_free_bytes": free_required,
                    "available_before_run_bytes": free_before, "available_after_run_bytes": shutil.disk_usage(args.out).free},
        "counts": counts,
    }
    json_file(args.out / "manifest.json", manifest)
    print(json.dumps(manifest["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
