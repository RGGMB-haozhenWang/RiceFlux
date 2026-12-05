"""Synthetic-only shortlist selection, integrity and new-directory checks."""

import csv
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import build_public_shortlist as builder
import scan_reader
import test_scan_reader


class ShortlistTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_scan_reader.ScanReaderTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.directions = self.root.parent / "directions.txt"
        with self.directions.open("w", newline="") as output:
            writer = csv.writer(output, delimiter="\t")
            writer.writerow(["msu_id", "rap_id", "event_definition", "doi"])
            writer.writerow(["G1", "RAP1", "literal sequence event", "10.1234/test"])
            # Symbol-only or missing-definition records must not promote G2.
            writer.writerow(["Other", "OtherRAP", "", "10.1234/other"])
        for panel in scan_reader.PANELS:
            self.fixture.write_table(f"{panel}/genes.tsv.gz", [
                ["G1", "1", "2", "site_and_endpoint_inventory"],
                ["G2", "2", "2", "site_and_endpoint_inventory"],
            ])
            self.fixture.write_table(f"{panel}/endpoints.tsv.gz", [
                ["env1", "t1", "Yield", "a", "s", "2020", "g", "1"],
                ["env2", "t1", "Yield", "a", "s", "2021", "g", "1"],
            ])
            self.fixture.write_table(f"{panel}/locus_reference.tsv.gz", [
                ["G1", "m1", "1", "123", "SNP", "1", "A", "1", "T", "30", "15", "15", "0", "0", "0"],
                ["G2", "m2", "1", "321", "SNP", "2", "G", "1", "C", "30", "15", "15", "0", "0", "0"],
                ["G2", "rare", "1", "322", "SNP", "2", "G", "1", "A", "30", "26", "4", "0", "0", "0"],
            ])
            self.fixture.write_table(f"{panel}/locus_effects.tsv.gz", [
                self.effect(["G1", "m1", "1"], "env1", p=".01", q=".02"),
                self.effect(["G1", "m1", "1"], "env2", effect="1.5", p=".01", q=".02", count=15),
                self.effect(["G2", "m2", "1"], "env1", p=".01", q=".02"),
                self.effect(["G2", "m2", "1"], "env2", p="0", q="0"),
                self.effect(["G2", "rare", "1"], "env1", p="0", q="0"),
                self.effect(["G2", "m2", "1"], "env1", p=".2", q=".3"),
            ])
            # Source reference type deliberately differs from 0.
            self.fixture.write_table(f"{panel}/haplotype_definitions.tsv.gz", [
                ["G1", "CDS", "8", "m1", "0", "10", "reference"],
                ["G1", "CDS", "1", "m1", "1", "10", "candidate"],
                ["G2", "CDS", "8", "m2", "0", "10", "reference"],
                ["G2", "CDS", "1", "m2", "1", "10", "candidate"],
            ])
            self.fixture.write_table(f"{panel}/haplotype_effects.tsv.gz", [
                self.effect(["G1", "CDS", "1"], "env1", q=".05"),
                self.effect(["G2", "CDS", "1"], "env1", q=".03"),
            ])
        for panel in scan_reader.PANELS:
            self.fixture.manifest["panels"][panel]["name"] = panel
        self.fixture.save_manifest()
        self.reader = scan_reader.ScanReader(self.root)
        # Exercise the complete build with a small synthetic axis; production
        # still requires a complete 5,000-gene manifest in ScanReader and build.
        self.reader.manifest["status"] = "complete"

    @staticmethod
    def effect(labels, env, effect="-1.5", p=".01", q=".02", count=10):
        return [*labels, env, "tested", str(count), str(count), "1", effect, ".1", "-2", "2", p, q]

    def build(self, out):
        with patch.object(builder, "GENE_COUNT", 2), patch.object(builder, "ScanReader", return_value=self.reader):
            return builder.build(self.root, self.directions, out)

    def test_selection_counts_ties_and_explicit_reference(self):
        out = self.root.parent / "shortlist"
        result = self.build(out)
        self.assertEqual(result["gene_panel_count"], 6)
        self.assertEqual(result["function_status_counts"], {"documented_prior": 1, "function_pending": 1})
        with sqlite3.connect(out / "riceflux_public.sqlite") as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gene_coverage").fetchone()[0], 6)
            rows = db.execute("SELECT * FROM signals WHERE panel='rice6044'").fetchall()
            self.assertEqual(len(rows), 3)
            g1 = [r for r in rows if r["gene_id"] == "G1"]
            self.assertEqual(len(g1), 2)
            lead = next(r for r in g1 if r["mode"] == "locus_effects")
            self.assertEqual(lead["environment_id"], "env2")
            self.assertEqual((lead["chr"], lead["position"]), ("1", 123))
            g2 = next(r for r in rows if r["gene_id"] == "G2")
            self.assertEqual((g2["marker_id"], g2["p_bh"], g2["function_status"]), ("m2", 0, "function_pending"))
            summary = db.execute("SELECT * FROM gene_coverage WHERE gene_id='G2' AND panel='rice6044'").fetchone()
            self.assertEqual((summary["eligible_sites"], summary["tested"], summary["significant"], summary["featured"]), (1, 5, 3, 1))
            embedded = json.loads(db.execute("SELECT value FROM scan_meta WHERE key='manifest'").fetchone()[0])
            self.assertEqual(embedded["release_kind"], "shortlist")
        self.assertEqual(result["sign_reversals"]["rice6044"]["genes"], 1)
        self.assertEqual(result["outputs"]["riceflux_public.sqlite"]["sha256"], scan_reader.digest(out / "riceflux_public.sqlite"))
        with self.assertRaises(FileExistsError):
            self.build(out)

    def test_hash_mismatch_rejects_before_creating_output(self):
        with (self.root / "rice3k/locus_effects.tsv.gz").open("ab") as output:
            output.write(b"changed")
        out = self.root.parent / "rejected"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.build(out)
        self.assertFalse(out.exists())

    def test_nonfinite_statistics_rejected(self):
        loci = {("G1", "m1", "1"): {}}
        endpoints = {("env1",): {key: "" for key in ("trait_id", "trait_name", "environment_id", "site", "year", "unit")}}
        row = dict(zip(scan_reader.SCHEMAS["locus_effects"], self.effect(["G1", "m1", "1"], "env1", q="nan")))
        with self.assertRaisesRegex(ValueError, "Nonfinite"):
            builder.candidate(row, "locus_effects", loci, {}, {}, endpoints, "rice6044", "function_pending")


if __name__ == "__main__":
    unittest.main()
