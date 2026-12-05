#!/usr/bin/env python3
"""Export the RiceFlux workbench and approved public shortlist for GitHub Pages.

Example: python3 private_deploy/publish_pages.py --out-dir /path/to/new-directory
Reads the public SQLite and published curated directions, never deployment DATA or private panels.
"""

import argparse
import gzip
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import time

from scan_reader import CompactScanReader, GENE_ID, MODES, PANELS, digest
from curated_directions import attach_directions, load_curated


ROOT = Path(__file__).resolve().parent.parent
PUBLIC_SITE = ROOT / 'docs'
PUBLIC_ASSETS = ('assets', 'data', 'datasets', 'annotations', 'formats', 'sources',
                 'prior', 'core37', 'tutorial.html', 'tutorial.txt')
DEFAULT_SCAN = ROOT / "public_scan/20261205_5000/riceflux_public.sqlite"
GENES_PER_SHARD = 80
STATIC_META = '<meta name="riceflux-mode" content="static">'


def write_bytes(path, content):
    partial = path.with_name(path.name + ".partial")
    with partial.open("xb") as output:
        output.write(content)
    partial.replace(path)


def write_json(path, payload):
    write_bytes(path, (json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                  separators=(",", ":")) + "\n").encode("utf-8"))


def demo_materials(out, genes):
    """Handwritten UI examples, never derived from sample-level research data."""
    core_id = "synthetic_demo"
    selected = [gene for gene in genes if gene["id"] in ("Os03g0407400", "Os01g0883800")]
    if not selected:
        selected = genes[:2]
    core_genes = [{"gene_id": gene["id"], "name": gene["name"]} for gene in selected]
    (out / "snapshot/materials").mkdir()
    materials = []
    for status, label in (("reference", "参考型"), ("carrier", "携带型"), ("unknown", "未知型")):
        sample_id = "SYNTHETIC_DEMO_" + status.upper()
        name = "合成演示 · " + label + "（非真实材料）"
        filename = "snapshot/materials/" + sample_id + ".json"
        write_json(out / filename, {
            "schema": "riceflux.target-calls.v1", "core_set": core_id,
            "sample_id": sample_id, "name": name, "assembly": "synthetic_example_not_measured",
            "provenance": "Synthetic UI example only; no sequencing, genotype, phenotype, 240-list or Core37 data.",
            "genes": [{**gene, "variants": [], "haplotypes": [{
                "haplotype": "合成目标型示例（无真实分型）", "trait": "合成性状示例",
                "function": "仅演示界面状态，无生物学结论", "direction": "未登记方向",
                "status": status,
            }]} for gene in core_genes],
        })
        materials.append({"sample_id": sample_id, "core_set": core_id, "name": name, "file": filename})
    return {"core_sets": [{"id": core_id, "name": "合成演示集（非240清单／非Core37）",
                            "genes": core_genes}], "materials": materials}


def workbench_assets(web_root):
    """Compose the released shell and the two native tools on one page."""
    web_root = Path(web_root)
    original = (web_root / "original.html").read_text(encoding="utf-8")
    tools = (web_root / "index.html").read_text(encoding="utf-8")
    if original.count("</head>") != 1 or original.count("</body>") != 1:
        raise ValueError("RiceFlux shell must have one head and body")
    head = """<link rel="stylesheet" href="./tools.css">
<script defer src="./app.js"></script>
<script defer src="./tools.js"></script>"""
    dialog = """<dialog id="riceflux-tool-dialog" class="riceflux-tool-dialog" aria-labelledby="riceflux-tool-title">
  <header>
    <h2 id="riceflux-tool-title">数据查询</h2>
    <button id="riceflux-tool-close" type="button" aria-label="关闭">×</button>
  </header>
  <div id="riceflux-tool-mount"></div>
</dialog>
<template id="riceflux-tool-template">
""" + tools + """</template>
"""
    page = original.replace("</head>", STATIC_META + "\n" + head + "\n</head>")
    page = page.replace("</body>", dialog + "</body>")
    assets = {name: (web_root / name).read_bytes()
              for name in ("app.js", "tools.js", "styles.css", "tools.css")}
    assets["index.html"] = page.encode("utf-8")
    return assets


