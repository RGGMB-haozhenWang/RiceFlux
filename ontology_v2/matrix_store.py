"""Locus-partitioned compact genotype & phenotype matrix store for RiceFlux Ontology v2.

Uses Parquet + DuckDB when `pyarrow` and `duckdb` are installed, and falls back
transparently to a zero-dependency stdlib SQLite + gzip packed-block backend with
identical semantics and content-addressed SHA-256 integrity.

Encoding invariant (marker-major byte per sample):
- Allele index: 0 = REF, 1..3 = ALT[0..2], 4 = missing allele ('.').
- Packed byte: `a + 5 * b` (0..24), where 0 = explicit 0/0, 24 = ./. (missing).
- Overflow code `25`: rare >3-ALT or phased/special call stored in a compact
  per-block dictionary so zero original call fidelity is ever lost.
- Absence in a variant-only VCF is encoded as missing (24), NEVER as 0/0 (0).
"""

from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

try:
    import duckdb  # type: ignore
    import pyarrow as pa  # type: ignore
    import pyarrow.parquet as pq  # type: ignore
    HAS_PARQUET_DUCKDB = True
except ModuleNotFoundError:
    HAS_PARQUET_DUCKDB = False


MISSING_ALLELE = 4
MISSING_BYTE = MISSING_ALLELE + 5 * MISSING_ALLELE  # 24
OVERFLOW_BYTE = 25
MISSING_TOKENS = frozenset({"", ".", "./.", ".|.", "NA", "NaN", "nan", "N/A", "null"})


def pack_gt(token: str) -> tuple[int, str | None]:
    """Encode a diploid GT string without conflating missing with explicit 0/0."""
    raw = (token or "").strip()
    if raw in MISSING_TOKENS:
        return MISSING_BYTE, None
    if "|" in raw:
        # Preserve explicit phasing via overflow dictionary instead of silently unphasing.
        return OVERFLOW_BYTE, raw
    parts = raw.split("/")
    if len(parts) != 2:
        return OVERFLOW_BYTE, raw
    parsed = []
    for part in parts:
        if part == ".":
            parsed.append(MISSING_ALLELE)
        elif part in ("0", "1", "2", "3"):
            parsed.append(int(part))
        else:
            return OVERFLOW_BYTE, raw
    return parsed[0] + 5 * parsed[1], None


def unpack_gt(code: int, overflow: str | None = None) -> str:
    """Decode packed byte back to canonical diploid GT string."""
    if code == OVERFLOW_BYTE:
        if overflow is None:
            raise ValueError("Overflow call code missing raw GT dictionary entry")
        return overflow
    if not 0 <= code <= 24:
        raise ValueError(f"Invalid packed genotype code: {code}")
    a, b = code % 5, code // 5
    if a == MISSING_ALLELE and b == MISSING_ALLELE:
        return "./."
    left = "." if a == MISSING_ALLELE else str(a)
    right = "." if b == MISSING_ALLELE else str(b)
    return f"{left}/{right}"


