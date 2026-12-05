"""Read a fixed public-panel scan with Python's standard library only.

Examples:
  python3 scan_reader.py --scan /path/to/scan overview
  python3 scan_reader.py --scan /path/to/scan gene --id LOC_Os01g01010 --panel rice6044
  python3 scan_reader.py --scan /path/to/scan gene --id LOC_Os01g01010 --panel rice6044 \
      --mode locus_effects --limit 100 --format tsv
"""

import argparse
from contextlib import closing
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import stat
import sqlite3
import sys


PANELS = ("rice6044", "ricenavi404", "rice3k")
MODES = ("locus_effects", "haplotype_effects")
MAX_LIMIT = 10000
SCHEMAS = {
    "gene_reference": "gene_id name rap chr gene_start gene_end strand cds_intervals declared_prior".split(),
    "genes": "gene_id registered_sites endpoints status".split(),
    "locus_reference": ("gene_id marker_id chr position kind region_code ref alt_index alt roster_n "
                        "ref_homozygotes alt_homozygotes other_alt_homozygotes missing heterozygous").split(),
    "haplotype_coverage": ("gene_id region sites roster_n complete_homozygous_n observed_types "
                           "reference_n status computed_region").split(),
    "haplotype_definitions": "gene_id region type ordered_markers ordered_allele_indices n status".split(),
    "endpoints": "environment_id trait_id trait_name assay site year unit association_scale_supported".split(),
    "locus_effects": ("gene_id marker_id alt_index environment_id status target_n control_n n_source_groups "
                      "effect se ci_lower ci_upper p_value p_bh").split(),
    "haplotype_effects": ("gene_id region target_type environment_id status target_n control_n n_source_groups "
                          "effect se ci_lower ci_upper p_value p_bh").split(),
}
PANEL_TABLES = tuple(key for key in SCHEMAS if key != "gene_reference")
PREVIOUS = ("population_effects", "contrast_coverage", "definition_transfer")
FILES = {"gene_reference.tsv.gz"}
FILES.update(f"{panel}/{table}.tsv.gz" for panel in PANELS for table in PANEL_TABLES)
FILES.update(f"previous_{name}.tsv.gz" for name in PREVIOUS)
SHA256 = re.compile(r"[0-9a-f]{64}")
GENE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
SIGNAL_COLUMNS = ("gene_id panel mode trait_id trait_name environment_id site year unit marker_id ref alt "
                  "region target_type target_n control_n effect ci_lower ci_upper p_value p_bh function_status").split()


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


