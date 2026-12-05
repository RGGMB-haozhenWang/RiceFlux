import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import numpy as np

from scan_inputs import load_models, load_panel


def table(columns, rows):
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return stream.getvalue().encode()


class ScanInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.variant_rows = [["v1", "alias", "Chr1", 10, "A", "C,G,T"],
                             ["v2", "other", "Chr1", 20, "AC", "A"]]
        self.content = {
            "samples": table(["sample_id", "source_group"], [["s1", "g"], ["s2", ""]]),
            "variants": table(["marker_id", "gene_id", "chr", "position", "ref", "alt"], self.variant_rows),
            "genotypes": table(["sample_id", "v2", "v1"], [["s2", "A/AC", "3|3"], ["s1", "./A", "0/2"]]),
            "environments": table(["environment_id", "trait_id", "unit"], [["e1", "length", "mm"]]),
            "phenotypes": table(["sample_id", "e1"], [["s2", "NA"], ["s1", "2.5"]]),
        }

    def panel(self, drift=None):
        manifest = dict(id="rice3k", assembly="IRGSP-1.0/MSU7", genotype_evidence="G_chip",
                        counts=dict(samples=2, variants=2, environments=1),
                        files={role: role + ".tsv.gz" for role in self.content},
                        sha256={role: hashlib.sha256(data).hexdigest() for role, data in self.content.items()})
        path = self.root / "panel.zip"
        with ZipFile(path, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps(manifest))
            for role, data in self.content.items():
                bundle.writestr(manifest["files"][role], gzip.compress(
                    data.replace(b"3|3", b"2|2") if role == drift else data))
        return path

    def load(self, selected=None, drift=None):
        return load_panel(self.panel(drift), {"alias": "gene", "other": "other"},
                          {"gene", "other"} if selected is None else selected)

    def test_general_calls_multiallelic_and_roster_alignment(self):
        data = self.load()
        self.assertEqual(data["sample_ids"], ["s1", "s2"])
        self.assertEqual(data["groups"].tolist(), ["g", "NA"])
        self.assertEqual([v["marker_id"] for v in data["variants"]], ["v1", "v2"])
        self.assertEqual([v["kind"] for v in data["variants"]], ["SNP", "InDel"])
        np.testing.assert_array_equal(data["gt"], [[-2, -1], [3, -2]])
        np.testing.assert_array_equal(data["validity"], [[-2, -1], [0, -2]])
        self.assertEqual(data["gt"].dtype, np.int8)
        self.assertEqual(data["y"].dtype, np.float64)
        self.assertEqual(data["y"][0, 0], 2.5)
        self.assertTrue(np.isnan(data["y"][1, 0]))
        self.assertEqual(data["endpoints"][0], {"environment_id": "e1", "trait_id": "length", "unit": "mm"})

    def test_fast_numeric_and_literal_calls_with_selection(self):
        self.variant_rows[1][-2:] = ["C", "T"]
        self.content["variants"] = table(["marker_id", "gene_id", "chr", "position", "ref", "alt"], self.variant_rows)
        self.content["genotypes"] = table(["sample_id", "v2", "v1"], [["s2", "T|T", "2/2"], ["s1", "C/T", "./3"]])
        data = self.load({"gene"})
        np.testing.assert_array_equal(data["gt"], [[-1], [2]])
        self.assertEqual(data["gt"].shape, (2, 1))
        self.assertEqual(self.load(set())["gt"].shape, (2, 0))

    def test_bad_calls_including_unselected_markers_rejected(self):
        for call in ["Z/Z", "2/2", "0/0/0", "0", "0//0", "./Z"]:
            with self.subTest(call=call):
                self.content["genotypes"] = table(["sample_id", "v2", "v1"], [["s1", call, "0/0"], ["s2", "0/0", "0/0"]])
                with self.assertRaises(ValueError):
                    self.load({"gene"})

    def test_bad_fast_numeric_allele_rejected(self):
        self.content["genotypes"] = table(["sample_id", "v2", "v1"], [["s1", "0/0", "4/4"], ["s2", "0/0", "0/0"]])
        with self.assertRaisesRegex(ValueError, "Undeclared allele"):
            self.load()

    def test_hash_sample_and_marker_failures(self):
        with self.assertRaisesRegex(ValueError, "Hash mismatch"):
            self.load(drift="genotypes")
        for rows in [[["s1", "0/0", "0/0"]], [["s1", "0/0", "0/0"], ["s1", "0/0", "0/0"]],
                     [["s1", "0/0", "0/0"], ["unknown", "0/0", "0/0"]]]:
            self.content["genotypes"] = table(["sample_id", "v2", "v1"], rows)
            with self.assertRaisesRegex(ValueError, "sample"):
                self.load()
        self.content["genotypes"] = table(["sample_id", "v1", "v1"], [["s1", "0/0", "0/0"]])
        with self.assertRaisesRegex(ValueError, "marker axis"):
            self.load()

    def test_phenotype_axis_and_finite_observations(self):
        for columns, rows in [(["sample_id", "wrong"], [["s1", "1"], ["s2", "2"]]),
                              (["sample_id", "e1"], [["unknown", "1"]]),
                              (["sample_id", "e1"], [["s1", "inf"], ["s2", "2"]])]:
            self.content["phenotypes"] = table(columns, rows)
            with self.assertRaises(ValueError):
                self.load()
        self.content["phenotypes"] = table(["sample_id", "e1"], [["s2", "4.0"]])
        data = self.load()
        self.assertTrue(np.isnan(data["y"][0, 0]))
        self.assertEqual(data["y"][1, 0], 4.0)

    def test_models_mapped_only_prior_and_hash(self):
        folder = self.root / "cloned_catalog"
        folder.mkdir()
        reference = {"genes": [dict(id="g1", name="prior", prior="heading", chromosome="Chr1",
            gene_start=10, gene_end=20, strand="-", features=[dict(type="CDS", start=12, end=18)],
            catalog=dict(rap="rap1", msu="msu1"))]}
        compressed = gzip.compress(json.dumps(reference).encode())
        expected = hashlib.sha256(compressed).hexdigest()
        (self.root / "reference.json.gz").write_bytes(compressed)
        content = table(["gene_id", "name", "rap", "msu", "aliases", "chr", "gene_start", "gene_end", "strand", "cds"],
                        [["g2", "new", "rap2", "msu2", "", "Chr2", 30, 40, "+", "32-38"],
                         ["g3", "unmapped", "", "", "", "", "", "", "", ""]])
        (folder / "genes.tsv.gz").write_bytes(gzip.compress(content))
        (folder / "manifest.json").write_text(json.dumps(dict(sha256=hashlib.sha256(content).hexdigest(),
            counts=dict(catalog_total=3), inputs=dict(reference_sha256=expected))))
        models, lookup = load_models(self.root, dict(status="verified", reference_sha256=expected))
        self.assertEqual(set(models), {"g1", "g2"})
        self.assertTrue(models["g1"]["prior"])
        self.assertFalse(models["g2"]["prior"])
        self.assertEqual(models["g1"]["cds"], [(12, 18)])
        self.assertEqual(lookup["msu2"], "g2")
        self.assertNotIn("g3", lookup)
        with self.assertRaisesRegex(ValueError, "Hash mismatch"):
            load_models(self.root, dict(status="verified", reference_sha256="0" * 64))


if __name__ == "__main__":
    unittest.main()
