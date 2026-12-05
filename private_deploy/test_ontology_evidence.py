import csv
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit
import unittest

import ontology_evidence
from server import make_wsgi


ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "docs"
RELEASE = WEB / ontology_evidence.PATH.lstrip("/")
ALK = "RFV2:ALK:alk_three_site_1:gelatinization_temperature"


class V2EvidenceTests(unittest.TestCase):
    def request(self, parameters, web_root=WEB):
        app = make_wsgi(None, None, None, None, None, web_root)
        status = []
        body = b"".join(app({
            "REQUEST_METHOD": "GET", "PATH_INFO": "/api/ontology/evidence",
            "QUERY_STRING": urlencode(parameters),
        }, lambda line, headers: status.append(line)))
        return status[0].split()[0], body.decode()

    def test_release_web_payload_http_tsv_and_cli_share_one_record(self):
        on_page = json.loads(RELEASE.read_text(encoding="utf-8"))
        claim, = [row for row in on_page["evidence"] if row["evidence_id"] == ALK]
        self.assertEqual(claim["definition_id"], "rf:alk_three_site_1")
        self.assertEqual(claim["doi"], "10.1186/s12284-020-00393-5")
        self.assertEqual([(part["position"], part["ref"], part["allele"]) for part in claim["components"]],
                         [(6752756, "A", "A"), (6752887, "G", "G"), (6752888, "C", "C")])
        self.assertEqual(parse_qs(urlsplit(claim["workbench_path"]).query),
                         {"gene": ["ALK"], "evidence_id": [ALK]})
        status, body = self.request({"evidence_id": ALK})
        self.assertEqual(status, "200")
        self.assertEqual(json.loads(body)["evidence"], [claim])
        cli = subprocess.check_output([sys.executable, "-B", str(ROOT / "riceflux.py"),
                                       "evidence", "--evidence-id", ALK], text=True)
        self.assertEqual(json.loads(cli)["evidence"], [claim])
        status, body = self.request({"evidence_id": ALK, "format": "tsv"})
        self.assertEqual(status, "200")
        row, = list(csv.DictReader(io.StringIO(body), delimiter="\t"))
        self.assertEqual(row["evidence_id"], ALK)
        self.assertEqual(row["definition_iri_v1"], claim["definition_iri_v1"])
        self.assertEqual(json.loads(row["components"]), claim["components"])
        self.assertEqual(row["workbench_path"], claim["workbench_path"])
        status, all_rows = self.request({"gene": "ALK", "format": "tsv"})
        self.assertEqual(status, "200")
        released = csv.DictReader(io.StringIO(RELEASE.with_suffix(".tsv").read_text(encoding="utf-8")), delimiter="\t")
        self.assertEqual(list(csv.DictReader(io.StringIO(all_rows), delimiter="\t")),
                         [{key: row[key] for key in ontology_evidence.COLUMNS}
                          for row in released if row["gene_id"] == claim["gene_id"]])

    def test_known_gap_is_queryable_and_has_no_evidence_id(self):
        coverage = ontology_evidence.load_coverage(RELEASE.with_name(ontology_evidence.COVERAGE_FILE))
        self.assertEqual(len(coverage), 5000)
        gap = next(row for row in coverage if row["status"] == "definition_missing")
        status, body = self.request({"gene": gap["gene_id"]})
        self.assertEqual(status, "200")
        self.assertEqual(json.loads(body)["coverage"], [gap])
        self.assertEqual(json.loads(body)["evidence"], [])
        status, body = self.request({"gene": gap["gene_id"], "format": "coverage-tsv"})
        self.assertEqual(status, "200")
        row, = list(csv.DictReader(io.StringIO(body), delimiter="\t"))
        self.assertEqual(row["status"], gap["status"])
        self.assertEqual(row["evidence_count"], "0")
        self.assertEqual(json.loads(row["documentation"]), gap["documentation"])
        self.assertNotIn("evidence_id", row)

    def test_full_coverage_tsv_and_non_alk_trace(self):
        data = json.loads(RELEASE.read_text(encoding="utf-8"))
        coverage = ontology_evidence.load_coverage(RELEASE.with_name(ontology_evidence.COVERAGE_FILE))
        self.assertEqual(ontology_evidence.tsv(coverage, coverage=True),
                         RELEASE.with_name("coverage.tsv").read_text(encoding="utf-8"))
        claim = next(row for row in data["evidence"] if row["gene_name"] == "DTH7"
                     and row["scope"] == "literature_haplotype_effect")
        status, body = self.request({"evidence_id": claim["evidence_id"]})
        self.assertEqual(status, "200")
        self.assertEqual(json.loads(body)["evidence"], [claim])
        self.assertEqual(len(claim["components"]), 7)
        self.assertEqual(parse_qs(urlsplit(claim["workbench_path"]).query)["evidence_id"], [claim["evidence_id"]])

    def test_gene_aliases_and_selection_boundaries(self):
        for query in ("ALK", "LOC_Os06g12450", "Os06g0229800"):
            status, body = self.request({"gene": query})
            self.assertEqual(status, "200")
            self.assertEqual(len(json.loads(body)["evidence"]), 3)
        self.assertEqual(self.request({"evidence_id": ALK + ":missing"})[0], "404")
        self.assertEqual(self.request({"gene": "ALK", "evidence_id": ALK})[0], "400")
        self.assertEqual(self.request({"gene": "ALK", "format": "csv"})[0], "400")
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "index.html").write_text("<html></html>", encoding="utf-8")
            self.assertEqual(self.request({"gene": "ALK"}, web_root=root)[0], "404")

    def test_private_rows_rejected_by_public_query(self):
        source = json.loads(RELEASE.read_text(encoding="utf-8"))
        source["evidence"][0]["visibility"] = "private_only"
        with TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.json"
            path.write_text(json.dumps(source), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid V2 evidence records"):
                ontology_evidence.query(path, gene="ALK")


if __name__ == "__main__":
    unittest.main()
