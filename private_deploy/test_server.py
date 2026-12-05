"""Synthetic-only checks; never opens project research inputs."""

from contextlib import redirect_stderr, redirect_stdout
import csv
import gzip
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
from test_panel_reader import make_panel


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.web = self.root / "public"
        self.web.mkdir()
        (self.web / "index.html").write_text('<meta name="riceflux-mode" content="static"><div id="root"></div>')
        self.path = self.root / "private.sqlite"
        connection = sqlite3.connect(self.path)
        self.addCleanup(connection.close)
        connection.executescript("""
            CREATE TABLE panels(id TEXT PRIMARY KEY,name TEXT,version TEXT,
                samples INTEGER,variants INTEGER,endpoints INTEGER);
            CREATE TABLE genes(id TEXT PRIMARY KEY,name TEXT,rap TEXT,aliases TEXT);
            CREATE TABLE sites(gene TEXT,panel TEXT,marker_id TEXT,chr TEXT,
                position INTEGER,ref TEXT,alt TEXT,kind TEXT);
            CREATE TABLE effects(gene TEXT,panel TEXT,contrast_id TEXT,trait_name TEXT,
                source_group TEXT,site TEXT,year TEXT,unit TEXT,target_n INTEGER,
                control_n INTEGER,delta REAL,ci95_lower REAL,ci95_upper REAL,
                p_holm REAL,assessment TEXT,reason TEXT,record_json TEXT);
            CREATE TABLE coverage(gene TEXT,panel TEXT,status TEXT,reason TEXT);
            INSERT INTO panels VALUES ('atlas','RiceAtlas','synthetic',20,10,2);
            INSERT INTO panels VALUES ('navi','RiceNavi','synthetic',0,0,0);
            INSERT INTO panels VALUES ('3k','3K Rice Genomes','synthetic',0,0,0);
            INSERT INTO genes VALUES ('G1','Test gene','RAP1','Alias one|名称');
            INSERT INTO genes VALUES ('G2','No estimate','RAP2','literal%_');
            INSERT INTO genes VALUES ('G3','Empty gene','RAP3',NULL);
            INSERT INTO sites VALUES ('G1','RiceAtlas','m1','1',123,'A','T','CDS');
            INSERT INTO effects VALUES ('G1','RiceAtlas','c1','Yield','group','site','2020',
                'g',11,9,-1.5,-3,0.5,0.9,'uncertain','negative estimate retained',
                '{"provenance":"synthetic","extra":{"label":"完整"},
                  "target_label":"target A","control_label":"control T","p_welch":"0.8",
                  "environment_id":"env1","genotype_evidence":"G_chip",
                  "method":"/private/hidden.sqlite"}');
            INSERT INTO effects VALUES ('G1','RiceAtlas','c2','Yield','group','site','2020',
                'g',1,0,NULL,NULL,NULL,NULL,'not_estimable','no controls',NULL);
            INSERT INTO coverage VALUES ('G1','RiceNavi','unavailable','no effects');
            INSERT INTO coverage VALUES ('G2','3K Rice Genomes','no_estimate','未测\t保留');
        """)
        connection.commit()
        self.database = server.Database(self.path)

    def start_http(self, web_root=None, panels=None):
        http = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(
            self.database, self.web if web_root is None else web_root, panels=panels))
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            http.shutdown()
            http.server_close()
            thread.join(timeout=2)

        self.addCleanup(cleanup)
        return http.server_port

    def request(self, port, path, method="GET", binary=False):
        connection = HTTPConnection("127.0.0.1", port, timeout=3)
        self.addCleanup(connection.close)
        connection.request(method, path)
        response = connection.getresponse()
        body = response.read()
        return response.status, dict(response.getheaders()), body if binary else body.decode()

    def test_lookup_preserves_negative_null_and_evidence(self):
        self.assertEqual(len(self.database.panels()["panels"]), 3)
        self.assertEqual(self.database.genes("alias")["genes"][0]["id"], "G1")
        self.assertEqual(self.database.genes("RAP1")["genes"][0]["id"], "G1")
        self.assertEqual(self.database.genes("名称")["genes"][0]["id"], "G1")
        self.assertEqual([row["id"] for row in self.database.genes("%_")["genes"]], ["G2"])
        self.assertEqual(self.database.genes("' OR 1=1 --")["genes"], [])
        self.assertIsNone(self.database.gene("' OR 1=1 --"))
        result = self.database.gene("G1")
        self.assertEqual(result["sites"][0]["position"], 123)
        self.assertEqual(result["effects"][0]["delta"], -1.5)
        self.assertIsNone(result["effects"][1]["delta"])
        self.assertNotIn("record_json", result["effects"][0])
        self.assertEqual(result["effects"][0]["target_label"], "target A")
        self.assertEqual(result["effects"][0]["control_label"], "control T")
        self.assertEqual(result["effects"][0]["environment_id"], "env1")
        self.assertEqual(result["effects"][0]["p_welch"], "0.8")
        self.assertEqual(result["effects"][0]["genotype_evidence"], "G_chip")
        self.assertNotIn("method", result["effects"][0])
        self.assertNotIn("target_label", result["effects"][1])
        self.assertNotIn("gene", result["coverage"][0])
        report = server.report_tsv(self.database.gene("G1", include_record=True))
        rows = list(csv.DictReader(io.StringIO(report), delimiter="\t"))
        self.assertEqual(len(rows), 4)
        context = json.loads(rows[0]["record_json"])
        self.assertEqual(context["extra"]["label"], "完整")
        self.assertEqual(context["genotype_evidence"], "观测分型")
        self.assertEqual(rows[0]["genotype_source"], "观测分型")
        self.assertNotIn("G_chip", report)
        self.assertEqual(rows[1]["assessment"], "not_estimable")
        self.assertEqual(rows[2]["record_type"], "coverage")
        self.assertEqual({key: rows[3][key] for key in ("record_type", *server.SITE_COLUMNS.split(","))},
                         {"record_type": "site", "panel": "RiceAtlas", "marker_id": "m1", "chr": "1",
                          "position": "123", "ref": "A", "alt": "T", "kind": "CDS"})

    def test_panel_registry_and_gene_queries_share_public_and_private_sources(self):
        root = self.root / "data"
        make_panel(root)
        make_panel(root / "private", "internal", "private", "RiceFlux tables 1.3")
        port = self.start_http(panels=server.PanelReader(root))
        status, _, response = self.request(port, "/api/data/panels")
        self.assertEqual(status, 200)
        self.assertEqual({row["id"]: row["scope"] for row in json.loads(response)["panels"]},
                         {"rice3k": "public", "internal": "private"})
        for panel in ("rice3k", "internal"):
            status, _, response = self.request(
                port, f"/api/data/gene?gene=LOC_G1&panel={panel}&sample_id=s1&endpoint_id=e1")
            self.assertEqual(status, 200)
            row = json.loads(response)["rows"][0]
            self.assertEqual(row["calls"], {"m1": "./."})
            self.assertEqual(row["measurements"], {"e1": 0.0})
        status, _, response = self.request(port, "/api/genes?q=LOC_G1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response)["genes"][0]["id"], "LOC_G1")
        self.assertEqual(self.request(port, "/data/panels.json")[0], 404)

    def test_report_without_estimates_has_structured_reason(self):
        for gene_id, expected in (("G2", "未测\t保留"), ("G3", "No effect estimates")):
            report = server.report_tsv(self.database.gene(gene_id, include_record=True))
            rows = list(csv.DictReader(io.StringIO(report), delimiter="\t"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "no_estimate")
            self.assertIn(expected, rows[0]["reason"])

    def test_readonly_and_no_missing_database_creation(self):
        with self.database.connect() as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM genes")
        missing = self.root / "missing.sqlite"
        with self.assertRaises(ValueError):
            server.Database(missing)
        self.assertFalse(missing.exists())

    def test_http_routes_and_export(self):
        port = self.start_http()
        for route, key in (("/api/panels", "panels"), ("/api/genes?q=alias", "genes"),
                           ("/api/gene?gene=G1", "gene")):
            status, headers, body = self.request(port, route)
            self.assertEqual(status, 200)
            self.assertIn(key, json.loads(body))
            self.assertEqual(headers["Cache-Control"], "no-store")
        status, headers, body = self.request(port, "/api/report?gene=G2")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn("no_estimate", body)
        for route, expected in (("/api/gene", 400), ("/api/gene?gene=unknown", 404),
                                ("/api/gene?gene=G1&gene=G2", 400),
                                ("/api/panels?database=/etc/passwd", 400),
                                ("/api/genes?" + "q=a&" * 10, 400),
                                ("/api/genes?q=" + "a" * 201, 400)):
            status, _, body = self.request(port, route)
            self.assertEqual(status, expected)
            self.assertNotIn(str(self.root), body)

    def test_static_allowlist_and_symlink_boundary(self):
        web = self.root / "web"
        web.mkdir()
        (web / "index.html").write_text("<h1>RiceFlux</h1>")
        (web / "styles.css").write_text("body {}")
        (web / "app.js").write_text("console.log('ok')")
        (web / "hidden.html").write_text("secret")
        port = self.start_http(web)
        self.assertEqual(self.request(port, "/")[0], 200)
        self.assertEqual(self.request(port, "/styles.css")[0], 200)
        self.assertEqual(self.request(port, "/app.js")[0], 200)
        for route in ("/private.sqlite", "/web/", "/hidden.html", "/../private.sqlite",
                      "/%2e%2e/private.sqlite", "/api/file?path=/etc/passwd", str(self.path)):
            status, _, body = self.request(port, route)
            self.assertEqual(status, 404)
            self.assertNotIn("SQLite", body)
            self.assertNotIn(str(self.root), body)
        (web / "styles.css").unlink()
        (web / "styles.css").symlink_to(self.path)
        self.assertEqual(self.request(port, "/styles.css")[0], 404)

    def test_original_frontend_assets_and_deep_links(self):
        gzip_body = gzip.compress(b'{"synthetic":true}')
        files = {
            "app.js": b"console.log('service tools')", "tools.js": b"export {}",
            "tools.css": b"dialog {}", "styles.css": b"body {}",
            "tutorial.html": b'<meta name="riceflux-mode" content="static">',
            "tutorial.txt": b"tutorial", "assets/original.js": b"export {}",
            "assets/original.css": b"body {}", "data/example.json": b"{}",
            "datasets/example.tsv.gz": gzip_body, "annotations/example.tsv": b"id\nG1\n",
            "formats/example.json": b"{}", "sources/example.tsv": b"id\nG1\n",
            "prior/index.html": b'<meta name="riceflux-mode" content="static">',
            "core37/health.mjs": b"export {}", "core37/index.html": b"Core37",
            "core37/examples/calls.vcf": b"##fileformat=VCFv4.2",
            "snapshot/index.json.gz": gzip_body,
        }
        for name, body in files.items():
            path = self.web / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        port = self.start_http()
        for path in ("/", "/index.html", "/?view=breeder&lang=en", "/index.html?gene=GS3"):
            with self.subTest(path=path):
                status, headers, body = self.request(port, path)
                self.assertEqual(status, 200)
                self.assertIn('content="service"', body)
                self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
                self.assertEqual(headers["Cache-Control"], "no-cache")
                policy = headers["Content-Security-Policy"]
                self.assertIn("script-src 'self';", policy)
                self.assertIn("connect-src 'self';", policy)
                self.assertIn("style-src 'self' 'unsafe-inline';", policy)
                self.assertNotIn("script-src 'self' 'unsafe-inline'", policy)
        self.assertIn('content="static"', (self.web / "index.html").read_text())
        for path, expected in files.items():
            with self.subTest(path=path):
                status, headers, body = self.request(port, "/" + path + "?v=1", binary=True)
                self.assertEqual(status, 200)
                self.assertEqual(body, expected)
                self.assertEqual(int(headers["Content-Length"]), len(expected))
                if path.endswith((".js", ".mjs")):
                    self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
                if path.endswith(".gz"):
                    self.assertEqual(headers["Content-Type"], "application/gzip")
                    self.assertNotIn("Content-Encoding", headers)
                    self.assertEqual(json.loads(gzip.decompress(body)), {"synthetic": True})

    def test_public_tree_rejects_private_files_traversal_and_symlink_ancestors(self):
        (self.web / "data" / "private").mkdir(parents=True)
        (self.web / "data" / "index.html").write_text("synthetic nested root")
        (self.web / "data" / "private" / "secret.json").write_text("private secret")
        (self.web / "assets").mkdir()
        (self.web / "assets" / ".secret").write_text("private secret")
        (self.web / "secret.js").write_text("private secret")
        (self.web / "assets" / "linked.js").symlink_to(self.path)
        (self.web / "assets" / "outside").symlink_to(self.root, target_is_directory=True)
        (self.web / "assets" / "internal").symlink_to(self.web / "data", target_is_directory=True)
        port = self.start_http()
        for path in ("assets/.secret", "assets/.hidden/file.js", "assets/../secret.js",
                     "assets/%2e%2e/secret.js", "assets/%2fetc/passwd", "assets//file.js",
                     "assets/file.js/", "assets/%00file.js", "assets/%fffile.js",
                     "assets/..%5cprivate.sqlite", "data/private/secret.json", "private_deploy/server.py",
                     "datasets/.git/config", "private.sqlite", "hidden.html",
                     "assets/linked.js", "assets/outside/private.sqlite", "assets/internal/private/secret.json"):
            with self.subTest(path=path):
                status, _, body = self.request(port, "/" + path)
                self.assertEqual(status, 404)
                self.assertNotIn("private secret", body)
                self.assertNotIn(str(self.root), body)
        alias = self.root / "alias"
        alias.symlink_to(self.web, target_is_directory=True)
        for path in (alias, alias / "data", self.root / "missing", self.path):
            with self.subTest(path=path), self.assertRaises(ValueError):
                server.public_web_root(path)

    def test_wsgi_serves_same_shell_without_reading_private_data(self):
        app = server.make_wsgi(self.database, None, None, None, {}, web_root=self.web)
        for method in ("GET", "HEAD"):
            response = {}
            def start(status, headers):
                response.update(status=status, headers=dict(headers))
            body = b"".join(app({"PATH_INFO": "/", "QUERY_STRING": "view=breeder",
                                  "REQUEST_METHOD": method}, start))
            self.assertEqual(response["status"], "200 OK")
            if method == "HEAD":
                self.assertEqual(body, b"")
            else:
                self.assertIn(b'content="service"', body)
        self.assertEqual(server.DEFAULT_WEB_ROOT, Path(server.__file__).absolute().parent.parent / "docs")
        with patch.object(server, "DEFAULT_WEB_ROOT", self.web):
            self.assertEqual(server.public_web_root(), self.web)

    def test_serve_rejects_missing_web_root_before_loading_database(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr), patch.object(server, "Database") as database:
            status = server.main(["serve", "--web-root", str(self.root / "missing")])
        self.assertEqual(status, 1)
        database.assert_not_called()
        self.assertIn("--web-root", stderr.getvalue())

    def test_errors_are_sanitized(self):
        port = self.start_http()
        with patch.object(self.database, "panels", side_effect=sqlite3.OperationalError(str(self.path))):
            status, _, body = self.request(port, "/api/panels")
            self.assertEqual(status, 503)
            self.assertEqual(json.loads(body), {"error": "Data temporarily unavailable."})
        status, _, body = self.request(port, "/api/panels", "POST")
        self.assertEqual(status, 501)
        self.assertNotIn("Python", body)

    def test_cli_json_tsv_and_sanitized_failure(self):
        for command, expected in ((["panels"], "panels"), (["genes", "-q", "alias"], "genes"),
                                  (["gene", "G1"], "gene"), (["report", "G2"], "record_type")):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = server.main(["--database", str(self.path)] + command)
            self.assertEqual(code, 0)
            self.assertIn(expected, stdout.getvalue())
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = server.main(["--database", str(self.root / "missing"), "panels"])
        self.assertEqual(code, 1)
        self.assertNotIn(str(self.root), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
