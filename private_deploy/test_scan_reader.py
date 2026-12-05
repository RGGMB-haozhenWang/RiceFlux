"""Synthetic-only scan reader checks; never opens research inputs."""

from contextlib import closing, redirect_stderr, redirect_stdout
import csv
import gzip
import hashlib
import io
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import scan_reader


class ScanReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "scan"
        self.root.mkdir()
        self.manifest = {
            "status": "pilot", "assembly": "IRGSP-1.0/MSU7", "gene_count": 2,
            "selection": "synthetic", "endpoints": "synthetic", "estimator": "synthetic",
            "tests": "synthetic", "minimum_paired_per_type": 10,
            "region_definitions": ["CDS", "promoter_2kb", "CDS_and_promoter_2kb"],
            "reference_source_sha256": "a" * 64,
            "panel_archive_sha256": {panel: "b" * 64 for panel in scan_reader.PANELS},
            "code_sha256": {name: "c" * 64 for name in
                            ("scan_public_5000.py", "scan_inputs.py", "scan_statistics.py")},
            "panels": {panel: {"genes": 2, "version": "synthetic", "roster": 20, "endpoints": 2,
                                "variants": 1} for panel in scan_reader.PANELS},
            "sha256": {},
        }
        for name in scan_reader.FILES:
            self.write_table(name, [])
        self.write_table("gene_reference.tsv.gz", [
            ["G1", "中文", "RAP1", "1", "100", "200", "+", "100-150", "1"],
            ["G2", "Empty", "RAP2", "1", "300", "400", "-", "300-350", "0"],
        ])
        for panel in scan_reader.PANELS:
            self.write_table(f"{panel}/genes.tsv.gz", [
                ["G1", "1", "2", "site_and_endpoint_inventory"],
                ["G2", "0", "2", "no_sites_in_panel"],
            ])
            self.write_table(f"{panel}/locus_reference.tsv.gz", [
                ["G1", "m1", "1", "123", "SNP", "1", "A", "1", "T", "20", "10", "10", "0", "0", "0"],
            ])
            self.write_table(f"{panel}/haplotype_coverage.tsv.gz", [
                ["G1", "CDS", "1", "20", "20", "2", "10", "classified", ""],
                ["G1", "CDS_and_promoter_2kb", "1", "20", "20", "2", "10", "same_definition", "CDS"],
                ["G2", "CDS", "0", "20", "0", "0", "0", "no_region_sites", ""],
            ])
            for mode, label in (("locus_effects", ["G1", "m1", "1"]),
                                ("haplotype_effects", ["G1", "CDS", "1"])):
                self.write_table(f"{panel}/{mode}.tsv.gz", [
                    [*label, "env1", "tested", "10", "10", "1", "-1.5", ".1", "-1.7", "-1.3", ".01", ".02"],
                    [*label, "env2", "low_count", "1", "0", "0", "", "", "", "", "", ""],
                ])
            self.write_table(f"{panel}/endpoints.tsv.gz", [
                ["env1", "t1", "Yield", "a", "s", "2020", "g", "1"],
                ["env2", "t2", "Yield", "a", "s", "2021", "g", "1"],
            ])
            self.write_table(f"{panel}/haplotype_definitions.tsv.gz", [
                ["G1", "CDS", "0", "m1", "0", "10", "reference"],
                ["G1", "CDS", "1", "m1", "1", "10", "candidate"],
            ])
        self.save_manifest()

    def write_table(self, name, rows):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        table = path.name.removesuffix(".tsv.gz")
        header = scan_reader.SCHEMAS.get(table, ["synthetic"])
        with gzip.open(path, "wt", encoding="utf-8", newline="") as output:
            writer = csv.writer(output, delimiter="\t", lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        self.manifest["sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()

    def save_manifest(self):
        (self.root / "scan_manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_overview_checks_all_and_caches_hashes(self):
        reader = scan_reader.ScanReader(self.root)
        with patch.object(scan_reader, "digest", wraps=scan_reader.digest) as digest:
            overview = reader.overview()
            reader.overview()
            self.assertEqual(digest.call_count, len(scan_reader.FILES))
        self.assertEqual(overview["integrity"]["status"], "verified")
        self.assertEqual(overview["manifest"]["status"], "pilot")

    def test_gene_effects_keep_negative_missing_and_empty_coverage(self):
        reader = scan_reader.ScanReader(self.root)
        result = reader.gene("G1", "rice6044", "locus_effects")
        self.assertEqual(result["reference"]["name"], "中文")
        self.assertEqual(result["results"]["rows"][0]["effect"], "-1.5")
        self.assertEqual(result["results"]["rows"][1]["effect"], "")
        self.assertEqual(result["results"]["rows"][1]["status"], "low_count")
        self.assertEqual(len(result["endpoints"]), 2)
        self.assertEqual(result["regions"][1]["computed_region"], "CDS")
        self.assertFalse(result["results"]["has_more"])
        empty = reader.gene("G2", "rice3k", "locus_effects")
        self.assertEqual(empty["coverage"]["status"], "no_sites_in_panel")
        self.assertEqual(empty["results"]["rows"], [])

    def test_caps_and_haplotype_definitions(self):
        result = scan_reader.ScanReader(self.root).gene("G1", "ricenavi404", "haplotype_effects", 1)
        self.assertTrue(result["results"]["has_more"])
        self.assertEqual(result["results"]["returned"], 1)
        self.assertEqual(len(result["endpoints"]), 1)
        self.assertTrue(result["haplotype_definitions"]["has_more"])
        self.assertFalse(result["locus_reference"]["has_more"])

    def test_untrusted_arguments_and_manifest_inventory(self):
        reader = scan_reader.ScanReader(self.root)
        for gene, panel, mode, limit in (("../x", "rice3k", None, 1),
                                          ("G1", "../x", None, 1),
                                          ("G1", "rice3k", "../x", 1),
                                          ("G1", "rice3k", None, 10001),
                                          ("unknown", "rice3k", None, 1)):
            with self.assertRaises(ValueError):
                reader.gene(gene, panel, mode, limit)
        for status, count in (("running", 2), ("complete", 2), ("pilot", 0)):
            self.manifest.update(status=status, gene_count=count)
            self.save_manifest()
            with self.assertRaises(ValueError):
                scan_reader.ScanReader(self.root)
        self.manifest.update(status="pilot", gene_count=2)
        self.manifest["sha256"]["../secret"] = "a" * 64
        self.save_manifest()
        with self.assertRaises(ValueError):
            scan_reader.ScanReader(self.root)

    def test_changed_hash_and_outside_symlink_rejected(self):
        reader = scan_reader.ScanReader(self.root)
        reader.gene("G1", "rice3k")
        path = self.root / "rice3k/locus_reference.tsv.gz"
        path.write_bytes(path.read_bytes() + b"changed")
        with self.assertRaises(ValueError):
            reader.gene("G1", "rice3k")
        outside = self.root.parent / "secret.tsv.gz"
        outside.write_bytes(b"secret")
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(ValueError):
            reader.gene("G1", "rice3k")

    def test_schema_drift_even_with_matching_digest(self):
        self.write_table("rice3k/genes.tsv.gz", [["G1"]])
        self.save_manifest()
        with self.assertRaises(ValueError):
            scan_reader.ScanReader(self.root).gene("G1", "rice3k")

    def test_browser_route_cap_validation_and_no_path_disclosure(self):
        import server
        reader = scan_reader.ScanReader(self.root)
        handler = object.__new__(server.make_handler(None, scan=reader))
        responses = []
        handler.send_json = lambda code, value: responses.append((code, value))
        handler.path = "/api/scan"
        handler.do_GET()
        self.assertTrue(responses[-1][1]["enabled"])
        self.assertEqual(responses[-1][1]["row_limit"], 100)
        handler.path = "/api/scan/gene?gene=G1&panel=rice3k&mode=locus_effects"
        with patch.object(reader, "gene", wraps=reader.gene) as gene:
            handler.do_GET()
            gene.assert_called_once_with("G1", "rice3k", mode="locus_effects", limit=100)
        self.assertEqual(responses[-1][0], 200)
        self.assertIsInstance(responses[-1][1]["integrity"]["shards_checked"], int)
        self.assertNotIn(str(self.root), json.dumps(responses[-1][1]))
        for query in ("gene=G1&panel=rice3k&limit=1000", "gene=../secret&panel=rice3k",
                      "gene=G1&panel=outside", "gene=G1&panel=rice3k&mode=../secret"):
            handler.path = "/api/scan/gene?" + query
            handler.do_GET()
            self.assertEqual(responses[-1][0], 400)
        handler.path = "/api/scan/gene?gene=G1&panel=rice3k"
        with patch.object(reader, "gene", side_effect=ValueError(str(self.root))):
            handler.do_GET()
        self.assertEqual(responses[-1], (503, {"error": "Data temporarily unavailable."}))
        disabled = object.__new__(server.make_handler(None))
        disabled.send_json = handler.send_json
        disabled.path = "/api/scan"
        disabled.do_GET()
        self.assertEqual(responses[-1], (200, {"enabled": False}))
        disabled.path = "/api/scan/gene?gene=G1&panel=rice3k"
        disabled.do_GET()
        self.assertEqual(responses[-1][0], 404)

    def test_original_coverage_schema_remains_readable(self):
        name = "rice3k/haplotype_coverage.tsv.gz"
        with gzip.open(self.root / name, "wt", encoding="utf-8", newline="") as output:
            writer = csv.writer(output, delimiter="\t")
            writer.writerow(scan_reader.SCHEMAS["haplotype_coverage"][:-1])
            writer.writerow(["G1", "CDS", "1", "20", "20", "2", "10", "classified"])
        self.manifest["sha256"][name] = scan_reader.digest(self.root / name)
        self.save_manifest()
        region = scan_reader.ScanReader(self.root).gene("G1", "rice3k")["regions"][0]
        self.assertEqual(region["computed_region"], "")

    def test_cli_json_tsv_and_sanitized_failure(self):
        base = ["--scan", str(self.root)]
        for args in (["overview"], ["gene", "--id", "G1", "--panel", "rice3k"]):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(scan_reader.main(base + args), 0)
            self.assertIsInstance(json.loads(output.getvalue()), dict)
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(scan_reader.main(base + ["gene", "--id", "G1", "--panel", "rice3k",
                "--mode", "locus_effects", "--limit", "1", "--format", "tsv"]), 0)
        self.assertEqual(list(csv.DictReader(io.StringIO(output.getvalue()), delimiter="\t"))[0]["effect"], "-1.5")
        self.assertTrue(json.loads(errors.getvalue())["has_more"])
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(scan_reader.main(base + ["gene", "--id", "unknown", "--panel", "rice3k"]), 1)
        self.assertNotIn(str(self.root), errors.getvalue())


class CompactScanReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "compact.sqlite"
        with sqlite3.connect(self.path) as connection:
            self.addCleanup(connection.close)
            connection.executescript("""
                CREATE TABLE scan_meta(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE gene_reference(gene_id TEXT PRIMARY KEY,name TEXT,rap TEXT,chr TEXT,
                    gene_start INTEGER,gene_end INTEGER,strand TEXT,function_status TEXT,function_source TEXT);
                CREATE TABLE gene_coverage(gene_id TEXT,panel TEXT,registered_sites INTEGER,
                    eligible_sites INTEGER,endpoints INTEGER,tested INTEGER,significant INTEGER,
                    featured INTEGER,status TEXT,PRIMARY KEY(gene_id,panel));
            """)
            columns = scan_reader.SIGNAL_COLUMNS + ["chr", "position"]
            connection.execute("CREATE TABLE signals(" + ",".join(columns) + ")")
            manifest = {"status": "complete", "gene_count": 5000, "release_kind": "shortlist",
                        "panels": {panel: {"version": "synthetic", "name": panel} for panel in scan_reader.PANELS}}
            connection.execute("INSERT INTO scan_meta VALUES(?,?)", ("manifest", json.dumps(manifest)))
            connection.executemany("INSERT INTO gene_reference VALUES(?,?,?,?,?,?,?,?,?)", [
                (f"G{i}", "Yield" if i == 1 else "", f"RAP{i}", "1", 100, 200, "+",
                 "documented_prior" if i == 1 else "function_pending", "10.test/source" if i == 1 else "")
                for i in range(1, 5001)])
            connection.executemany("INSERT INTO gene_coverage VALUES(?,?,?,?,?,?,?,?,?)", [
                (f"G{i}", panel, 2, 1, 3, 10 if i == 1 else 0, 2 if i == 1 else 0,
                 2 if i == 1 else 0, "tested" if i == 1 else "no_sites_in_panel")
                for i in range(1, 5001) for panel in scan_reader.PANELS])
            for marker, p_bh in (("m1", .01), ("m2", .02)):
                row = dict.fromkeys(columns)
                row.update(gene_id="G1", panel="rice3k", mode="locus_effects", trait_id="T1", trait_name="Yield",
                           environment_id="env1", site="site", year="2020", unit="g", marker_id=marker,
                           ref="A", alt="T", region="CDS", target_n=10, control_n=12, effect=-1.5,
                           ci_lower=-2., ci_upper=-1., p_value=.001, p_bh=p_bh,
                           function_status="documented_prior", chr="1", position=123)
                connection.execute("INSERT INTO signals VALUES(" + ",".join("?" for _ in columns) + ")",
                                   [row[key] for key in columns])

    def test_compact_counts_filtering_coordinates_and_read_only(self):
        reader = scan_reader.open_scan(self.path)
        self.assertIsInstance(reader, scan_reader.CompactScanReader)
        self.assertEqual(reader.overview()["manifest"]["gene_count"], 5000)
        result = reader.gene("G1", "rice3k", "locus_effects", limit=1)
        self.assertEqual(result["summary"], {"tested": 10, "significant": 2, "featured": 2, "displayed": 1})
        self.assertTrue(result["results"]["has_more"])
        self.assertEqual(result["results"]["rows"][0]["effect"], -1.5)
        self.assertEqual(result["results"]["rows"][0]["position"], 123)
        self.assertEqual(result["availability"]["full_results"], "not_in_compact_release")
        self.assertEqual(reader.gene("G2", "rice3k", "locus_effects")["results"]["rows"], [])
        self.assertEqual(reader.gene("G1", "rice3k", "haplotype_effects")["results"]["rows"], [])
        self.assertEqual(reader.reference("G2")["function_status"], "function_pending")
        self.assertEqual(reader.genes("Yield")["genes"][0]["id"], "G1")
        self.assertEqual(reader.genes("G1' OR 1=1 --")["genes"], [])
        with closing(reader.connect()) as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM signals")
        for args in (("../secret", "rice3k"), ("G1", "unknown"), ("absent", "rice3k")):
            with self.assertRaises(ValueError):
                reader.gene(*args)

    def test_compact_catalog_api_and_tsv_preserve_release_context(self):
        import server
        database = type("EmptyDatabase", (), {"gene": lambda *a, **k: None})()
        reader = scan_reader.open_scan(self.path)
        handler = object.__new__(server.make_handler(database, scan=reader))
        responses = []
        handler.send_json = lambda code, value: responses.append((code, value))
        for path in ("/api/scan", "/api/genes?q=Yield", "/api/gene?gene=G1",
                     "/api/scan/gene?gene=G1&panel=rice3k&mode=locus_effects"):
            handler.path = path
            handler.do_GET()
            self.assertEqual(responses[-1][0], 200)
            self.assertNotIn(str(self.path), json.dumps(responses[-1][1]))
        self.assertEqual(responses[0][1]["release_kind"], "shortlist")
        self.assertEqual(responses[2][1]["gene"]["function_status"], "documented_prior")
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(scan_reader.main(["--scan", str(self.path), "gene", "--id", "G1",
                "--panel", "rice3k", "--mode", "locus_effects", "--format", "tsv"]), 0)
        rows = list(csv.DictReader(io.StringIO(output.getvalue()), delimiter="\t"))
        self.assertEqual(rows[0]["position"], "123")
        self.assertEqual(rows[0]["p_bh"], "0.01")
        self.assertEqual(rows[0]["function_status"], "documented_prior")

    def test_compact_rejects_incomplete_axis_and_sanitizes_errors(self):
        with sqlite3.connect(self.path) as connection:
            self.addCleanup(connection.close)
            connection.execute("DELETE FROM gene_reference WHERE gene_id = ?", ("G5000",))
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(scan_reader.main(["--scan", str(self.path), "overview"]), 1)
        self.assertNotIn(str(self.path), errors.getvalue())
        self.assertNotIn("SELECT", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