class ScanReader:
    """Read-only allowlisted shard access; hashes are cached within this reader."""

    def __init__(self, scan):
        self.root = Path(scan).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Scan must be a directory")
        self._verified = {}
        manifest_path = self._path("scan_manifest.json")
        with manifest_path.open(encoding="utf-8") as source:
            self.manifest = json.load(source)
        self.manifest_sha256 = digest(manifest_path)
        self._validate_manifest()

    def _path(self, relative):
        if relative != "scan_manifest.json" and relative not in FILES:
            raise ValueError("Shard is not allowlisted")
        path = (self.root / relative).resolve(strict=True)
        if not path.is_relative_to(self.root):
            raise ValueError("Shard escapes scan directory")
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Scan files must be regular files")
        if getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0):
            raise ValueError("Scan file is a cloud placeholder")
        return path

    def _validate_manifest(self):
        m = self.manifest
        if not isinstance(m, dict) or m.get("status") not in ("complete", "pilot"):
            raise ValueError("Scan status is neither complete nor pilot")
        count = m.get("gene_count")
        if type(count) is not int or not 1 <= count <= 5000 or (m["status"] == "complete" and count != 5000):
            raise ValueError("Scan status and gene count disagree")
        if m.get("assembly") != "IRGSP-1.0/MSU7":
            raise ValueError("Unexpected reference assembly")
        for key in ("selection", "endpoints", "estimator", "tests"):
            if not isinstance(m.get(key), str) or not m[key].strip():
                raise ValueError("Missing scan method provenance")
        if m.get("minimum_paired_per_type") != 10 or m.get("region_definitions") != [
                "CDS", "promoter_2kb", "CDS_and_promoter_2kb"]:
            raise ValueError("Unexpected scan comparison definitions")
        if not isinstance(m.get("reference_source_sha256"), str) or not SHA256.fullmatch(m["reference_source_sha256"]):
            raise ValueError("Invalid source manifest digest")
        for field, keys in (("panel_archive_sha256", set(PANELS)),
                            ("code_sha256", {"scan_public_5000.py", "scan_inputs.py", "scan_statistics.py"}),
                            ("sha256", FILES)):
            values = m.get(field)
            if not isinstance(values, dict) or set(values) != keys or any(
                    not isinstance(value, str) or not SHA256.fullmatch(value) for value in values.values()):
                raise ValueError(f"Invalid {field} inventory")
        panels = m.get("panels")
        if not isinstance(panels, dict) or set(panels) != set(PANELS):
            raise ValueError("Unexpected panel inventory")
        for panel in panels.values():
            if not isinstance(panel, dict) or panel.get("genes") != count:
                raise ValueError("Panel gene coverage differs from scan axis")
            if not isinstance(panel.get("version"), str) or not panel["version"]:
                raise ValueError("Missing panel version")
            for key in ("roster", "endpoints", "variants"):
                if type(panel.get(key)) is not int or panel[key] < 0:
                    raise ValueError("Invalid panel inventory count")

    def _verified_path(self, relative):
        path = self._path(relative)
        info = path.stat()
        fingerprint = (str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if self._verified.get(relative) != fingerprint:
            if digest(path) != self.manifest["sha256"][relative]:
                raise ValueError(f"Shard digest mismatch: {relative}")
            self._verified[relative] = fingerprint
        return path

    def _rows(self, table, panel=None):
        relative = f"{panel}/{table}.tsv.gz" if panel else f"{table}.tsv.gz"
        path = self._verified_path(relative)
        with gzip.open(path, "rt", encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source, delimiter="\t")
            legacy_coverage = table == "haplotype_coverage" and reader.fieldnames == SCHEMAS[table][:-1]
            if reader.fieldnames != SCHEMAS[table] and not legacy_coverage:
                raise ValueError(f"Unexpected columns: {relative}")
            for row in reader:
                if legacy_coverage:
                    row["computed_region"] = ""
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"Malformed row: {relative}")
                yield row

    def overview(self):
        for relative in sorted(FILES):
            self._verified_path(relative)
        return {"manifest_sha256": self.manifest_sha256, "manifest": self.manifest,
                "integrity": {"status": "verified", "shards_checked": len(self._verified),
                              "scope": "Local output hashes; upstream archives and analysis acceptance not requalified"}}

    def _gene_rows(self, table, gene_id, panel=None, limit=MAX_LIMIT):
        rows = []
        for row in self._rows(table, panel):
            if row["gene_id"] != gene_id:
                continue
            if len(rows) == limit:
                return {"rows": rows, "returned": len(rows), "has_more": True, "limit": limit}
            rows.append(row)
        return {"rows": rows, "returned": len(rows), "has_more": False, "limit": limit}

    def gene(self, gene_id, panel, mode=None, limit=1000):
        if not isinstance(gene_id, str) or not GENE_ID.fullmatch(gene_id):
            raise ValueError("Invalid stable gene ID")
        if panel not in PANELS or (mode is not None and mode not in MODES):
            raise ValueError("Unknown panel or result mode")
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"Limit must be between 1 and {MAX_LIMIT}")
        references = self._gene_rows("gene_reference", gene_id)
        if references["returned"] != 1:
            raise ValueError("Gene absent or duplicated in scan axis")
        coverage = self._gene_rows("genes", gene_id, panel)
        if coverage["returned"] != 1:
            raise ValueError("Gene coverage absent or duplicated")
        result = {"gene_id": gene_id, "panel": panel, "scan_status": self.manifest["status"],
                  "manifest_sha256": self.manifest_sha256, "reference": references["rows"][0],
                  "coverage": coverage["rows"][0],
                  "regions": self._gene_rows("haplotype_coverage", gene_id, panel)["rows"],
                  "locus_reference": self._gene_rows("locus_reference", gene_id, panel, limit)}
        if mode:
            result["mode"] = mode
            result["results"] = self._gene_rows(mode, gene_id, panel, limit)
            environments = {row["environment_id"] for row in result["results"]["rows"]}
            result["endpoints"] = [row for row in self._rows("endpoints", panel)
                                   if row["environment_id"] in environments]
            if mode == "haplotype_effects":
                result["haplotype_definitions"] = self._gene_rows("haplotype_definitions", gene_id, panel, limit)
        result["integrity"] = {"status": "verified", "shards_checked": sorted(self._verified),
                               "scope": "Consumed local shards only; upstream provenance recorded, not requalified"}
        return result


