#!/usr/bin/env python3
"""Shared RiceFlux dashboard, query API and CLI."""

import argparse
from contextlib import closing
import csv
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
from urllib.parse import parse_qs, unquote, urlsplit

from curated_directions import attach_directions, load_curated
from material_health import MaterialHealth
import ontology_evidence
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
GENOTYPE_SOURCE_LABELS = {
    "G_chip": "观测分型",
    "G_projected": "投影或代理分型",
    "G_direct": "目标位点直接检测（来源声明）",
    "G_mixed": "混合来源",
    "G_none": "仅表型",
}
STATIC_FILES = {
    "index.html", "styles.css", "app.js", "tools.js", "tools.css", "riceatlas_health.js",
    "tutorial.html", "tutorial.txt",
}
STATIC_DIRECTORIES = {
    "assets", "data", "datasets", "annotations", "formats", "sources",
    "prior", "core37", "snapshot", "tutorials",
}
DEFAULT_WEB_ROOT = Path(__file__).absolute().parent.parent / "docs"


def public_web_root(path=None):
    root = Path(path).expanduser().absolute() if path is not None else DEFAULT_WEB_ROOT
    if (any(parent.is_symlink() for parent in (root, *root.parents))
            or not root.is_dir() or not (root / "index.html").is_file()
            or (root / "index.html").is_symlink()):
        raise ValueError("Web root must contain index.html and have no symlink components.")
    return root.resolve()


def static_file(web_root, request_path):
    try:
        path = unquote(request_path, errors="strict")
    except UnicodeError:
        return None
    if path == "/":
        path = "/index.html"
    parts = path.removeprefix("/").split("/")
    if (not path.startswith("/") or "\\" in path or "\0" in path
            or any(not part or part.startswith(".") or part.casefold() in {"private", "private_deploy"}
                   for part in parts)):
        return None
    if not (len(parts) == 1 and parts[0] in STATIC_FILES
            or len(parts) > 1 and parts[0] in STATIC_DIRECTORIES):
        return None
    candidate = web_root.joinpath(*parts)
    if (any(parent.is_symlink() for parent in (candidate, *candidate.parents))
            or not candidate.is_file() or not candidate.resolve().is_relative_to(web_root)):
        return None
    content_type = {
        ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8", ".jsonld": "application/ld+json; charset=utf-8",
        ".tsv": "text/tab-separated-values; charset=utf-8", ".gz": "application/gzip",
    }.get(candidate.suffix, mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
    return candidate, content_type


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
    """Keep every effect and show a readable genotyping source in the report."""
    output = io.StringIO(newline="")
    columns = ["record_type", "gene_id", "name", "rap"] + EFFECT_COLUMNS.split(",")
    columns += ["status", "record_json", "genotype_source"]
    columns += ["marker_id", "chr", "position", "ref", "alt", "kind"]
    columns += ["haplotype", "control", "trait", "function", "direction", "judgment", "context", "doi"]
    writer = csv.DictWriter(output, fieldnames=columns, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    identity = {"gene_id": result["gene"]["id"], "name": result["gene"]["name"],
                "rap": result["gene"]["rap"]}
    for effect in result["effects"]:
        record = {**identity, "record_type": "effect", **effect}
        try:
            context = json.loads(effect.get("record_json") or "null")
        except (ValueError, TypeError):
            context = None
        if isinstance(context, dict) and isinstance(context.get("genotype_evidence"), str):
            source = context["genotype_evidence"]
            if source in GENOTYPE_SOURCE_LABELS:
                context["genotype_evidence"] = GENOTYPE_SOURCE_LABELS[source]
                record["record_json"] = json.dumps(context, ensure_ascii=False)
            record["genotype_source"] = context["genotype_evidence"]
        writer.writerow(record)
    for coverage in result["coverage"]:
        writer.writerow({**identity, "record_type": "coverage", **coverage})
    if not result["effects"] and not result["coverage"]:
        writer.writerow({**identity, "record_type": "coverage", "status": "no_estimate",
                         "reason": "No effect estimates or coverage records available."})
    for direction in result["gene"].get("curated_haplotypes", []):
        writer.writerow({**identity, "record_type": "curated_direction", **direction})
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


def lookup_genes(database, scan, panels, query):
    compact = scan is not None and scan.manifest.get("release_kind") == "shortlist"
    result = scan.genes(query) if compact else database.genes(query)
    seen = {gene["id"] for gene in result["genes"]}
    if compact and panels is not None:
        original = [gene for gene in database.genes(query)["genes"] if gene["id"] not in seen]
        result["genes"].extend(original)
        seen.update(gene["id"] for gene in original)
    if panels is not None and query:
        private = sorted(g for g in panels.gene_ids(scope="private")
                         if query.casefold() in g.casefold() and g not in seen)
        result["genes"].extend({"id": gene, "name": gene, "rap": ""} for gene in private)
    return result


def lookup_gene(database, scan, panels, gene_id, curated, include_record=False):
    result = database.gene(gene_id, include_record=include_record)
    if scan is not None and scan.manifest.get("release_kind") == "shortlist":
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
    return attach_directions(result, curated)


def response_headers(body, content_type, filename=None, static=False):
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-cache" if static else "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", "default-src 'self'; script-src 'self'; connect-src 'self'; "
         "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"),
    ]
    if filename:
        headers.append(("Content-Disposition", f'attachment; filename="{filename}"'))
    return headers


