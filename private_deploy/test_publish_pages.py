"""Synthetic checks for the original shell, embedded tools, and public snapshot."""

import copy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import publish_pages


class PublishPagesTests(unittest.TestCase):
    def test_native_assets_both_modes_empty_genes_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            web = root / "web"
            web.mkdir()
            assets = {"original.html": b'<head>original shell</head><body><div id="root"></div></body>',
                      "index.html": b"<section>embedded tools</section>\\n",
                      "app.js": b"// native\\n", "styles.css": b"/* native */\\n",
                      "tools.js": b"// original toolbar integration\\n", "tools.css": b"/* dialog */\\n"}
            for name, content in assets.items():
                (web / name).write_bytes(content)
            base_site = root / "original"
            (base_site / "assets").mkdir(parents=True)
            (base_site / "assets/original.js").write_text("original bundle")
            (base_site / "private").mkdir()
            (base_site / "private/sample.tsv").write_text("private fixture")
            scan_path = root / "public.sqlite"
            scan_path.write_bytes(b"synthetic public input")
            curated_path = root / "curated.tsv"
            curated_path.write_text(
                "gene_id\tlabel\ttrait\tdirection\tjudgment\teffect\tcontext\tdoi\tcontrol_label\n"
                "RAP1\tSynthetic haplotype\tYield\tincrease\tsynthetic\tExample only\t"
                "Synthetic example\t10.1234/synthetic\tSynthetic control\n", encoding="utf-8")
            genes = [{"id": "G1", "name": "Gene one", "rap": "RAP1"},
                     {"id": "G2", "name": "Empty gene", "rap": ""}]

            class Reader:
                path = scan_path
                manifest = {"gene_count": 2, "status": "complete", "panels": {
                    panel: {"name": "Original " + panel, "version": "v1"}
                    for panel in publish_pages.PANELS}}

                def genes(self):
                    return {"genes": genes}

                def reference(self, gene_id):
                    return next(copy.deepcopy(gene) for gene in genes if gene["id"] == gene_id)

                def gene(self, gene_id, panel, mode, limit):
                    return {"gene_id": gene_id, "panel": panel, "mode": mode,
                            "results": {"rows": [{"effect": -1.5}] if gene_id == "G1" else [],
                                        "limit": limit, "has_more": False},
                            "integrity": {"status": "schema_checked", "shards_checked": []}}

            out = root / "site"
            with patch.object(publish_pages, "CompactScanReader", return_value=Reader()):
                result = publish_pages.publish(scan_path, out, web, curated_path, base_site)
                self.assertEqual(result["scan_payloads"], 12)
                index = json.loads(gzip.decompress((out / "snapshot/index.json.gz").read_bytes()))
                self.assertEqual(index["genes"], [dict(gene, shard=0) for gene in genes])
                self.assertEqual(index["scan"]["row_limit"], 100)
                material_index = index["materials"]
                self.assertEqual(len(material_index["core_sets"]), 1)
                self.assertEqual(material_index["core_sets"][0]["id"], "synthetic_demo")
                statuses = set()
                for material in material_index["materials"]:
                    self.assertTrue(material["sample_id"].startswith("SYNTHETIC_DEMO_"))
                    example = json.loads((out / material["file"]).read_text())
                    self.assertIn("Synthetic UI example only", example["provenance"])
                    self.assertEqual(example["core_set"], "synthetic_demo")
                    for gene in example["genes"]:
                        self.assertEqual(gene["variants"], [])
                        statuses.update(hap["status"] for hap in gene["haplotypes"])
                self.assertEqual(statuses, {"carrier", "reference", "unknown"})
                for panel in index["panels"]:
                    self.assertEqual(panel["name"], "Original " + panel["id"])
                for gene in genes:
                    payload = json.loads(gzip.decompress((out / "snapshot/genes/0.json.gz").read_bytes()))[gene["id"]]
                    expected_gene = publish_pages.attach_directions({"gene": dict(gene)},
                        publish_pages.load_curated(curated_path))["gene"]
                    self.assertEqual(payload["gene"]["gene"], expected_gene)
                    directions = payload["gene"]["gene"]["curated_haplotypes"]
                    self.assertEqual([row["haplotype"] for row in directions],
                                     ["Synthetic haplotype"] if gene["id"] == "G1" else [])
                    self.assertEqual(payload["gene"]["effects"], [])
                    for panel in publish_pages.PANELS:
                        for mode in publish_pages.MODES:
                            expected = Reader().gene(gene["id"], panel, mode, 100)
                            expected["integrity"]["shards_checked"] = 0
                            self.assertEqual(payload["scans"][panel][mode], expected)
                for name in ("app.js", "styles.css", "tools.js", "tools.css"):
                    self.assertEqual((out / name).read_bytes(), assets[name])
                html = (out / "index.html").read_text()
                self.assertIn(publish_pages.STATIC_META, html)
                self.assertIn('original shell', html)
                self.assertIn('<div id="root"></div>', html)
                self.assertIn('<template id="riceflux-tool-template">', html)
                self.assertIn(assets["index.html"].decode(), html)
                self.assertEqual((out / "assets/original.js").read_text(), "original bundle")
                self.assertFalse((out / "private").exists())
                self.assertTrue((out / ".nojekyll").is_file())
                with self.assertRaises(FileExistsError):
                    publish_pages.publish(scan_path, out, web, curated_path, base_site)
                self.assertEqual((out / "app.js").read_bytes(), assets["app.js"])


if __name__ == "__main__":
    unittest.main()
