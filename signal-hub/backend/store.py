import json
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, data_dir: str):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "audio").mkdir(exist_ok=True)
        self.path = self.root / "signal-hub.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    identity_key TEXT NOT NULL,
                    external_id TEXT,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(kind, external_id)
                );
                CREATE INDEX IF NOT EXISTS records_identity ON records(identity_key);
                CREATE TABLE IF NOT EXISTS analyses (
                    identity_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    identity_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    error TEXT,
                    sarvam_job_id TEXT,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    @staticmethod
    def key(identity: str) -> str:
        return "".join(c for c in identity.lower() if c.isascii() and c.isalnum())

    def add_record(self, record: dict) -> dict:
        key = self.key(record["identity"])
        with self.connect() as db:
            if record.get("external_id"):
                existing = db.execute(
                    "SELECT payload FROM records WHERE kind=? AND external_id=?",
                    (record["kind"], record["external_id"]),
                ).fetchone()
                if existing:
                    return json.loads(existing["payload"])
            db.execute(
                "INSERT INTO records(id,kind,identity_key,external_id,payload) VALUES(?,?,?,?,?)",
                (record["id"], record["kind"], key, record.get("external_id"), json.dumps(record, ensure_ascii=False)),
            )
        return record

    def records(self, identity: str | None = None) -> list[dict]:
        with self.connect() as db:
            if identity:
                rows = db.execute("SELECT payload FROM records WHERE identity_key=? ORDER BY created_at DESC", (self.key(identity),)).fetchall()
            else:
                rows = db.execute("SELECT payload FROM records ORDER BY created_at DESC").fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_analysis(self, identity: str, analysis: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO analyses(identity_key,payload,updated_at) VALUES(?,?,CURRENT_TIMESTAMP) "
                "ON CONFLICT(identity_key) DO UPDATE SET payload=excluded.payload,updated_at=CURRENT_TIMESTAMP",
                (self.key(identity), json.dumps(analysis, ensure_ascii=False)),
            )

    def analyses(self) -> dict[str, dict]:
        with self.connect() as db:
            rows = db.execute("SELECT identity_key,payload FROM analyses").fetchall()
        return {row["identity_key"]: json.loads(row["payload"]) for row in rows}

    def save_job(self, job: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO jobs(id,identity_key,status,payload,error,sarvam_job_id,updated_at) VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status,payload=excluded.payload,error=excluded.error,"
                "sarvam_job_id=excluded.sarvam_job_id,updated_at=CURRENT_TIMESTAMP",
                (job["id"], self.key(job["identity"]), job["status"], json.dumps(job, ensure_ascii=False), job.get("error"), job.get("sarvam_job_id")),
            )

    def job(self, job_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def pending_jobs(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM jobs WHERE status IN ('queued','processing','transcribing','analyzing')").fetchall()
        return [json.loads(row["payload"]) for row in rows]