class CompactMatrixStore:
    """Locus-grouped compact matrix store with Parquet/DuckDB + stdlib fallback."""

    def __init__(self, root: Path, prefer_parquet: bool = True):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.backend = "parquet_duckdb" if (prefer_parquet and HAS_PARQUET_DUCKDB) else "sqlite_packed"
        self._db_path = self.root / "matrix_blocks.sqlite"
        self._init_sqlite()

    def _init_sqlite(self):
        with closing(sqlite3.connect(self._db_path)) as con, con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS panel_axes (
                    panel_id TEXT PRIMARY KEY,
                    sample_ids_json TEXT NOT NULL,
                    sample_count INTEGER NOT NULL,
                    axis_sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS locus_blocks (
                    panel_id TEXT NOT NULL,
                    gene_id TEXT NOT NULL,
                    marker_ids_json TEXT NOT NULL,
                    sample_count INTEGER NOT NULL,
                    decoded_bytes INTEGER NOT NULL,
                    decoded_sha256 TEXT NOT NULL,
                    payload_gz BLOB NOT NULL,
                    overflow_json TEXT NOT NULL,
                    PRIMARY KEY (panel_id, gene_id)
                );
                CREATE TABLE IF NOT EXISTS phenotype_blocks (
                    panel_id TEXT NOT NULL,
                    environment_id TEXT NOT NULL,
                    values_gz BLOB NOT NULL,
                    decoded_sha256 TEXT NOT NULL,
                    PRIMARY KEY (panel_id, environment_id)
                );
            """)

    def register_panel_axis(self, panel_id: str, sample_ids: list[str]) -> str:
        if not sample_ids or len(set(sample_ids)) != len(sample_ids):
            raise ValueError("Panel sample axis must be non-empty and unique")
        axis_json = json.dumps(sample_ids, ensure_ascii=False, separators=(",", ":"))
        axis_sha = hashlib.sha256(axis_json.encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(self._db_path)) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO panel_axes(panel_id, sample_ids_json, sample_count, axis_sha256) VALUES(?,?,?,?)",
                (panel_id, axis_json, len(sample_ids), axis_sha),
            )
        return axis_sha

    def put_locus_block(self, panel_id: str, gene_id: str, marker_ids: list[str], calls_by_marker: dict[str, list[str]]) -> dict:
        """Store all marker calls for one (panel_id, gene_id) as a single locus-partitioned block."""
        with closing(sqlite3.connect(self._db_path)) as con:
            row = con.execute("SELECT sample_count FROM panel_axes WHERE panel_id=?", (panel_id,)).fetchone()
        if row is None:
            raise ValueError(f"Panel axis not registered: {panel_id}")
        n_samples = row[0]
        if not marker_ids or len(set(marker_ids)) != len(marker_ids):
            raise ValueError("Marker list must be non-empty and unique")
        buf = bytearray(len(marker_ids) * n_samples)
        overflow = {}
        for m_idx, marker_id in enumerate(marker_ids):
            col = calls_by_marker.get(marker_id)
            if col is None or len(col) != n_samples:
                raise ValueError(f"Marker call length mismatch for {marker_id}")
            base = m_idx * n_samples
            for s_idx, gt in enumerate(col):
                code, raw = pack_gt(gt)
                buf[base + s_idx] = code
                if raw is not None:
                    overflow[f"{m_idx}:{s_idx}"] = raw
        raw_bytes = bytes(buf)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        compressed = gzip.compress(raw_bytes, compresslevel=6, mtime=0)
        overflow_json = json.dumps(overflow, ensure_ascii=False, separators=(",", ":"))
        marker_json = json.dumps(marker_ids, ensure_ascii=False, separators=(",", ":"))

        if self.backend == "parquet_duckdb":
            pq_dir = self.root / "parquet" / panel_id
            pq_dir.mkdir(parents=True, exist_ok=True)
            table = pa.table({
                "panel_id": [panel_id],
                "gene_id": [gene_id],
                "marker_ids_json": [marker_json],
                "sample_count": [n_samples],
                "decoded_bytes": [len(raw_bytes)],
                "decoded_sha256": [digest],
                "payload_gz": [compressed],
                "overflow_json": [overflow_json],
            })
            pq.write_table(table, pq_dir / f"{gene_id}.parquet", compression="zstd")

        with closing(sqlite3.connect(self._db_path)) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO locus_blocks(panel_id, gene_id, marker_ids_json, sample_count, "
                "decoded_bytes, decoded_sha256, payload_gz, overflow_json) VALUES(?,?,?,?,?,?,?,?)",
                (panel_id, gene_id, marker_json, n_samples, len(raw_bytes), digest, compressed, overflow_json),
            )
        return {
            "panel_id": panel_id,
            "gene_id": gene_id,
            "markers": len(marker_ids),
            "samples": n_samples,
            "decoded_bytes": len(raw_bytes),
            "compressed_bytes": len(compressed),
            "decoded_sha256": digest,
            "backend": self.backend,
        }

    def get_locus_calls(self, panel_id: str, gene_id: str, sample_id: str | None = None, offset: int = 0, limit: int = 30) -> dict:
        """O(1) locus-block slice read without scanning unrelated genes."""
        if offset < 0 or limit < 1:
            raise ValueError("Invalid offset or limit")
        with closing(sqlite3.connect(self._db_path)) as con:
            axis_row = con.execute("SELECT sample_ids_json FROM panel_axes WHERE panel_id=?", (panel_id,)).fetchone()
            if axis_row is None:
                raise ValueError(f"Unknown panel axis: {panel_id}")
            sample_ids = json.loads(axis_row[0])
            block = None
            if self.backend == "parquet_duckdb":
                pq_file = self.root / "parquet" / panel_id / f"{gene_id}.parquet"
                if pq_file.is_file():
                    block = duckdb.execute(
                        "SELECT marker_ids_json, sample_count, decoded_bytes, decoded_sha256, payload_gz, overflow_json "
                        "FROM read_parquet(?)",
                        [str(pq_file)],
                    ).fetchone()
            if block is None:
                block = con.execute(
                    "SELECT marker_ids_json, sample_count, decoded_bytes, decoded_sha256, payload_gz, overflow_json "
                    "FROM locus_blocks WHERE panel_id=? AND gene_id=?",
                    (panel_id, gene_id),
                ).fetchone()
        if block is None:
            return {"panel_id": panel_id, "gene_id": gene_id, "markers": [], "rows": [],
                    "offset": offset, "has_more": False, "matched_samples": 0, "total_samples": len(sample_ids)}
        marker_ids_json, n_samples, decoded_bytes, decoded_sha256, payload_gz, overflow_json = block
        marker_ids = json.loads(marker_ids_json)
        overflow = json.loads(overflow_json)
        raw_bytes = gzip.decompress(bytes(payload_gz))
        if len(raw_bytes) != decoded_bytes or hashlib.sha256(raw_bytes).hexdigest() != decoded_sha256:
            raise ValueError("Locus block checksum mismatch")

        if sample_id is not None:
            try:
                idx = sample_ids.index(sample_id)
            except ValueError as err:
                raise ValueError(f"Unknown sample_id: {sample_id}") from err
            selected_indices = [idx]
            matched_total = 1
            has_more = False
        else:
            matched_total = len(sample_ids)
            selected_indices = list(range(offset, min(offset + limit, matched_total)))
            has_more = (offset + len(selected_indices)) < matched_total

        rows = []
        for s_idx in selected_indices:
            calls = {}
            for m_idx, marker_id in enumerate(marker_ids):
                code = raw_bytes[m_idx * n_samples + s_idx]
                calls[marker_id] = unpack_gt(code, overflow.get(f"{m_idx}:{s_idx}"))
            rows.append({"sample_id": sample_ids[s_idx], "calls": calls})
        return {
            "panel_id": panel_id,
            "gene_id": gene_id,
            "markers": marker_ids,
            "rows": rows,
            "returned": len(rows),
            "offset": offset,
            "has_more": has_more,
            "matched_samples": matched_total,
            "total_samples": len(sample_ids),
            "backend": self.backend,
        }
