"""로컬 Mock용 SQLite 업무 DB. 그래프 체크포인트와 별도 저장.
Workflow guard는 같은 파일 DB의 프로세스를 직렬화한다. SQL은 바인딩. 실제 외부 변경 없음.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import RLock
from pathlib import Path
from .locking import locked_file

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

class SQLiteStore:
    def __init__(self, path=":memory:"):
        self.connection = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.lock = RLock()
        self.path = str(path)
        self._guard_depth = 0
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
          job_id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
          args TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS products(
          source TEXT NOT NULL, product_id TEXT NOT NULL, first_job_id TEXT NOT NULL REFERENCES jobs(job_id),
          payload TEXT NOT NULL, first_seen_at TEXT NOT NULL,
          PRIMARY KEY(source,product_id)
        );
        CREATE TABLE IF NOT EXISTS decisions(
          request_id TEXT PRIMARY KEY, review_id TEXT UNIQUE NOT NULL, job_id TEXT NOT NULL REFERENCES jobs(job_id),
          actor_id TEXT NOT NULL, request TEXT NOT NULL, record TEXT NOT NULL, response TEXT
        );
        CREATE TABLE IF NOT EXISTS operations(
          operation_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
          kind TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_events(
          event_id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(job_id),
          event_type TEXT NOT NULL, outcome TEXT NOT NULL, payload TEXT NOT NULL, occurred_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mock_objects(
          operation_id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL
        );
        """)
        self.connection.commit()

    @contextmanager
    def tx(self):
        with self.lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.connection.commit()
            except BaseException:
                self.connection.rollback()
                raise

    def row(self, sql, args):
        with self.lock:
            row = self.connection.execute(sql, args).fetchone()
            return dict(row) if row else None

    def rows(self, sql, args):
        with self.lock:
            return [dict(r) for r in self.connection.execute(sql, args)]

    def get_job(self, job_id):
        return self.row("SELECT * FROM jobs WHERE job_id=?", (job_id,))

    @contextmanager
    def guard(self):
        """동일 DB를 사용하는 프로세스를 직렬화. checkpoint와의 원자성은 별도다."""
        with self.lock:
            if self._guard_depth or self.path == ":memory:":
                yield
                return
            with locked_file(self.path + ".runtime.lock"):
                self._guard_depth += 1
                try:
                    yield
                finally:
                    self._guard_depth -= 1

    def list_jobs(self, limit=100):
        return self.rows("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))

    def claim_operation(self, operation_id, job_id, kind, payload):
        with self.tx():
            cur = self.connection.execute("INSERT OR IGNORE INTO operations VALUES (?,?,?,?,?,?)",
                (operation_id, job_id, kind, "REQUESTED", dump(payload), utc_now()))
            return cur.rowcount == 1

    def get_or_create_job(self, job_id, request_id, args):
        with self.tx():
            row = self.connection.execute("SELECT * FROM jobs WHERE request_id=?", (request_id,)).fetchone()
            if row:
                if row["args"] != dump(args):
                    raise ValueError("동일 request_id의 작업 내용이 다릅니다")
                return row["job_id"], False
            self.connection.execute("INSERT INTO jobs VALUES (?,?,?,?)", (job_id, request_id, dump(args), utc_now()))
            return job_id, True

    def claim_products(self, job_id, products):
        """첫 발견 작업에 귀속. 동일 작업 재실행은 동일 후보 반환."""
        with self.tx():
            for p in products:
                self.connection.execute("INSERT OR IGNORE INTO products VALUES (?,?,?,?,?)",
                    (p.source,p.product_id,job_id,dump(p.model_dump(mode="json")),utc_now()))
            rows = self.connection.execute("SELECT payload FROM products WHERE first_job_id=? ORDER BY product_id", (job_id,)).fetchall()
            return [json.loads(r["payload"]) for r in rows]

    def decision(self, request_id):
        return self.row("SELECT * FROM decisions WHERE request_id=?", (request_id,))
    def decision_for_review(self, review_id):
        return self.row("SELECT * FROM decisions WHERE review_id=?", (review_id,))
    def pending_decision(self, job_id):
        return self.row("SELECT * FROM decisions WHERE job_id=? AND response IS NULL", (job_id,))

    def claim_decision(self, request_id, review_id, job_id, actor_id, request, record):
        with self.tx():
            self.connection.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?,NULL)",
              (request_id,review_id,job_id,actor_id,dump(request),dump(record)))

    def complete_decision(self, request_id, response):
        with self.tx():
            self.connection.execute("UPDATE decisions SET response=? WHERE request_id=?", (dump(response),request_id))

    def operation(self, operation_id):
        row = self.row("SELECT * FROM operations WHERE operation_id=?", (operation_id,))
        if row:
            row["payload"] = json.loads(row["payload"])
        return row

    def record_operation(self, operation_id, job_id, kind, status, payload):
        with self.tx():
            self.connection.execute("""INSERT INTO operations VALUES (?,?,?,?,?,?)
            ON CONFLICT(operation_id) DO UPDATE SET status=excluded.status,payload=excluded.payload,updated_at=excluded.updated_at
            """,(operation_id,job_id,kind,status,dump(payload),utc_now()))

    def audit(self, job_id, event_type, outcome, payload=None):
        with self.tx():
            self.connection.execute("INSERT INTO audit_events(job_id,event_type,outcome,payload,occurred_at) VALUES (?,?,?,?,?)",
              (job_id,event_type,outcome,dump(payload or {}),utc_now()))
    def audits(self, job_id):
        rows=self.rows("SELECT * FROM audit_events WHERE job_id=? ORDER BY event_id",(job_id,))
        for r in rows: r["payload"]=json.loads(r["payload"])
        return rows
    def operations(self, job_id):
        rows=self.rows("SELECT * FROM operations WHERE job_id=? ORDER BY operation_id",(job_id,))
        for r in rows: r["payload"]=json.loads(r["payload"])
        return rows

    def put_mock(self, operation_id, kind, payload):
        with self.tx():
            self.connection.execute("INSERT OR IGNORE INTO mock_objects VALUES (?,?,?)",(operation_id,kind,dump(payload)))
        return self.get_mock(operation_id)
    def get_mock(self, operation_id):
        row=self.row("SELECT payload FROM mock_objects WHERE operation_id=?",(operation_id,))
        return json.loads(row["payload"]) if row else None
    def delete_mock(self, operation_id):
        with self.tx():
            self.connection.execute("DELETE FROM mock_objects WHERE operation_id=?",(operation_id,))
        return self.get_mock(operation_id) is None

    def close(self):
        self.connection.close()
