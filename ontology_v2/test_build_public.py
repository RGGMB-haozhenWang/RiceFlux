#!/usr/bin/env python3
"""Regression checks for the real public ALK literature export."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

import build_public as builder

ROOT = Path(__file__).resolve().parents[1]


class PublicBuildTests(unittest.TestCase):
    def test_exact_literature_rows_and_repeatable_store_projection(self):
        stores = []

        class InspectStore(builder.RiceFluxOntologyStore):
            def project_for_audience(self, audience):
                with builder.closing(self._connect()) as con:
                    self.facts = {
                        "sites": con.execute("SELECT COUNT(*) FROM reference_sites").fetchone()[0],
                        "variants": [tuple(r) for r in con.execute(
                            "SELECT kind, ref_allele, alt_allele FROM variant_alleles")],
                        "ref_components": con.execute(
                            "SELECT COUNT(*) FROM haplotype_components c JOIN reference_sites s "
                            "ON c.site_id=s.site_id WHERE c.expected_allele=s.ref_allele "
                            "AND c.variant_id IS NULL").fetchone()[0],
                        "gene": dict(con.execute("SELECT * FROM genes").fetchone()),
                    }
                stores.append(self)
                return super().project_for_audience(audience)

        with patch.object(builder, "RiceFluxOntologyStore", InspectStore):
            first = builder.build_public(ROOT / "docs")
        self.assertEqual(first, builder.build_public(ROOT / "docs"))
        released = json.loads((ROOT / "docs/formats/ontology/v2/evidence.json").read_text())
        self.assertEqual(first["evidence"], [row for row in released["evidence"]
                                             if row["evidence_id"].startswith("RFV2:ALK:")])
        rows = builder.v1.table(builder.v1.read(ROOT / "docs" / builder.EFFECTS),
                                ("definition_id",), builder.EFFECTS)
        rows = {row["definition_id"]: row for row in rows if row["gene_id"] == builder.RAP_ID}
        self.assertEqual(len(first["evidence"]), 3)
        for evidence in first["evidence"]:
            row = rows[evidence["definition_id"]]
            for output, source in (("finding", "effect"), ("haplotype", "label"), ("context", "context"),
                                   ("locator", "locator"), ("trait", "trait"), ("direction", "direction"),
                                   ("doi", "doi")):
                self.assertEqual(evidence[output], row[source])
            expected_id = f"RFV2:ALK:{row['definition_id'][3:]}:gelatinization_temperature"
            self.assertEqual(evidence["evidence_id"], expected_id)
            self.assertEqual(evidence["workbench_path"], "?gene=ALK&evidence_id=" + quote(expected_id, safe=""))
            self.assertEqual(evidence["evidence_grade"], "ungraded")
            self.assertEqual(evidence["assertion_kind"], "literature_prior")
            self.assertEqual(evidence["visibility"], "public_detail")
            self.assertEqual(evidence["phase_requirement"], "homozygous_only")
            self.assertEqual([(c["position"], c["ref"]) for c in evidence["components"]],
                             [(6752756, "A"), (6752887, "G"), (6752888, "C")])
        facts = stores[0].facts
        self.assertEqual(facts["sites"], 3)
        self.assertEqual(len(facts["variants"]), 3)
        self.assertTrue(all(kind == "SNP" and ref != alt for kind, ref, alt in facts["variants"]))
        self.assertEqual(facts["ref_components"], 5)
        self.assertEqual((facts["gene"]["start_1based"], facts["gene"]["end_1based"], facts["gene"]["strand"]),
                         (6748358, 6753338, "+"))

    def test_effect_row_mismatch_rejected_and_ids_ignore_prose_order(self):
        original_table = builder.v1.table

        def edited_rows(raw, fields, label):
            rows = original_table(raw, fields, label)
            if label == builder.EFFECTS:
                rows.reverse()
                for row in rows:
                    if row["gene_id"] == builder.RAP_ID:
                        row["effect"] += " revised prose"
            return rows

        with patch.object(builder.v1, "table", edited_rows):
            revised = builder.build_public(ROOT / "docs")
        self.assertEqual([r["evidence_id"] for r in revised["evidence"]],
                         [f"RFV2:ALK:alk_three_site_{i}:gelatinization_temperature" for i in range(1, 4)])

        def missing_row(raw, fields, label):
            rows = original_table(raw, fields, label)
            return [r for r in rows if r.get("definition_id") != builder.DEFINITION_IDS[0]] if label == builder.EFFECTS else rows

        with patch.object(builder.v1, "table", missing_row):
            with self.assertRaisesRegex(ValueError, "ALK_EFFECT_ROWS"):
                builder.build_public(ROOT / "docs")

    def test_check_mode_never_rewrites_stale_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "evidence.json"
            args = ["--public", str(ROOT / "docs"), "--output", str(output)]
            self.assertEqual(builder.main(args), 0)
            self.assertEqual(builder.main(args + ["--check"]), 0)
            output.write_text("stale\n")
            with self.assertRaisesRegex(ValueError, "PUBLIC_V2_OUTPUT_MISMATCH"):
                builder.main(args + ["--check"])
            self.assertEqual(output.read_text(), "stale\n")


if __name__ == "__main__":
    unittest.main()
