-- PostgreSQL에서도 기존 MockPublication을 그대로 시험하기 위한 내부 가상 객체 장부.
CREATE TABLE IF NOT EXISTS mock_objects (
    operation_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload JSONB NOT NULL
);
