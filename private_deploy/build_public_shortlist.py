"""Create a compact public shortlist without refitting or recalculating BH.

Only a complete 5,000-gene scan is accepted. The source-reviewed event table
classifies documented gene priors; it does not validate any scanned allele.
"""

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import sys

from scan_reader import MODES, PANELS, ScanReader, digest


GENE_COUNT = 5000
DOI = re.compile(r"10\.\d{4,9}/\S+")
REGIONS = {0: "other_gene_region", 1: "CDS", 2: "promoter_2kb", 3: "CDS_and_promoter_2kb"}
SIGNAL_COLUMNS = (
    "gene_id panel mode trait_id trait_name environment_id site year unit marker_id ref alt "
    "region target_type target_n control_n effect ci_lower ci_upper p_value p_bh function_status chr position"
).split()
SCHEMA = """
CREATE TABLE scan_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE gene_reference(
 gene_id TEXT PRIMARY KEY, name TEXT, rap TEXT, chr TEXT, gene_start INTEGER,
 gene_end INTEGER, strand TEXT, function_status TEXT, function_source TEXT);
CREATE TABLE gene_coverage(
 gene_id TEXT, panel TEXT, registered_sites INTEGER, eligible_sites INTEGER,
 endpoints INTEGER, tested INTEGER, significant INTEGER, featured INTEGER, status TEXT,
 PRIMARY KEY(gene_id,panel));
CREATE TABLE signals(
 gene_id TEXT, panel TEXT, mode TEXT, trait_id TEXT, trait_name TEXT,
 environment_id TEXT, site TEXT, year TEXT, unit TEXT, marker_id TEXT, ref TEXT,
 alt TEXT, region TEXT, target_type TEXT, target_n INTEGER, control_n INTEGER,
 effect REAL, ci_lower REAL, ci_upper REAL, p_value REAL, p_bh REAL,
 function_status TEXT, chr TEXT, position INTEGER);
CREATE INDEX signals_gene_panel ON signals(gene_id,panel,mode);
"""


def regular_file(path):
    path = Path(path).resolve(strict=True)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0):
        raise ValueError("Input must be a resident regular file")
    return path


def documented_priors(path, gene_ids):
    sources = defaultdict(set)
    with path.open(encoding="utf-8", newline="") as source:
        rows = csv.DictReader(source, delimiter="\t")
        if not {"msu_id", "rap_id", "event_definition", "doi"} <= set(rows.fieldnames or []):
            raise ValueError("Direction table lacks stable IDs, event definitions or DOI")
        for row in rows:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Malformed direction row")
            doi = row["doi"].strip()
            if not row["event_definition"].strip() or not DOI.fullmatch(doi):
                continue
            for stable_id in {row["msu_id"].strip(), row["rap_id"].strip()} & gene_ids:
                sources[stable_id].add(doi)
    return {gene: "; ".join(sorted(dois)[:3]) for gene, dois in sources.items()}