def encode_json(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()


def make_router(database, web_root=None, scan=None, panels=None, materials=None, curated=None):
    scan_lock = threading.Lock()
    panel_lock = threading.Lock()
    materials = MaterialHealth(None) if materials is None else materials
    curated = {} if curated is None else curated
    web_root = public_web_root(web_root)

    def route(self):
        if len(self.path) > 8192:
            self.send_json(400, {"error": "Invalid request."})
            return
        try:
            parsed = urlsplit(self.path)
            asset = static_file(web_root, parsed.path)
            if asset is not None:
                candidate, content_type = asset
                body = candidate.read_bytes()
                if parsed.path in ("/", "/index.html"):
                    body = body.replace(b'<meta name="riceflux-mode" content="static">',
                                        b'<meta name="riceflux-mode" content="service">')
                self.send_body(200, body, content_type, static=True)
                return
            params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
        except ValueError:
            self.send_json(400, {"error": "Invalid request."})
            return
        allowed = {"/api/panels": set(), "/api/genes": {"q"},
                   "/api/gene": {"gene"}, "/api/report": {"gene"},
                   "/api/ontology/evidence": {"gene", "evidence_id", "format"},
                   "/api/scan": set(), "/api/scan/gene": {"gene", "panel", "mode"},
                   "/healthz": set(), "/api/materials": {"q", "core_set"},
                   "/api/material": {"sample_id", "core_set"},
                   "/api/data/panels": set(),
                   "/api/data/gene": {"gene", "panel", "sample_id", "endpoint_id", "limit"}}
        if parsed.path not in allowed:
            self.send_json(404, {"error": "Not found."})
            return
        if set(params) - allowed[parsed.path] or any(len(v) != 1 for v in params.values()):
            self.send_json(400, {"error": "Invalid request parameters."})
            return
        if parsed.path == "/healthz":
            self.send_json(200, {"status": "ok"})
        elif parsed.path == "/api/ontology/evidence":
            asset = static_file(web_root, ontology_evidence.PATH)
            if asset is None:
                self.send_json(404, {"error": "V2 evidence is not published for this site."})
                return
            query = {key: values[0] for key, values in params.items() if key != "format"}
            mode = params.get("format", ["json"])[0]
            if (len(query) != 1 or mode not in {"json", "tsv", "coverage-tsv"}
                    or any(not value.strip() or len(value) > 200 for value in query.values())):
                self.send_json(400, {"error": "Provide one gene or evidence ID and a supported format."})
                return
            try:
                result = ontology_evidence.query(asset[0], **query)
            except ontology_evidence.AmbiguousGeneError as error:
                self.send_json(400, {"error": str(error)})
                return
            if not (result["evidence"] or result.get("coverage")):
                self.send_json(404, {"error": "V2 evidence not found."})
            elif mode == "tsv":
                self.send_body(200, ontology_evidence.tsv(result["evidence"]).encode(),
                               "text/tab-separated-values; charset=utf-8", "riceflux_v2_evidence.tsv")
            elif mode == "coverage-tsv":
                self.send_body(200, ontology_evidence.tsv(result.get("coverage", []), coverage=True).encode(),
                               "text/tab-separated-values; charset=utf-8", "riceflux_v2_coverage.tsv")
            else:
                self.send_json(200, result)
        elif parsed.path == "/api/materials":
            query = params.get("q", [""])[0]
            group = params.get("core_set", [""])[0]
            if max(len(query), len(group)) > 200:
                self.send_json(400, {"error": "Invalid material query."})
                return
            self.send_json(200, materials.index(query, group))
        elif parsed.path == "/api/material":
            try:
                result = materials.material(params.get("core_set", [""])[0],
                                            params.get("sample_id", [""])[0])
            except ValueError:
                self.send_json(400, {"error": "Invalid material query."})
                return
            if result is None:
                self.send_json(404, {"error": "Material not found."})
            else:
                self.send_json(200, result)
        elif parsed.path == "/api/data/panels":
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
            self.send_json(200, lookup_genes(database, scan, panels, query))
        else:
            gene_id = params.get("gene", [""])[0]
            if not gene_id.strip() or len(gene_id) > 200:
                self.send_json(400, {"error": "A gene ID is required (maximum 200 characters)."})
                return
            result = lookup_gene(database, scan, panels, gene_id, curated,
                                 include_record=parsed.path == "/api/report")
            if result is None:
                self.send_json(404, {"error": "Gene not found."})
            elif parsed.path == "/api/report":
                safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", gene_id)
                self.send_body(200, report_tsv(result).encode(), "text/tab-separated-values; charset=utf-8",
                               f"riceflux_{safe_id}.tsv")
            else:
                self.send_json(200, result)


    return route


def make_handler(database, web_root=None, scan=None, panels=None, materials=None, curated=None):
    router = make_router(database, web_root, scan, panels, materials, curated)

    class Handler(BaseHTTPRequestHandler):
        server_version = "RiceFlux"
        sys_version = ""
        route = router

        def log_message(self, format_string, *args):
            # Query text can contain material identities.
            pass

        def send_body(self, status, body, content_type, filename=None, static=False):
            self.send_response(status)
            for key, value in response_headers(body, content_type, filename, static):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, payload):
            self.send_body(status, encode_json(payload), "application/json; charset=utf-8")

        def send_error(self, code, message=None, explain=None):
            self.send_json(code, {"error": "Request not supported."})

        def do_GET(self):
            try:
                self.route()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.send_json(503, {"error": "Data temporarily unavailable."})

    return Handler


