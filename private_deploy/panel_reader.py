"""Bounded, read-only queries of explicitly registered RiceFlux portable panels.

Only registry-selected archives are opened. Matrix members are streamed and their
SHA256 is checked on decoded bytes; only requested cells are retained in memory.
"""

from contextlib import contextmanager
import gzip
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import stat
import time
from zipfile import ZipFile


REGISTRY_SCHEMA = "RiceFlux deployment panels 1.0"
TABLE_SCHEMAS = {f"RiceFlux tables 1.{n}" for n in range(4)}
ROLES = ("samples", "variants", "environments", "genotypes", "phenotypes")
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_LIMIT = 200
MAX_MARKERS = 2000
MAX_LINE = 8 * 1024 * 1024
MAX_METADATA = 64 * 1024 * 1024
MAX_MATRIX = 2 * 1024 * 1024 * 1024
QUERY_SECONDS = 30
MISSING = {"", ".", "NA", "NaN", "nan", "N/A", "null"}


def _relative(name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError("Invalid relative panel path")
    path = PurePosixPath(name)
    if path.is_absolute() or any(p in ("", ".", "..") for p in name.split("/")):
        raise ValueError("Panel path escapes its directory")
    return path


def _path(root, name):
    relative = _relative(name)
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Panel paths must not contain symlinks")
    if not path.resolve(strict=True).is_relative_to(root):
        raise ValueError("Panel path escapes its directory")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Panel inputs must be regular files")
    if getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0):
        raise ValueError("Panel input is a cloud placeholder")
    return path


