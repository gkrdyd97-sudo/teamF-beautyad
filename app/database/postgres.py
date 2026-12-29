"""v0.3 업무 저장소의 PostgreSQL 구현. checkpoint 테이블은 PostgresSaver 소유."""
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
import json
import hashlib

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .store import dump


class PostgreSQLStore:
    def __init__(self, dsn, *, migrate=True):
        self.connection = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self.lock = RLock()
        self._guard_depth = 0
        if migrate:
            with self.connection.transaction():
                # 동시 첫 부팅에서 DDL 경합 방지.
                self.connection.execute("SELECT pg_advisory_xact_lock(24032901)")
                self.connection.execute("""CREATE TABLE IF NOT EXISTS beauty_schema_migrations(
                    version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
                for name in ("001_business_schema.sql","002_mock_objects.sql"):
                    schema = Path(__file__).resolve().parents[2] / "db" / name
                    source=schema.read_text(encoding="utf-8")
                    checksum=hashlib.sha256(source.encode()).hexdigest()
                    old=self.connection.execute("SELECT checksum FROM beauty_schema_migrations WHERE version=%s",(name,)).fetchone()
                    if old:
                        if old["checksum"]!=checksum: raise RuntimeError("이미 적용한 migration 파일 변경: 새 migration 필요")
                        continue
                    self.connection.execute(source,prepare=False)
                    self.connection.execute("INSERT INTO beauty_schema_migrations(version,checksum) VALUES(%s,%s)",(name,checksum))

    @contextmanager
    def guard(self):
        with self.lock:
            if self._guard_depth:
                yield
                return
            self.connection.execute("SELECT pg_advisory_lock(24032902)")
            self._guard_depth += 1
            try:
                yield
            finally:
                self._guard_depth -= 1
                self.connection.execute("SELECT pg_advisory_unlock(24032902)")

    def close(self):
        self.connection.close()

    @staticmethod
    def _decision(row):
        if row:
            row = dict(row)
            for key in ("request", "record", "response"):
                if row[key] is not None:
                    row[key] = dump(row[key])
        return row

    def get_job(self, job_id):
        with self.lock:
            return self.connection.execute("SELECT * FROM jobs WHERE job_id=%s", (job_id,)).fetchone()

    def list_jobs(self, limit=100):
        with self.lock:
            return self.connection.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()

    def get_or_create_job(self, job_id, request_id, args):
        with self.lock, self.connection.transaction():
            row = self.connection.execute("INSERT INTO jobs(job_id,request_id,args) VALUES(%s,%s,%s) "
                "ON CONFLICT(request_id) DO NOTHING RETURNING job_id", (job_id,request_id,Jsonb(args))).fetchone()
            if row:
                return job_id, True
            row = self.connection.execute("SELECT * FROM jobs WHERE request_id=%s", (request_id,)).fetchone()
            if row["args"] != args:
                raise ValueError("동일 request_id의 작업 내용이 다릅니다")
            return row["job_id"], False

    def claim_products(self, job_id, products):
        with self.lock, self.connection.transaction():
            for product in products:
                self.connection.execute("INSERT INTO products(source,product_id,first_job_id,payload) VALUES(%s,%s,%s,%s) "
                    "ON CONFLICT(source,product_id) DO NOTHING",
                    (product.source, product.product_id, job_id, Jsonb(product.model_dump(mode="json"))))
            return [r["payload"] for r in self.connection.execute(
                "SELECT payload FROM products WHERE first_job_id=%s ORDER BY product_id", (job_id,)).fetchall()]

    def decision(self, request_id):
        with self.lock:
            return self._decision(self.connection.execute("SELECT * FROM decisions WHERE request_id=%s", (request_id,)).fetchone())

    def decision_for_review(self, review_id):
        with self.lock:
            return self._decision(self.connection.execute("SELECT * FROM decisions WHERE review_id=%s", (review_id,)).fetchone())

    def pending_decision(self, job_id):
        with self.lock:
            return self._decision(self.connection.execute("SELECT * FROM decisions WHERE job_id=%s AND response IS NULL", (job_id,)).fetchone())

    def claim_decision(self, request_id, review_id, job_id, actor_id, request, record):
        with self.lock:
            try:
                self.connection.execute("INSERT INTO decisions(request_id,review_id,job_id,actor_id,request,record) "
                    "VALUES(%s,%s,%s,%s,%s,%s)", (request_id,review_id,job_id,actor_id,Jsonb(request),Jsonb(record)))
            except psycopg.errors.UniqueViolation:
                raise ValueError("이미 처리 중인 승인") from None

    def complete_decision(self, request_id, response):
        with self.lock:
            self.connection.execute("UPDATE decisions SET response=%s WHERE request_id=%s", (Jsonb(response),request_id))

    def operation(self, operation_id):
        with self.lock:
            return self.connection.execute("SELECT * FROM operations WHERE operation_id=%s", (operation_id,)).fetchone()

    def claim_operation(self, operation_id, job_id, kind, payload):
        with self.lock:
            return self.connection.execute("INSERT INTO operations(operation_id,job_id,kind,status,payload) "
                "VALUES(%s,%s,%s,'REQUESTED',%s) ON CONFLICT(operation_id) DO NOTHING RETURNING operation_id",
                (operation_id,job_id,kind,Jsonb(payload))).fetchone() is not None

    def record_operation(self, operation_id, job_id, kind, status, payload):
        with self.lock:
            self.connection.execute("INSERT INTO operations(operation_id,job_id,kind,status,payload) VALUES(%s,%s,%s,%s,%s) "
                "ON CONFLICT(operation_id) DO UPDATE SET status=EXCLUDED.status,payload=EXCLUDED.payload,updated_at=now()",
                (operation_id,job_id,kind,status,Jsonb(payload)))

    def operations(self, job_id):
        with self.lock:
            return self.connection.execute("SELECT * FROM operations WHERE job_id=%s ORDER BY operation_id", (job_id,)).fetchall()

    def audit(self, job_id, event_type, outcome, payload=None):
        with self.lock:
            self.connection.execute("INSERT INTO audit_events(job_id,event_type,outcome,payload) VALUES(%s,%s,%s,%s)",
                                    (job_id,event_type,outcome,Jsonb(payload or {})))

    def audits(self, job_id):
        with self.lock:
            return self.connection.execute("SELECT * FROM audit_events WHERE job_id=%s ORDER BY event_id", (job_id,)).fetchall()

    def put_mock(self, operation_id, kind, payload):
        with self.lock:
            self.connection.execute("INSERT INTO mock_objects VALUES(%s,%s,%s) ON CONFLICT(operation_id) DO NOTHING", (operation_id,kind,Jsonb(payload)))
            return self.get_mock(operation_id)

    def get_mock(self, operation_id):
        with self.lock:
            row = self.connection.execute("SELECT payload FROM mock_objects WHERE operation_id=%s", (operation_id,)).fetchone()
            return row["payload"] if row else None

    def delete_mock(self, operation_id):
        with self.lock:
            self.connection.execute("DELETE FROM mock_objects WHERE operation_id=%s", (operation_id,))
            return self.get_mock(operation_id) is None
