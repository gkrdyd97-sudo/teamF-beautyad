"""TEST_POSTGRES_DSN 지정 시 실제 PostgreSQL과 공식 PostgresSaver를 함께 검사한다."""
import os
import unittest
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

from app.orchestration.workflow import Workflow
from tests.c_helpers import advance, request


@unittest.skipUnless(os.environ.get("TEST_POSTGRES_DSN"),"임시 PostgreSQL TEST_POSTGRES_DSN 미설정")
class PostgreSQLTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        base=os.environ["TEST_POSTGRES_DSN"]
        params=conninfo_to_dict(base)
        if params.get("host") not in ("127.0.0.1","localhost") or params.get("dbname")!="beauty_c_test":
            raise RuntimeError("전용 로컬 beauty_c_test DB만 테스트 가능")
        self.schema="c_test_"+uuid4().hex
        self.admin=psycopg.connect(base,autocommit=True)
        self.admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.dsn=make_conninfo(base,options=f"-c search_path={self.schema}")
        self.w=Workflow.postgres(self.dsn)

    def tearDown(self):
        from psycopg import sql
        self.w.close()
        self.admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
        self.admin.close()

    def test_full_graph_credits_and_dedup(self):
        s=self.w.start("pg-event","oliveyoung","https://example.com")
        self.assertEqual(advance(self.w,s,4)["status"],"SUCCEEDED")
        self.assertEqual(self.w.start("pg-event2","oliveyoung","https://example.com")["status"],"NO_NEW_PRODUCTS")
        self.assertEqual(len(self.w.store.operations(s["job_id"])),4)

    def test_restart_and_two_connections_duplicate_approval(self):
        s=self.w.start("pg-restart","oliveyoung","https://example.com")
        self.w.close()
        self.w=Workflow.postgres(self.dsn)
        self.assertEqual(self.w.snapshot(s["job_id"])["review"],s["review"])
        other=Workflow.postgres(self.dsn)
        try:
            req=request(s)
            with ThreadPoolExecutor(2) as pool:
                results=list(pool.map(lambda w:w.review(s["job_id"],req,"c-test"),(self.w,other)))
            self.assertEqual(results[0],results[1])
            self.assertEqual(results[0]["status"],"WAITING_ANALYSIS")
        finally: other.close()