class CompactScanReader:
    """Read only the retained lead signals; coverage counts describe the full scan."""

    def __init__(self, scan):
        self.path = Path(scan).expanduser().resolve(strict=True)
        info = self.path.stat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0):
            raise ValueError("Compact scan must be a resident regular file")
        self.uri = self.path.as_uri() + "?mode=ro"
        with closing(self.connect()) as connection:
            raw = connection.execute("SELECT value FROM scan_meta WHERE key = ?", ("manifest",)).fetchone()
            if raw is None:
                raise ValueError("Missing compact scan manifest")
            self.manifest = json.loads(raw[0])
            self.manifest_sha256 = hashlib.sha256(raw[0].encode()).hexdigest()
            m = self.manifest
            if not isinstance(m, dict) or m.get("release_kind") != "shortlist" or m.get("status") != "complete" or m.get("gene_count") != 5000:
                raise ValueError("Invalid compact release manifest")
            panels = m.get("panels")
            if not isinstance(panels, dict) or set(panels) != set(PANELS) or any(
                    not isinstance(p, dict) or not isinstance(p.get("version"), str) or not p["version"]
                    for p in panels.values()):
                raise ValueError("Invalid compact panel inventory")
            for table, columns in (("gene_reference", "gene_id,name,rap,chr,gene_start,gene_end,strand,function_status,function_source"),
                                   ("gene_coverage", "gene_id,panel,registered_sites,eligible_sites,endpoints,tested,significant,featured,status"),
                                   ("signals", ",".join(SIGNAL_COLUMNS))):
                connection.execute(f"SELECT {columns} FROM {table} LIMIT 0")
            self.coordinate_columns = {row[1] for row in connection.execute("PRAGMA table_info(signals)")} >= {"chr", "position"}
            if connection.execute("SELECT count(*) FROM gene_reference").fetchone()[0] != m["gene_count"]:
                raise ValueError("Compact gene axis differs from manifest")

    def connect(self):
        connection = sqlite3.connect(self.uri, uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def overview(self):
        return {"manifest": self.manifest, "manifest_sha256": self.manifest_sha256,
                "integrity": self._integrity()}

    def genes(self, query=""):
        query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with closing(self.connect()) as connection:
            return {"genes": [dict(row) for row in connection.execute(
                "SELECT gene_id AS id,name,rap FROM gene_reference WHERE "
                "gene_id LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR rap LIKE ? ESCAPE '\\' ORDER BY gene_id",
                (f"%{query}%",) * 3)]}

    def reference(self, gene_id):
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT gene_id AS id,name,rap,function_status,function_source "
                                     "FROM gene_reference WHERE gene_id = ?", (gene_id,)).fetchone()
            return dict(row) if row else None

    @staticmethod
    def _integrity():
        return {"status": "schema_checked", "shards_checked": [],
                "scope": "Read-only compact release schema; filtered leads only; upstream analysis not requalified"}

    def gene(self, gene_id, panel, mode=None, limit=1000):
        if not isinstance(gene_id, str) or not GENE_ID.fullmatch(gene_id):
            raise ValueError("Invalid stable gene ID")
        if panel not in PANELS or (mode is not None and mode not in MODES):
            raise ValueError("Unknown panel or result mode")
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"Limit must be between 1 and {MAX_LIMIT}")
        with closing(self.connect()) as connection:
            connection.execute("BEGIN")
            reference = connection.execute("SELECT * FROM gene_reference WHERE gene_id = ?", (gene_id,)).fetchone()
            coverage = connection.execute("SELECT * FROM gene_coverage WHERE gene_id = ? AND panel = ?", (gene_id, panel)).fetchone()
            if reference is None or coverage is None:
                raise ValueError("Gene or coverage absent from compact axis")
            columns = ",".join(SIGNAL_COLUMNS) + (",chr,position" if self.coordinate_columns else "")
            clause = " AND mode = ?" if mode else ""
            parameters = (gene_id, panel, mode, limit + 1) if mode else (gene_id, panel, limit + 1)
            rows = [dict(row) for row in connection.execute(
                f"SELECT {columns} FROM signals WHERE gene_id = ? AND panel = ?{clause} "
                "ORDER BY p_bh,p_value,mode,marker_id,region,target_type,environment_id LIMIT ?", parameters)]
        has_more = len(rows) > limit
        rows = rows[:limit]
        result = {"gene_id": gene_id, "panel": panel, "scan_status": self.manifest["status"],
                  "release_kind": "shortlist", "manifest_sha256": self.manifest_sha256,
                  "reference": dict(reference), "coverage": dict(coverage), "regions": [],
                  "locus_reference": {"rows": [], "returned": 0, "has_more": False, "limit": limit},
                  "summary": {key: coverage[key] for key in ("tested", "significant", "featured")},
                  "availability": {"full_results": "not_in_compact_release", "signals": "filtered_leads",
                                   "haplotype_definitions": "not_in_compact_release"},
                  "integrity": self._integrity()}
        result["summary"]["displayed"] = len(rows)
        if mode:
            result.update(mode=mode, results={"rows": rows, "returned": len(rows), "has_more": has_more, "limit": limit},
                          endpoints=[{key: row[key] for key in ("environment_id", "trait_id", "trait_name", "site", "year", "unit")} for row in rows])
        return result


