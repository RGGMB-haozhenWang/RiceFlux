#!/usr/bin/env python3
"""RiceFlux private, read-only SQLite API and CLI. No third-party packages."""

import argparse
from contextlib import closing
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import threading
from urllib.parse import parse_qs, urlsplit

from panel_reader import PanelReader
from scan_reader import GENE_ID, MODES, PANELS, open_scan


PANEL_COLUMNS = "id,name,version,samples,variants,endpoints"
GENE_COLUMNS = "id,name,rap"
SITE_COLUMNS = "panel,marker_id,chr,position,ref,alt,kind"
EFFECT_COLUMNS = (
    "panel,contrast_id,trait_name,source_group,site,year,unit,target_n,control_n,"
    "delta,ci95_lower,ci95_upper,p_holm,assessment,reason"
)
COVERAGE_COLUMNS = "panel,status,reason"
EFFECT_CONTEXT_KEYS = (
    "target_label", "control_label", "p_welch", "environment_id",
    "genotype_method", "genotype_evidence", "method",
)
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class Database:
    def __init__(self, path):
        path = Path(path).expanduser().resolve()
        if not path.is_file():
            raise ValueError("Database is unavailable.")
        self.uri = path.as_uri() + "?mode=ro"
        with closing(self.connect()) as connection:
            for table, columns in (
                ("panels", PANEL_COLUMNS),
                ("genes", GENE_COLUMNS + ",aliases"),
                ("sites", "gene," + SITE_COLUMNS),
                ("effects", "gene," + EFFECT_COLUMNS + ",record_json"),
                ("coverage", "gene," + COVERAGE_COLUMNS),
            ):
                connection.execute(f"SELECT {columns} FROM {table} LIMIT 0")

    def connect(self):
        connection = sqlite3.connect(self.uri, uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def panels(self):
        with closing(self.connect()) as connection:
            return {"panels": [dict(row) for row in connection.execute(
                f"SELECT {PANEL_COLUMNS} FROM panels ORDER BY id"
            )]}

    def genes(self, query=""):
        query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with closing(self.connect()) as connection:
            rows = connection.execute(
                f"SELECT {GENE_COLUMNS} FROM genes WHERE "
                "id LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR "
                "rap LIKE ? ESCAPE '\\' OR aliases LIKE ? ESCAPE '\\' ORDER BY id",
                (f"%{query}%",) * 4,
            )
            return {"genes": [dict(row) for row in rows]}

    def gene(self, gene_id, include_record=False):
        with closing(self.connect()) as connection:
            connection.execute("BEGIN")
            gene = connection.execute(
                f"SELECT {GENE_COLUMNS} FROM genes WHERE id = ?", (gene_id,)
            ).fetchone()
            if gene is None:
                return None
            result = {"gene": dict(gene)}
            for table, columns, order in (
                ("sites", SITE_COLUMNS, "panel,chr,position,marker_id"),
                ("effects", EFFECT_COLUMNS + ",record_json",
                 "panel,contrast_id,trait_name,source_group,site,year"),
                ("coverage", COVERAGE_COLUMNS, "panel,status,reason"),
            ):
                result[table] = [dict(row) for row in connection.execute(
                    f"SELECT {columns} FROM {table} WHERE gene = ? ORDER BY {order}",
                    (gene_id,),
                )]
            if not include_record:
                for effect in result["effects"]:
                    raw = effect.pop("record_json")
                    try:
                        context = json.loads(raw) if raw else {}
                    except (ValueError, TypeError):
                        context = {}
                    if isinstance(context, dict):
                        for key in EFFECT_CONTEXT_KEYS:
                            value = context.get(key)
                            if key in context and isinstance(value, (str, int, float, bool, type(None))):
                                if not isinstance(value, str) or not value.startswith(("/", "file://")):
                                    effect[key] = value
            return result


def report_tsv(result):
    """Keep every effect, including null/negative estimates and raw evidence."""
    output = io.StringIO(newline="")
    columns = ["record_type", "gene_id", "name", "rap"] + EFFECT_COLUMNS.split(",")
    columns += ["status", "record_json"]
    columns += ["marker_id", "chr", "position", "ref", "alt", "kind"]
    writer = csv.DictWriter(output, fieldnames=columns, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    identity = {"gene_id": result["gene"]["id"], "name": result["gene"]["name"],
                "rap": result["gene"]["rap"]}
    for effect in result["effects"]:
        writer.writerow({**identity, "record_type": "effect", **effect})
    for coverage in result["coverage"]:
        writer.writerow({**identity, "record_type": "coverage", **coverage})
    if not result["effects"] and not result["coverage"]:
        writer.writerow({**identity, "record_type": "coverage", "status": "no_estimate",
                         "reason": "No effect estimates or coverage records available."})
    for site in result["sites"]:
        writer.writerow({**identity, "record_type": "site", **site})
    return output.getvalue()


def load_panel_gene(panels, database, panel_id, gene_id, sample_id=None, endpoint_id=None, limit=30):
    panel = next((entry for entry in panels.panels() if entry["id"] == panel_id), None)
    if panel is None:
        raise ValueError("Unknown panel")
    evidence = database.gene(gene_id)
    marker_ids = [row["marker_id"] for row in (evidence or {}).get("sites", [])
                  if panel["scope"] == "public"
                  and row["panel"] == panel["name"] and row["position"] is not None]
    return panels.gene(panel_id, gene_id, marker_ids=marker_ids or None,
                       sample_id=sample_id, endpoint_id=endpoint_id, limit=limit)


def make_handler(database, web_root=None, scan=None, panels=None):
    scan_lock = threading.Lock()
    panel_lock = threading.Lock()
    compact = scan is not None and scan.manifest.get("release_kind") == "shortlist"
    web_root = Path(web_root) if web_root is not None else Path(__file__).parent / "web"

    class Handler(BaseHTTPRequestHandler):
        server_version = "RiceFlux"
        sys_version = ""

        def log_message(self, format_string, *args):
            # Query text may be private; omit URLs and client-supplied text from logs.
            pass

        def send_body(self, status, body, content_type, filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, payload):
            self.send_body(status, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(),
                           "application/json; charset=utf-8")

        def send_error(self, code, message=None, explain=None):
            self.send_json(code, {"error": "Request not supported."})

        def do_GET(self):
            try:
                self.route()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.send_json(503, {"error": "Data temporarily unavailable."})

        def route(self):
            if len(self.path) > 8192:
                self.send_json(400, {"error": "Invalid request."})
                return
            try:
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
            except ValueError:
                self.send_json(400, {"error": "Invalid request."})
                return
            if parsed.path in STATIC_FILES and not params:
                filename, content_type = STATIC_FILES[parsed.path]
                candidate = web_root / filename
                if web_root.is_symlink() or candidate.is_symlink() or not candidate.is_file():
                    self.send_json(404, {"error": "Not found."})
                    return
                self.send_body(200, candidate.read_bytes(), content_type)
                return
            allowed = {"/api/panels": set(), "/api/genes": {"q"},
                       "/api/gene": {"gene"}, "/api/report": {"gene"},
                       "/api/scan": set(), "/api/scan/gene": {"gene", "panel", "mode"},
                       "/api/data/panels": set(),
                       "/api/data/gene": {"gene", "panel", "sample_id", "endpoint_id", "limit"}}
            if parsed.path not in allowed:
                self.send_json(404, {"error": "Not found."})
                return
            if set(params) - allowed[parsed.path] or any(len(v) != 1 for v in params.values()):
                self.send_json(400, {"error": "Invalid request parameters."})
                return
            if parsed.path == "/api/data/panels":
                self.send_json(200, {"panels": panels.panels() if panels is not None else []})
            elif parsed.path == "/api/data/gene":
                if panels is None:
                    self.send_json(404, {"error": "Source panel data is not configured."})
                    return
                gene_id = params.get("gene", [""])[0]
                panel_id = params.get("panel", [""])[0]
                sample_id = params.get("sample_id", [""])[0] or None
                endpoint_id = params.get("endpoint_id", [""])[0] or None
                if not gene_id or not panel_id or max(map(len, (gene_id, panel_id, sample_id or "", endpoint_id or ""))) > 200:
                    self.send_json(400, {"error": "Invalid source panel parameters."})
                    return
                try:
                    limit = int(params.get("limit", ["30"])[0])
                    if not 1 <= limit <= 100:
                        raise ValueError("Invalid row limit")
                except ValueError:
                    self.send_json(400, {"error": "Invalid row limit."})
                    return
                try:
                    with panel_lock:
                        payload = load_panel_gene(panels, database, panel_id, gene_id,
                                                  sample_id, endpoint_id, limit)
                except ValueError:
                    self.send_json(400, {"error": "Source panel, material or endpoint could not be read."})
                    return
                self.send_json(200, payload)
            elif parsed.path == "/api/scan":
                payload = {"enabled": scan is not None}
                if scan is not None:
                    payload.update(status=scan.manifest["status"], gene_count=scan.manifest["gene_count"],
                                   release_kind=scan.manifest.get("release_kind", "full"),
                                   row_limit=100,
                                   panels=[{"id": key, "version": scan.manifest["panels"][key]["version"]}
                                           for key in PANELS])
                self.send_json(200, payload)
            elif parsed.path == "/api/scan/gene":
                if scan is None:
                    self.send_json(404, {"error": "Public scan is not configured."})
                    return
                gene_id = params.get("gene", [""])[0]
                panel = params.get("panel", [""])[0]
                mode = params.get("mode", ["locus_effects"])[0]
                if not GENE_ID.fullmatch(gene_id) or panel not in PANELS or mode not in MODES:
                    self.send_json(400, {"error": "Invalid gene, panel, or mode."})
                    return
                with scan_lock:
                    result = scan.gene(gene_id, panel, mode=mode, limit=100)
                result["integrity"]["shards_checked"] = len(result["integrity"]["shards_checked"])
                self.send_json(200, result)
            elif parsed.path == "/api/panels":
                self.send_json(200, database.panels())
            elif parsed.path == "/api/genes":
                query = params.get("q", [""])[0]
                if len(query) > 200:
                    self.send_json(400, {"error": "Search query is too long."})
                    return
                result = scan.genes(query) if compact else database.genes(query)
                aliases = {gene["id"] for gene in result["genes"]}
                if panels is not None:
                    if compact:
                        original = [gene for gene in database.genes(query)["genes"] if gene["id"] not in aliases]
                        result["genes"].extend(original)
                        aliases.update(gene["id"] for gene in original)
                    if query:
                        genes = sorted(g for g in panels.gene_ids(scope="private")
                                       if query.casefold() in g.casefold() and g not in aliases)
                        result["genes"].extend({"id": gene, "name": gene, "rap": ""} for gene in genes)
                self.send_json(200, result)
            else:
                gene_id = params.get("gene", [""])[0]
                if not gene_id.strip() or len(gene_id) > 200:
                    self.send_json(400, {"error": "A gene ID is required (maximum 200 characters)."})
                    return
                result = database.gene(gene_id, include_record=parsed.path == "/api/report")
                if compact:
                    reference = scan.reference(gene_id)
                    if reference is not None:
                        if result is None:
                            result = {"gene": reference, "sites": [], "effects": [], "coverage": []}
                        else:
                            result["gene"].update(reference)
                        result["release_kind"] = "shortlist"
                if result is None and panels is not None and gene_id in panels.gene_ids(scope="private"):
                    result = {"gene": {"id": gene_id, "name": gene_id, "rap": ""},
                              "sites": [], "effects": [], "coverage": []}
                if result is None:
                    self.send_json(404, {"error": "Gene not found."})
                elif parsed.path == "/api/report":
                    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", gene_id)
                    self.send_body(200, report_tsv(result).encode(), "text/tab-separated-values; charset=utf-8",
                                   f"riceflux_{safe_id}.tsv")
                else:
                    self.send_json(200, result)

    return Handler


def main(argv=None, default_data_dir=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="Read-only RiceFlux evidence SQLite override")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir,
                        help="Deployment data directory with databases and portable panels")
    parser.add_argument("--private-data", type=Path, help="Optional private portable panel directory")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Serve the private dashboard and API")
    serve.add_argument("--bind", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8644)
    serve.add_argument("--scan", type=Path, help="Optional read-only public scan directory or compact SQLite")
    commands.add_parser("panels", help="List panels as JSON")
    genes = commands.add_parser("genes", help="Search stable IDs, names, RAP IDs and aliases as JSON")
    genes.add_argument("--query", "-q", default="")
    calls = commands.add_parser("panel-data", help="Query source genotypes and measured phenotypes")
    calls.add_argument("--panel", required=True)
    calls.add_argument("--gene", required=True)
    calls.add_argument("--sample-id")
    calls.add_argument("--endpoint-id")
    calls.add_argument("--limit", type=int, choices=range(1, 101), metavar="1-100", default=30)
    for name in ("gene", "report"):
        command = commands.add_parser(name, help="Export gene JSON" if name == "gene" else "Export evidence TSV")
        command.add_argument("gene_id")
    args = parser.parse_args(argv)
    try:
        data_dir = args.data_dir
        if args.private_data is not None and data_dir is None:
            raise ValueError("Private panel loading requires a deployment data directory")
        database = Database(args.database or (data_dir / "riceflux.sqlite" if data_dir else "riceflux.sqlite"))
        bundled_scan = data_dir / "riceflux_public.sqlite" if data_dir else None
        private_dir = args.private_data or (data_dir / "private" if data_dir else None)
        if args.private_data is not None and not (args.private_data / "panels.json").is_file():
            raise ValueError("Requested private panel registry is missing")
        if data_dir is not None and not (data_dir / "panels.json").is_file():
            raise ValueError("Requested public panel registry is missing")
        panels = PanelReader(data_dir, private_dir) if data_dir is not None else None
        if args.command == "serve":
            scan_path = args.scan or (bundled_scan if bundled_scan is not None and bundled_scan.is_file() else None)
            scan = open_scan(scan_path) if scan_path is not None else None
            with ThreadingHTTPServer((args.bind, args.port), make_handler(database, scan=scan, panels=panels)) as server:
                print(f"RiceFlux listening on port {server.server_port}; press Ctrl-C to stop.", file=sys.stderr)
                server.serve_forever()
        elif args.command == "panels":
            result = {"panels": panels.panels()} if panels is not None else database.panels()
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        elif args.command == "genes":
            print(json.dumps(database.genes(args.query), ensure_ascii=False, allow_nan=False))
        elif args.command == "panel-data":
            if panels is None:
                raise ValueError("Source panel data is not configured")
            result = load_panel_gene(panels, database, args.panel, args.gene,
                                     args.sample_id, args.endpoint_id, args.limit)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        else:
            result = database.gene(args.gene_id, include_record=args.command == "report")
            if result is None:
                print("Gene not found.", file=sys.stderr)
                return 1
            if args.command == "report":
                sys.stdout.write(report_tsv(result))
            else:
                print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except KeyboardInterrupt:
        return 0
    except (OSError, sqlite3.Error, ValueError):
        print("RiceFlux could not read the database or start the server.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
