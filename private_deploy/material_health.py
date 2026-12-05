"""Local, versioned material health results and core gene lists."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3


SCHEMA = "riceflux.target-calls.v1"
MAX_BYTES = 32 * 1024 * 1024
EVIDENCE_TYPES = frozenset(("literature_genotype", "phenotype", "inference"))


def identity(value):
    return (isinstance(value, str) and 0 < len(value) <= 200
            and not any(ord(char) < 32 for char in value))


def validate(result):
    if not isinstance(result, dict) or result.get("schema") != SCHEMA:
        raise ValueError("Unrecognized material health report")
    if not all(identity(result.get(key)) for key in ("core_set", "sample_id", "assembly")):
        raise ValueError("Invalid material or reference identity")
    genes = result.get("genes")
    if not isinstance(genes, list) or not genes:
        raise ValueError("Material health report needs a gene list")
    seen = set()
    for gene in genes:
        if not isinstance(gene, dict) or not identity(gene.get("gene_id")) or gene["gene_id"] in seen:
            raise ValueError("Invalid or duplicate material gene identity")
        seen.add(gene["gene_id"])
        if not isinstance(gene.get("haplotypes"), list) or not isinstance(gene.get("variants"), list):
            raise ValueError("Material gene needs haplotypes and variants arrays")
        if any(not isinstance(hap, dict) or hap.get("status") not in
               ("carrier", "reference", "unknown", "other") for hap in gene["haplotypes"]):
            raise ValueError("Unknown haplotype status")
        evidence = gene.get("evidence_items", [])
        if not isinstance(evidence, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("type"), str)
            or item.get("type") not in EVIDENCE_TYPES
            or not all(isinstance(item.get(key), str) and item[key].strip()
                       for key in ("scope", "finding", "source"))
            or ("url" in item and not isinstance(item["url"], str))
            for item in evidence
        ):
            raise ValueError("Invalid scoped material evidence")
    return result


class MaterialHealth:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve() if root else None

    @property
    def path(self):
        return self.root / "material_health.sqlite"

    def _read(self):
        if self.root is None or not self.path.is_file():
            return None
        if self.path.is_symlink():
            raise ValueError("Material database must be a regular local file")
        return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5)

    def _sets(self):
        if self.root is None:
            return {}
        catalog = self.root / "core_sets.json"
        if not catalog.is_file():
            return {}
        if catalog.is_symlink() or catalog.stat().st_size > MAX_BYTES:
            raise ValueError("Invalid core set catalog")
        payload = json.loads(catalog.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema") != "riceflux.core-sets.v1":
            raise ValueError("Invalid core set catalog schema")
        sets = {}
        if not isinstance(payload.get("core_sets"), list):
            raise ValueError("Core set catalog needs a list")
        for item in payload["core_sets"]:
            if not isinstance(item, dict) or not identity(item.get("id")) or item["id"] in sets:
                raise ValueError("Invalid or duplicate core set identity")
            if not identity(item.get("name")) or not isinstance(item.get("genes"), list):
                raise ValueError("Core set needs a name and genes")
            genes = {}
            for gene in item["genes"]:
                if not isinstance(gene, dict) or not identity(gene.get("gene_id")) or gene["gene_id"] in genes:
                    raise ValueError("Invalid or duplicate core set gene")
                genes[gene["gene_id"]] = {"gene_id": gene["gene_id"], "name": gene.get("name", gene["gene_id"])}
            sets[item["id"]] = {"id": item["id"], "name": item["name"], "genes": list(genes.values())}
        return sets

    def register(self, source, name=None):
        source = Path(source)
        if self.root is None:
            raise ValueError("Material registration requires a private data directory")
        if source.stat().st_size > MAX_BYTES:
            raise ValueError("Material health report exceeds size limit")
        result = validate(json.loads(source.read_text(encoding="utf-8")))
        name = result["sample_id"] if name is None else name
        if not identity(name):
            raise ValueError("Invalid material name")
        core = self._sets().get(result["core_set"])
        if core is not None and {g["gene_id"] for g in result["genes"]} != {g["gene_id"] for g in core["genes"]}:
            raise ValueError("Report does not match the configured core set genes")
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
        digest = hashlib.sha256(payload.encode()).hexdigest()
        self.root.mkdir(mode=0o750, exist_ok=True, parents=True)
        if self.path.is_symlink():
            raise ValueError("Material database must be a regular local file")
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS material_health ("
                "run_id INTEGER PRIMARY KEY,core_set TEXT NOT NULL,sample_id TEXT NOT NULL,"
                "name TEXT NOT NULL,sha256 TEXT NOT NULL,payload TEXT NOT NULL,"
                "UNIQUE(core_set,sample_id,sha256))"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS material_lookup ON material_health(core_set,sample_id,run_id)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO material_health(core_set,sample_id,name,sha256,payload) VALUES(?,?,?,?,?)",
                (result["core_set"], result["sample_id"], name, digest, payload),
            )
        return {key: result[key] for key in ("core_set", "sample_id", "assembly")} | {"sha256": digest}

    def index(self, query="", core_set=""):
        core_sets = self._sets()
        rows = []
        connection = self._read()
        if connection is not None:
            with closing(connection):
                for group, in connection.execute("SELECT DISTINCT core_set FROM material_health ORDER BY core_set"):
                    core_sets.setdefault(group, {"id": group, "name": group, "genes": []})
                pattern = "%" + query.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
                rows = connection.execute(
                    "SELECT core_set,sample_id,name FROM material_health "
                    "WHERE run_id IN(SELECT MAX(run_id) FROM material_health GROUP BY core_set,sample_id) "
                    "AND (?='' OR core_set=?) AND (sample_id LIKE ? ESCAPE '!' OR name LIKE ? ESCAPE '!') "
                    "ORDER BY core_set,sample_id LIMIT 101",
                    (core_set, core_set, pattern, pattern),
                ).fetchall()
        materials = [{"core_set": group, "sample_id": sample, "name": name} for group, sample, name in rows[:100]]
        return {"core_sets": list(core_sets.values()), "materials": materials, "has_more": len(rows) > 100}

    def material(self, core_set, sample_id):
        if not identity(core_set) or not identity(sample_id):
            raise ValueError("Invalid material query")
        connection = self._read()
        if connection is None:
            return None
        with closing(connection):
            row = connection.execute(
                "SELECT payload FROM material_health WHERE core_set=? AND sample_id=? ORDER BY run_id DESC LIMIT 1",
                (core_set, sample_id),
            ).fetchone()
        return validate(json.loads(row[0])) if row else None