def copy_public_assets(source, out):
    for name in PUBLIC_ASSETS:
        path = Path(source) / name
        if path.is_symlink() or (path.is_dir() and any(child.is_symlink() for child in path.rglob("*"))):
            raise ValueError("Public asset directory must not contain symlinks")
        if path.is_dir():
            shutil.copytree(path, out / name)
        elif path.is_file():
            shutil.copyfile(path, out / name)



def publish(scan, out_dir, web_root=None, curated_path=None, base_site=None):
    started = time.monotonic()
    reader = CompactScanReader(scan)
    source_hash = digest(reader.path)
    curated = load_curated(curated_path if curated_path is not None
                           else ROOT / "docs/formats/haplotype-effects.tsv")
    genes = reader.genes()["genes"]
    gene_ids = [gene["id"] for gene in genes]
    if (len(genes) != reader.manifest["gene_count"] or len(set(gene_ids)) != len(genes)
            or any(not GENE_ID.fullmatch(gene_id) for gene_id in gene_ids)):
        raise ValueError("Invalid public gene axis")
    web_root = Path(web_root) if web_root is not None else Path(__file__).parent / "web"
    assets = workbench_assets(web_root)
    out = Path(out_dir).expanduser().absolute()
    out = out.parent.resolve(strict=True) / out.name
    if reader.path.is_relative_to(out):
        raise ValueError("Output cannot contain the source scan")
    out.mkdir()  # Exclusive directory: never overwrite a previous release.
    copy_public_assets(PUBLIC_SITE if base_site is None else base_site, out)
    (out / "snapshot/genes").mkdir(parents=True)
    for name, content in assets.items():
        write_bytes(out / name, content)
    write_bytes(out / ".nojekyll", b"")
    for start in range(0, len(gene_ids), GENES_PER_SHARD):
        shard_id = start // GENES_PER_SHARD
        entries = {}
        for gene in genes[start:start + GENES_PER_SHARD]:
            gene_id = gene["id"]
            reference = reader.reference(gene_id)
            if reference is None:
                raise ValueError("Missing public gene reference")
            scans = {}
            for panel in PANELS:
                scans[panel] = {}
                for mode in MODES:
                    payload = reader.gene(gene_id, panel, mode=mode, limit=100)
                    payload["integrity"]["shards_checked"] = len(payload["integrity"]["shards_checked"])
                    scans[panel][mode] = payload
            evidence = attach_directions({"gene": reference, "sites": [], "effects": [],
                                          "coverage": [], "release_kind": "shortlist"}, curated)
            entries[gene_id] = {"gene": evidence, "scans": scans}
        payload = json.dumps(entries, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        write_bytes(out / "snapshot/genes" / f"{shard_id}.json.gz", gzip.compress(payload, mtime=0))
    indexed_genes = [dict(gene, shard=i // GENES_PER_SHARD) for i, gene in enumerate(genes)]
    panels = []
    for panel_id in sorted(PANELS):
        panel = reader.manifest["panels"][panel_id]
        panels.append({"id": panel_id, "name": panel["name"], "version": panel["version"],
                       "samples": panel.get("roster"), "variants": panel.get("variants"),
                       "endpoints": panel.get("endpoints")})
    if digest(reader.path) != source_hash:
        raise ValueError("Public source changed while exporting; output is incomplete")
    index = {
        "panels": panels, "genes": indexed_genes,
        "scan": {"enabled": True, "status": reader.manifest["status"],
                 "gene_count": reader.manifest["gene_count"], "release_kind": "shortlist",
                 "row_limit": 100,
                 "panels": [{"id": panel, "version": reader.manifest["panels"][panel]["version"]}
                            for panel in PANELS]},
        "materials": demo_materials(out, genes),
    }
    index_bytes = json.dumps(index, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    write_bytes(out / "snapshot/index.json.gz", gzip.compress(index_bytes, mtime=0))
    return {"genes": len(genes), "panels": len(PANELS), "modes": len(MODES),
            "scan_payloads": len(genes) * len(PANELS) * len(MODES),
            "bytes": sum(path.stat().st_size for path in out.rglob("*") if path.is_file()),
            "source_sha256": source_hash, "seconds": round(time.monotonic() - started, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="New directory; existing paths are refused")
    parser.add_argument("--scan", type=Path, default=DEFAULT_SCAN, help="Approved compact public SQLite")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(publish(args.scan, args.out_dir), ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Public snapshot export failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
