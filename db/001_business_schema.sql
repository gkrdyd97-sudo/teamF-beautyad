-- PostgreSQL 마이그레이션 초안. 현재 Mock 런타임은 SQLite이며 이 DDL은 실행 검증 전.
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
    args JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS products (
    source TEXT NOT NULL CHECK (source IN ('oliveyoung','coupang')),
    product_id TEXT NOT NULL,
    first_job_id TEXT NOT NULL REFERENCES jobs(job_id),
    payload JSONB NOT NULL, first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (source, product_id)
);
CREATE TABLE IF NOT EXISTS decisions (
    request_id TEXT PRIMARY KEY, review_id TEXT NOT NULL UNIQUE,
    job_id TEXT NOT NULL REFERENCES jobs(job_id), actor_id TEXT NOT NULL,
    request JSONB NOT NULL, record JSONB NOT NULL, response JSONB
);
CREATE TABLE IF NOT EXISTS operations (
    operation_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
    kind TEXT NOT NULL, status TEXT NOT NULL,
    payload JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS audit_events (
    event_id BIGSERIAL PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(job_id),
    event_type TEXT NOT NULL, outcome TEXT NOT NULL, payload JSONB NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_job ON audit_events(job_id,event_id);
CREATE INDEX IF NOT EXISTS idx_product_first_job ON products(first_job_id);
-- Checkpointer용 테이블은 PostgresSaver 공식 setup으로 별도 생성할 것.
