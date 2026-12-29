"""Single-process transport worker, not a second workflow or a durable job queue.

Only one mutation runs at a time. Workflow remains responsible for durable decisions,
checkpoints and operation claims. Tickets are never retried automatically.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import RLock
from uuid import uuid4

from fastapi import HTTPException
from app.shared.contracts import content_hash


class TaskRunner:
    def __init__(self, capacity=512):
        self.lock = RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="beauty-workflow")
        self.capacity = capacity
        self.tasks = {}
        self.requests = {}
        self.active = None
        self.closed = False

    @property
    def busy(self):
        with self.lock:
            return self.active is not None

    def submit(self, request_id, payload, callback, *, approver_only=False):
        fingerprint = content_hash(payload)
        with self.lock:
            if self.closed:
                raise HTTPException(503, "통합 서버 종료 중")
            if request_id in self.requests:
                task_id, previous = self.requests[request_id]
                if previous != fingerprint:
                    raise HTTPException(409, "동일 request_id의 내용 또는 실행 경로 변경")
                return self._public(self.tasks[task_id])
            if self.active:
                raise HTTPException(409, "다른 작업 처리 중: 기존 task_id의 상태부터 확인하세요")
            if len(self.tasks) >= self.capacity:
                raise HTTPException(503, "작업 티켓 한도 도달: 실행 중인 작업이 없는지 확인 후 서버를 재시작하세요")
            task_id = "task-" + uuid4().hex
            task = {"task_id": task_id, "status": "RUNNING", "result": None,
                    "error": None, "approver_only": approver_only}
            self.tasks[task_id] = task
            self.requests[request_id] = (task_id, fingerprint)
            self.active = task_id
            self.pool.submit(self._run, task_id, callback)
            return self._public(task)

    def _run(self, task_id, callback):
        try:
            result = callback()
            with self.lock:
                self.tasks[task_id].update(status="COMPLETED", result=result)
        except Exception as exc:
            # Do not expose exception messages, credentials or raw provider responses.
            error = {"status_code": exc.status_code if isinstance(exc, HTTPException) else 500,
                     "code": "REQUEST_REJECTED" if isinstance(exc, HTTPException) else "EXECUTION_UNCERTAIN",
                     "type": type(exc).__name__}
            with self.lock:
                self.tasks[task_id].update(status="ERROR", error=error)
        finally:
            with self.lock:
                self.active = None

    @staticmethod
    def _public(task):
        return deepcopy({k: v for k, v in task.items() if k != "approver_only"})

    def get(self, task_id, *, approver):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise HTTPException(404, "티켓 없음: 재시작 후에는 작업 원장부터 확인하세요")
            if task["approver_only"] and not approver:
                raise HTTPException(403, "승인 작업 조회 권한 없음")
            return self._public(task)

    def read(self, callback):
        """Prevent a new worker starting between a busy check and a DB read."""
        with self.lock:
            if self.active:
                raise HTTPException(409,"작업 처리 중: task_id로 상태를 조회하세요")
            return callback()

    def close(self):
        with self.lock:
            self.closed = True
        # Do not close Workflow connections while a generation is still executing.
        self.pool.shutdown(wait=True)