def make_wsgi(database, scan, panels, materials, curated, web_root=None):
    route = make_router(database, web_root, scan=scan, panels=panels, materials=materials, curated=curated)

    class Response:
        def __init__(self, path):
            self.path = path

        def send_body(self, status, body, content_type, filename=None, static=False):
            self.status = status
            self.body = body
            self.headers = response_headers(body, content_type, filename, static)

        def send_json(self, status, payload):
            self.send_body(status, encode_json(payload), "application/json; charset=utf-8")

    def application(environ, start_response):
        target = environ.get("PATH_INFO", "/")
        query = environ.get("QUERY_STRING", "")
        response = Response(target + ("?" + query if query else ""))
        if environ["REQUEST_METHOD"] not in ("GET", "HEAD"):
            response.send_json(405, {"error": "Request not supported."})
            response.headers.append(("Allow", "GET, HEAD"))
        else:
            try:
                route(response)
            except Exception:
                response.send_json(503, {"error": "Data temporarily unavailable."})
        start_response(f"{response.status} {HTTPStatus(response.status).phrase}", response.headers)
        return [b""] if environ["REQUEST_METHOD"] == "HEAD" else [response.body]

    return application



def main(argv=None, default_data_dir=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="Read-only RiceFlux evidence SQLite override")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir,
                        help="Deployment data directory with databases and portable panels")
    parser.add_argument("--private-data", type=Path, help="Optional private portable panel directory")
    parser.add_argument("--curated", type=Path, help="Published formatted haplotype direction TSV")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Serve the private dashboard and API")
    serve.add_argument("--production", action="store_true", help="Use the Waitress WSGI server")
    serve.add_argument("--bind", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8644)
    serve.add_argument("--scan", type=Path, help="Optional read-only public scan directory or compact SQLite")
    serve.add_argument("--web-root", type=Path,
                       help="Public frontend directory containing index.html (default: repository docs/)")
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
    evidence = commands.add_parser("evidence", help="Query public V2 ontology evidence by gene or evidence ID")
    selector = evidence.add_mutually_exclusive_group(required=True)
    selector.add_argument("--gene")
    selector.add_argument("--evidence-id")
    evidence.add_argument("--format", choices=("json", "tsv", "coverage-tsv"), default="json")
    evidence.add_argument("--web-root", type=Path, help="Site assets (default: repository docs/)")
    material_import = commands.add_parser("material-import", help="Register a completed private material check")
    material_import.add_argument("result", type=Path)
    material_import.add_argument("--name")
    bam_intake = None
    try:
        import bam_intake
    except ModuleNotFoundError as error:
        if error.name != "bam_intake":
            raise
    if bam_intake is not None:
        bam = commands.add_parser("bam-check", help="Call rice target regions from an indexed BAM")
        bam_intake.add_arguments(bam)
        bam.add_argument("--register", action="store_true", help="Publish the completed check to the private material index")
    args = parser.parse_args(argv)
    if args.command == "evidence":
        try:
            asset = static_file(public_web_root(args.web_root), ontology_evidence.PATH)
            if asset is None:
                print("V2 evidence is not published for this site.", file=sys.stderr)
                return 1
            result = ontology_evidence.query(asset[0], gene=args.gene, evidence_id=args.evidence_id)
            if not (result["evidence"] or result.get("coverage")):
                print("V2 evidence not found.", file=sys.stderr)
                return 1
            if args.format == "tsv":
                sys.stdout.write(ontology_evidence.tsv(result["evidence"]))
            elif args.format == "coverage-tsv":
                sys.stdout.write(ontology_evidence.tsv(result.get("coverage", []), coverage=True))
            else:
                print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        except (OSError, ValueError, KeyError):
            print("RiceFlux could not read V2 evidence or the query is invalid.", file=sys.stderr)
            return 1
    if args.command == "serve":
        try:
            args.web_root = public_web_root(args.web_root)
        except (OSError, ValueError):
            print("RiceFlux web root must contain index.html and have no symlink components. "
                  "Copy the public docs/ assets or set serve --web-root.", file=sys.stderr)
            return 1
    try:
        data_dir = args.data_dir
        private_dir = args.private_data or (data_dir / "private" if data_dir else None)
        materials = MaterialHealth(private_dir)
        if args.command == "bam-check":
            if args.register and private_dir is None:
                raise ValueError("Material registration requires a private data directory")
            try:
                status = bam_intake.run(args)
                if status == 0 and args.register:
                    print(json.dumps(materials.register(args.output), ensure_ascii=False))
                return status
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                print(f"RiceFlux BAM intake: {error}", file=sys.stderr)
                return 2
        if args.command == "material-import":
            print(json.dumps(materials.register(args.result, args.name), ensure_ascii=False))
            return 0
        if args.private_data is not None and data_dir is None:
            raise ValueError("Private panel loading requires a deployment data directory")
        database = Database(args.database or (data_dir / "riceflux.sqlite" if data_dir else "riceflux.sqlite"))
        bundled_scan = data_dir / "riceflux_public.sqlite" if data_dir else None
        if data_dir is not None and not (data_dir / "panels.json").is_file():
            raise ValueError("Requested public panel registry is missing")
        panels = PanelReader(data_dir, private_dir) if data_dir is not None else None
        scan_path = getattr(args, "scan", None) or (bundled_scan if bundled_scan and bundled_scan.is_file() else None)
        scan = open_scan(scan_path) if scan_path is not None else None
        default_curated = Path(__file__).resolve().parent.parent / "docs" / "formats" / "haplotype-effects.tsv"
        packaged = data_dir / "haplotype-effects.tsv" if data_dir else None
        curated_path = args.curated or (packaged if packaged and packaged.is_file() else default_curated)
        if args.curated and not curated_path.is_file():
            raise ValueError("Curated directions file is missing")
        curated = load_curated(curated_path)
        if args.command == "serve":
            if args.production:
                try:
                    from waitress import serve as serve_wsgi
                except ModuleNotFoundError:
                    print("Install Waitress to use serve --production.", file=sys.stderr)
                    return 1
                serve_wsgi(make_wsgi(database, scan, panels, materials, curated, args.web_root),
                           host=args.bind, port=args.port, threads=4, connection_limit=100,
                           max_request_body_size=65536, max_request_header_size=32768)
                return 0
            handler = make_handler(database, args.web_root, scan=scan, panels=panels, materials=materials, curated=curated)
            with ThreadingHTTPServer((args.bind, args.port), handler) as server:
                print(f"RiceFlux listening on port {server.server_port}; press Ctrl-C to stop.", file=sys.stderr)
                server.serve_forever()
        elif args.command == "panels":
            result = {"panels": panels.panels()} if panels is not None else database.panels()
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        elif args.command == "genes":
            print(json.dumps(lookup_genes(database, scan, panels, args.query), ensure_ascii=False, allow_nan=False))
        elif args.command == "panel-data":
            if panels is None:
                raise ValueError("Source panel data is not configured")
            result = load_panel_gene(panels, database, args.panel, args.gene,
                                     args.sample_id, args.endpoint_id, args.limit)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        else:
            result = lookup_gene(database, scan, panels, args.gene_id, curated, include_record=args.command == "report")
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