def _fingerprint(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(path):
    hashed = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            hashed.update(block)
    return hashed.hexdigest()


@contextmanager
def _stream(bundle, manifest, role):
    name = manifest["files"][role]
    with bundle.open(name) as member:
        if name.endswith(".gz"):
            with gzip.GzipFile(fileobj=member) as stream:
                yield stream
        else:
            yield member


def _lines(bundle, manifest, role, maximum, deadline):
    hashed, size = hashlib.sha256(), 0
    with _stream(bundle, manifest, role) as source:
        while True:
            if time.monotonic() > deadline:
                raise ValueError("Panel query time budget exceeded")
            raw = source.readline(MAX_LINE + 1)
            if not raw:
                break
            size += len(raw)
            if len(raw) > MAX_LINE or size > maximum:
                raise ValueError(f"Panel table exceeds query size budget: {role}")
            hashed.update(raw)
            yield raw.rstrip(b"\r\n")
    if hashed.hexdigest() != manifest["sha256"][role]:
        raise ValueError(f"Decoded panel checksum mismatch: {role}")


def _table(bundle, manifest, role, required, deadline):
    lines = iter(_lines(bundle, manifest, role, MAX_METADATA, deadline))
    header = next(lines, b"").decode("utf-8-sig").split("\t")
    if not required <= set(header) or len(header) != len(set(header)):
        raise ValueError(f"Invalid panel table columns: {role}")
    rows = []
    for raw in lines:
        values = raw.decode("utf-8").split("\t")
        if len(values) != len(header):
            raise ValueError(f"Ragged panel table: {role}")
        rows.append(dict(zip(header, values)))
    return rows


def _unique(rows, key):
    values = [row[key] for row in rows]
    if any(not value for value in values) or len(set(values)) != len(values):
        raise ValueError(f"Duplicate or empty panel identity: {key}")
    return values


class PanelReader:
    """A reader for optional public/private deployment registries.

    An absent registry is allowed. Invalid configured inputs fail closed. An
    archive changed after construction requires a new reader, never stale reuse.
    """

    def __init__(self, data_dir, private_dir=None):
        self._panels = {}
        root = Path(data_dir).absolute()
        private = Path(private_dir).absolute() if private_dir is not None else root / "private"
        self._registry(root, private_only=False)
        if private != root:
            self._registry(private, private_only=True)

    def _registry(self, root, private_only):
        if root.is_symlink():
            raise ValueError("Panel directory must not be a symlink")
        if not (root / "panels.json").exists() and not (root / "panels.json").is_symlink():
            return
        root = root.resolve(strict=True)
        config_path = _path(root, "panels.json")
        if config_path.stat().st_size > 1024 * 1024:
            raise ValueError("Panel registry exceeds size budget")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(config, dict) or config.get("schema") != REGISTRY_SCHEMA or not isinstance(config.get("panels"), list):
            raise ValueError("Invalid deployment panel registry schema")
        for entry in config["panels"]:
            if not isinstance(entry, dict):
                raise ValueError("Invalid deployment panel entry")
            key, scope = entry.get("id"), entry.get("scope")
            if not isinstance(key, str) or not key or key in self._panels:
                raise ValueError("Duplicate or empty deployment panel ID")
            if scope not in ("public", "private") or (private_only and scope != "private"):
                raise ValueError("Invalid deployment panel scope")
            if not isinstance(entry.get("display_name"), str) or not entry["display_name"].strip():
                raise ValueError("Missing deployment panel name")
            if not isinstance(entry.get("sha256"), str) or not SHA256.fullmatch(entry["sha256"]):
                raise ValueError("Invalid deployment panel checksum")
            relative = _relative(entry.get("file"))
            if len(relative.parts) != 2 or relative.parts[0] != "panels" or relative.suffix != ".zip":
                raise ValueError("Archive must be registered as panels/*.zip")
            path = _path(root, entry["file"])
            fingerprint = _fingerprint(path)
            if _digest(path) != entry["sha256"] or fingerprint != _fingerprint(path):
                raise ValueError("Panel archive checksum mismatch")
            with ZipFile(path) as bundle:
                members = bundle.infolist()
                if len(members) != len({m.filename for m in members}):
                    raise ValueError("Duplicate panel archive members")
                for member in members:
                    _relative(member.filename.rstrip("/"))
                    if stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("Panel archive contains a symlink")
                if bundle.getinfo("manifest.json").file_size > 1024 * 1024:
                    raise ValueError("Panel manifest exceeds size budget")
                manifest = json.loads(bundle.read("manifest.json"))
                self._manifest(manifest, key, bundle)
                deadline = time.monotonic() + QUERY_SECONDS
                samples = _table(bundle, manifest, "samples", {"sample_id", "source_group"}, deadline)
                variants = _table(bundle, manifest, "variants", {"marker_id", "gene_id", "chr", "position", "ref", "alt"}, deadline)
                endpoints = _table(bundle, manifest, "environments", {"environment_id", "trait_name", "unit", "site", "year", "assay"}, deadline)
            for rows, role in ((samples, "samples"), (variants, "variants"), (endpoints, "environments")):
                if len(rows) != manifest["counts"][role]:
                    raise ValueError(f"Panel manifest count mismatch: {role}")
            sample_ids = _unique(samples, "sample_id")
            marker_ids = _unique(variants, "marker_id")
            endpoint_ids = _unique(endpoints, "environment_id")
            for row in variants:
                row["position"] = int(row["position"])
                if row["position"] < 1:
                    raise ValueError("Invalid variant position")
            self._panels[key] = dict(root=root, entry=entry, path=path, fingerprint=fingerprint,
                                     manifest=manifest, samples=samples, variants=variants,
                                     endpoints=endpoints, sample_ids=sample_ids,
                                     marker_ids=marker_ids, endpoint_ids=endpoint_ids)

    @staticmethod
    def _manifest(m, key, bundle):
        if not isinstance(m, dict) or m.get("schema") not in TABLE_SCHEMAS or m.get("id") != key:
            raise ValueError("Invalid portable panel schema or ID")
        if not isinstance(m.get("version"), str) or not m["version"]:
            raise ValueError("Missing portable panel version")
        for field in ("files", "sha256", "counts"):
            if not isinstance(m.get(field), dict):
                raise ValueError(f"Missing portable panel {field}")
        for role in ROLES:
            name, hashed = m["files"].get(role), m["sha256"].get(role)
            _relative(name)
            if name not in bundle.namelist() or not isinstance(hashed, str) or not SHA256.fullmatch(hashed):
                raise ValueError(f"Missing portable panel file or checksum: {role}")
        if len({m["files"][role] for role in ROLES}) != len(ROLES):
            raise ValueError("Portable panel roles must have distinct files")
        for role in ("samples", "variants", "environments"):
            if type(m["counts"].get(role)) is not int or m["counts"][role] < 0:
                raise ValueError("Invalid portable panel count")

    def _unchanged(self, panel):
        path = _path(panel["root"], panel["entry"]["file"])
        if _fingerprint(path) != panel["fingerprint"]:
            raise ValueError("Panel archive changed; reload the reader")

    @staticmethod
    def _summary(panel):
        m, e = panel["manifest"], panel["entry"]
        return dict(id=m["id"], name=e["display_name"], scope=e["scope"], version=m["version"],
                    samples=m["counts"]["samples"], variants=m["counts"]["variants"], endpoints=m["counts"]["environments"])

    def panels(self):
        for panel in self._panels.values():
            self._unchanged(panel)
        return [self._summary(panel) for panel in self._panels.values()]

    def gene_ids(self, scope=None):
        if scope not in (None, "public", "private"):
            raise ValueError("Invalid panel scope")
        for panel in self._panels.values():
            self._unchanged(panel)
        return sorted({row["gene_id"] for p in self._panels.values()
                       if scope is None or p["entry"]["scope"] == scope
                       for row in p["variants"] if row["gene_id"]})

    @staticmethod
    def _matrix(bundle, panel, role, selected_columns, selected_samples, deadline):
        lines = iter(_lines(bundle, panel["manifest"], role, MAX_MATRIX, deadline))
        header = next(lines, b"").decode("utf-8-sig").split("\t")
        expected = panel["marker_ids" if role == "genotypes" else "endpoint_ids"]
        if header[0] != "sample_id" or len(header) != len(expected) + 1 or set(header[1:]) != set(expected):
            raise ValueError(f"Panel matrix axis mismatch: {role}")
        positions = [(i, col) for i, col in enumerate(header) if col in selected_columns]
        roster, seen, result = set(panel["sample_ids"]), set(), {}
        for raw in lines:
            sample = raw.partition(b"\t")[0].decode("utf-8")
            if sample not in roster or sample in seen or raw.count(b"\t") != len(header) - 1:
                raise ValueError(f"Panel matrix sample axis or row width mismatch: {role}")
            seen.add(sample)
            if sample in selected_samples:
                values = raw.split(b"\t")
                result[sample] = {col: values[i].decode("utf-8") for i, col in positions}
        if role == "genotypes" and seen != roster:
            raise ValueError("Panel genotype sample coverage mismatch")
        return result

    def gene(self, panel_id, gene_id, marker_ids=None, sample_id=None, endpoint_id=None, limit=30):
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"Panel query limit must be 1–{MAX_LIMIT}")
        if not isinstance(gene_id, str) or not gene_id or len(gene_id) > 256:
            raise ValueError("Invalid raw gene ID")
        if panel_id not in self._panels:
            raise ValueError("Unknown panel")
        panel = self._panels[panel_id]
        self._unchanged(panel)
        if sample_id is not None and sample_id not in panel["sample_ids"]:
            raise ValueError("Unknown panel sample")
        if endpoint_id is not None and endpoint_id not in panel["endpoint_ids"]:
            raise ValueError("Unknown panel endpoint")
        if marker_ids is not None and (not isinstance(marker_ids, (list, tuple, set)) or len(marker_ids) > MAX_MARKERS or any(not isinstance(v, str) for v in marker_ids)):
            raise ValueError("Invalid marker ID selection")
        wanted = set(marker_ids) if marker_ids is not None else None
        variants = [v for v in panel["variants"] if (v["marker_id"] in wanted if wanted is not None else v["gene_id"] == gene_id)]
        if len(variants) > MAX_MARKERS:
            raise ValueError("Gene has too many markers; select exact marker IDs")
        samples = [s for s in panel["samples"] if sample_id is None or s["sample_id"] == sample_id]
        endpoints = [e for e in panel["endpoints"] if endpoint_id is None or e["environment_id"] == endpoint_id]
        result = dict(panel=self._summary(panel), gene_id=gene_id,
                      markers=[{k: v[k] for k in ("marker_id", "chr", "position", "ref", "alt")} for v in variants],
                      endpoints=[{k: e[k] for k in ("environment_id", "trait_name", "unit", "site", "year", "assay")} for e in endpoints],
                      unavailable_marker_ids=sorted((wanted or set()) - set(panel["marker_ids"])),
                      rows=[], returned=0, matched_samples=len(samples) if variants else 0,
                      total_samples=len(panel["samples"]), status="available" if variants else "no_registered_sites")
        if not variants:
            return result
        selected = samples[:limit]
        selected_ids = {s["sample_id"] for s in selected}
        deadline = time.monotonic() + QUERY_SECONDS
        with ZipFile(panel["path"]) as bundle:
            calls = self._matrix(bundle, panel, "genotypes", {v["marker_id"] for v in variants}, selected_ids, deadline)
            measurements = self._matrix(bundle, panel, "phenotypes", {e["environment_id"] for e in endpoints}, selected_ids, deadline)
        self._unchanged(panel)
        for sample in selected:
            key = sample["sample_id"]
            observed = {}
            for endpoint in endpoints:
                eid = endpoint["environment_id"]
                raw = measurements.get(key, {}).get(eid)
                if raw is None or raw in MISSING:
                    observed[eid] = None
                    continue
                try:
                    number = float(raw)
                    observed[eid] = number if math.isfinite(number) else None
                except ValueError:
                    observed[eid] = raw
            result["rows"].append(dict(sample_id=key, source_group=sample["source_group"],
                                       calls=calls.get(key, {}), measurements=observed))
        result["returned"] = len(result["rows"])
        return result