def unique_rows(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in result:
            raise ValueError("Duplicate input join key")
        result[key] = row
    return result


def finite(row, field):
    value = float(row[field])
    if not math.isfinite(value):
        raise ValueError("Nonfinite tested statistic")
    return value


def candidate(row, mode, loci, haps, references, endpoints, panel, function_status):
    endpoint = endpoints.get((row["environment_id"],))
    if endpoint is None:
        raise ValueError("Effect endpoint is not registered")
    target_n, control_n = int(row["target_n"]), int(row["control_n"])
    p, q = finite(row, "p_value"), finite(row, "p_bh")
    effect, low, high = (finite(row, field) for field in ("effect", "ci_lower", "ci_upper"))
    if not 0 <= p <= 1 or not 0 <= q <= 1 or low > high:
        raise ValueError("Invalid tested probability or interval")
    if min(target_n, control_n) < 10:
        raise ValueError("Tested source row violates the unchanged original minimum of 10")
    if q > .05 or min(target_n, control_n) < 5:
        return None
    gene = row["gene_id"]
    result = {key: "" for key in SIGNAL_COLUMNS}
    result.update({key: endpoint[key] for key in
                   ("trait_id", "trait_name", "environment_id", "site", "year", "unit")})
    result.update(gene_id=gene, panel=panel, mode=mode, target_n=target_n, control_n=control_n,
                  effect=effect, ci_lower=low, ci_upper=high, p_value=p, p_bh=q,
                  function_status=function_status, position=None)
    if mode == "locus_effects":
        locus = loci.get((gene, row["marker_id"], row["alt_index"]))
        if locus is None:
            raise ValueError("Effect locus is not registered")
        if min(int(locus["ref_homozygotes"]), int(locus["alt_homozygotes"])) < 5:
            return None
        result.update(marker_id=row["marker_id"], ref=locus["ref"], alt=locus["alt"],
                      target_type=row["alt_index"], region=REGIONS[int(locus["region_code"])],
                      chr=locus["chr"], position=int(locus["position"]))
    else:
        target = haps.get((gene, row["region"], row["target_type"]))
        # The source explicitly labels the reference, which need not be type 0.
        control = references.get((gene, row["region"]))
        if control is None or target is None:
            raise ValueError("Haplotype target or unique reference definition is absent")
        if min(int(target["n"]), int(control["n"])) < 5:
            return None
        result.update(region=row["region"], target_type=row["target_type"])
    return result


def rank(row):
    return (row["p_bh"], row["p_value"], -min(row["target_n"], row["control_n"]),
            *(str(row[key]) for key in ("mode", "trait_id", "environment_id", "marker_id",
                                       "region", "target_type")))


def build(scan, directions, out):
    reader = ScanReader(scan)
    if reader.manifest["status"] != "complete" or reader.manifest["gene_count"] != GENE_COUNT:
        raise ValueError("A complete 5000-gene source scan is required")
    reader.overview()  # Verify the entire bound output inventory, including unselected tables.
    directions = regular_file(directions)
    direction_hash = digest(directions)
    genes = unique_rows(reader._rows("gene_reference"), ("gene_id",))
    if len(genes) != GENE_COUNT:
        raise ValueError("Source reference axis does not contain 5000 unique genes")
    gene_ids = {key[0] for key in genes}
    priors = documented_priors(directions, gene_ids)
    out = Path(out).absolute()
    parent = out.parent.resolve(strict=True)
    out = parent / out.name
    if out.is_relative_to(reader.root):
        raise ValueError("Output must be outside the frozen scan directory")
    out.mkdir()  # Exclusive new directory; never replace an existing release.
    partial = out / "riceflux_public.sqlite.partial"
    database = sqlite3.connect(partial)
    try:
        database.executescript(SCHEMA)
        database.executemany("INSERT INTO gene_reference VALUES(?,?,?,?,?,?,?,?,?)", (
            (gene, row["name"], row["rap"], row["chr"], int(row["gene_start"]), int(row["gene_end"]),
             row["strand"], "documented_prior" if gene in priors else "function_pending", priors.get(gene, ""))
            for (gene,), row in genes.items()))
        totals, reversals = {}, {}
        for panel in PANELS:
            coverage = unique_rows(reader._rows("genes", panel), ("gene_id",))
            if set(coverage) != set(genes):
                raise ValueError("Panel coverage differs from the complete gene axis")
            endpoints = unique_rows(reader._rows("endpoints", panel), ("environment_id",))
            loci = unique_rows(reader._rows("locus_reference", panel), ("gene_id", "marker_id", "alt_index"))
            haps = unique_rows(reader._rows("haplotype_definitions", panel), ("gene_id", "region", "type"))
            references = {}
            for key, row in haps.items():
                if row["status"] == "reference":
                    if key[:2] in references:
                        raise ValueError("Duplicate reference haplotype")
                    references[key[:2]] = row
            eligible = defaultdict(set)
            for key, row in loci.items():
                if row["gene_id"] not in gene_ids:
                    raise ValueError("Unregistered locus gene")
                if min(int(row["ref_homozygotes"]), int(row["alt_homozygotes"])) >= 5:
                    eligible[row["gene_id"]].add(row["marker_id"])
            tested, significant, featured = Counter(), Counter(), Counter()
            selected, signs = {}, defaultdict(set)
            for mode in MODES:
                for row in reader._rows(mode, panel):
                    gene = row["gene_id"]
                    if gene not in gene_ids:
                        raise ValueError("Unregistered effect gene")
                    if row["status"] != "tested":
                        continue
                    tested[gene] += 1
                    status = "documented_prior" if gene in priors else "function_pending"
                    value = candidate(row, mode, loci, haps, references, endpoints, panel, status)
                    if value is None:
                        continue
                    significant[gene] += 1
                    signs[(gene, value["trait_id"], mode)].add(1 if value["effect"] > 0 else -1 if value["effect"] < 0 else 0)
                    key = (gene, value["trait_id"], mode) if gene in priors else (gene,)
                    if key not in selected or rank(value) < rank(selected[key]):
                        selected[key] = value
            for key in sorted(selected):
                value = selected[key]
                featured[value["gene_id"]] += 1
                database.execute("INSERT INTO signals VALUES(" + ",".join("?" for _ in SIGNAL_COLUMNS) + ")",
                                 tuple(value[column] for column in SIGNAL_COLUMNS))
            database.executemany("INSERT INTO gene_coverage VALUES(?,?,?,?,?,?,?,?,?)", (
                (gene, panel, int(row["registered_sites"]), len(eligible[gene]), int(row["endpoints"]),
                 tested[gene], significant[gene], featured[gene], row["status"])
                for (gene,), row in coverage.items()))
            totals[panel] = dict(tested=sum(tested.values()), significant=sum(significant.values()),
                                 featured=sum(featured.values()), genes_with_signals=len(featured))
            reverse = [key for key, directions_seen in signs.items() if {-1, 1} <= directions_seen]
            reversals[panel] = dict(gene_trait_family_groups=len(reverse), genes=len({key[0] for key in reverse}))
        if database.execute("SELECT COUNT(*) FROM gene_coverage").fetchone()[0] != GENE_COUNT * len(PANELS):
            raise ValueError("Gene-panel summary coverage is incomplete")
        # Detect source replacement during the build before releasing the new files.
        reader.overview()
        if digest(reader.root / "scan_manifest.json") != reader.manifest_sha256 or digest(directions) != direction_hash:
            raise ValueError("Source manifest or direction table changed during build")
        manifest = {
            "status": "complete", "release_kind": "shortlist", "gene_count": GENE_COUNT,
            "gene_panel_count": GENE_COUNT * len(PANELS),
            "panels": {panel: {key: reader.manifest["panels"][panel][key] for key in ("version", "name")}
                       for panel in PANELS},
            "function_status_counts": {"documented_prior": len(priors), "function_pending": GENE_COUNT - len(priors)},
            "counts": totals, "sign_reversals": reversals,
            "selection": {
                "significance": "Existing source p_bh <= 0.05; finite p and q in [0,1] (source underflow zeros retained); no BH recalculation",
                "bh_family": reader.manifest["tests"], "source_test_minimum_paired_per_type": 10,
                "minimum_paired_per_type": 5, "minimum_allele_specific_roster_n": 5,
                "documented_prior": "Exact stable ID with nonempty reviewed event definition and source DOI; one strongest per gene/panel/trait/family",
                "function_pending": "At most one strongest significant exploratory lead per gene/panel across both analysis families",
                "tie_break": "q ascending, p ascending, minimum paired n descending, stable mode/trait/environment/marker/region/type key",
                "interpretation": "Documented gene prior is not validation of the scanned allele or functional direction; effects are public-panel associations",
                "coverage": "tested counts all original tested rows; significant counts q/count-qualified rows; eligible_sites counts distinct roster-qualified markers; featured counts displayed shortlist rows",
                "sign_reversals": "Both effect signs among qualifying significant rows within gene/panel/trait/family; summary counts only",
            },
            "provenance": {"scan_manifest_sha256": reader.manifest_sha256,
                           "scan_output_sha256": reader.manifest["sha256"],
                           "effect_direction_sha256": direction_hash,
                           "builder_sha256": digest(Path(__file__))},
        }
        database.execute("INSERT INTO scan_meta VALUES('manifest',?)", (json.dumps(manifest, ensure_ascii=False),))
        database.commit()
        if database.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
    finally:
        database.close()
    final = out / "riceflux_public.sqlite"
    partial.rename(final)
    manifest["outputs"] = {final.name: {"sha256": digest(final), "bytes": final.stat().st_size}}
    summary = out / "summary_manifest.json.partial"
    summary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary.rename(out / "summary_manifest.json")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan", type=Path, required=True)
    parser.add_argument("--directions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = build(args.scan, args.directions, args.out)
    except (OSError, ValueError, KeyError, csv.Error, sqlite3.Error) as error:
        print(f"Shortlist build failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"status": result["status"], "gene_count": result["gene_count"], "counts": result["counts"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