def open_scan(path):
    return ScanReader(path) if Path(path).is_dir() else CompactScanReader(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scan", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("overview", help="Validate manifest and all static shard hashes")
    gene = commands.add_parser("gene", help="Read one stable gene ID in one panel")
    gene.add_argument("--id", required=True, dest="gene_id")
    gene.add_argument("--panel", required=True, choices=PANELS)
    gene.add_argument("--mode", choices=MODES)
    gene.add_argument("--limit", type=int, default=1000, help=f"Per-table row cap, 1–{MAX_LIMIT} (default: 1000)")
    gene.add_argument("--format", choices=("json", "tsv"), default="json")
    args = parser.parse_args(argv)
    if args.command == "gene" and args.format == "tsv" and not args.mode:
        parser.error("--format tsv requires --mode")
    try:
        reader = open_scan(args.scan)
        result = reader.overview() if args.command == "overview" else reader.gene(
            args.gene_id, args.panel, args.mode, args.limit)
        if args.command == "gene" and args.format == "tsv":
            fields = SIGNAL_COLUMNS + (["chr", "position"] if reader.coordinate_columns else []) if isinstance(reader, CompactScanReader) else SCHEMAS[args.mode]
            writer = csv.DictWriter(sys.stdout, fieldnames=fields, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(result["results"]["rows"])
            print(json.dumps({key: value for key, value in result["results"].items() if key != "rows"}), file=sys.stderr)
        else:
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, EOFError, csv.Error, sqlite3.Error):
        print("RiceFlux scan could not be read: missing, invalid, or changed scan data.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
