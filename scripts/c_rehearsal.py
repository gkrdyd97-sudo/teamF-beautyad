"""MOCK ONLY: 기존 API/Workflow로 T1~T8 리허설. 네트워크·실제 키·기존 DB 사용 없음."""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_hex
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.api.app import create_app
from app.orchestration.workflow import Workflow


CASES = (
    ("T1", "정상 4단계 승인", "none", "SUCCEEDED"),
    ("T2", "상품 선택 단계 거절", "none", "REJECTED"),
    ("T3", "잘못된 분석 자료", "bad_analysis", "FAILED"),
    ("T4", "완료 이벤트 재전송", "none", "SUCCEEDED"),
    ("T5-a", "동일 승인 재전송", "none", "SUCCEEDED"),
    ("T5-b", "무권한 승인과 승인자 위조", "none", "WAITING_SELECTION"),
    ("T6-a", "영상 제출 결과 불명확", "video_timeout", "MANUAL_REQUIRED"),
    ("T6-b", "Drive 응답 유실 후 재조회", "drive_timeout", "SUCCEEDED"),
    ("T7", "부분 성공 후 보상", "sheets_fail", "COMPENSATED"),
    ("T8", "보상 실패", "compensation_fail", "MANUAL_REQUIRED"),
)


def require(condition, description):
    if not condition:
        raise RuntimeError(description)


def approval(snapshot, action="approve"):
    review = snapshot["review"]
    body = {key: review[key] for key in ("review_id", "stage", "target_hash")}
    body.update(request_id="rehearsal-" + review["review_id"], action=action)
    if action == "approve" and review["stage"] == "product":
        body["product_id"] = snapshot["payload"]["products"][0]["product_id"]
    elif action == "approve" and review["stage"] == "analysis":
        analysis = snapshot["payload"]["analysis"]
        body.update(
            product_id=analysis["detail"]["product"]["product_id"],
            feature_ids=[item["feature_id"] for item in analysis["features"]],
            image_ids=[item["image_id"] for item in analysis["detail"]["images"]],
        )
    return body


def run_case(case):
    case_id, title, fault, expected = case
    report = dict(id=case_id, title=title, mode="mock", expected_status=expected,
                  verdict="FAIL", real_api_verified=False, requests=[], checks=[])
    trigger, approver = token_hex(24), token_hex(24)
    env = dict(LOCAL_TRIGGER_TOKEN=trigger, LOCAL_APPROVER_TOKEN=approver,
               LOCAL_APPROVER_ID="rehearsal-synthetic-reviewer")
    # 명시적 in-memory Workflow만 사용. 환경의 DB/live factory를 사용하지 않는다.
    with patch.dict(os.environ, env):
        workflow = Workflow()
        try:
            with TestClient(create_app(workflow)) as client:
                def call(method, path, body=None, role="approver", status=200):
                    token = trigger if role == "trigger" else approver
                    response = client.request(method, path, json=body,
                        headers={"Authorization": "Bearer " + token})
                    # 인증 헤더와 환경변수는 기록하지 않는다. 입력은 이 파일의 가상 자료뿐이다.
                    report["requests"].append(dict(method=method, path=path, body=body,
                                                    role=role, status_code=response.status_code))
                    require(response.status_code == status, "HTTP status mismatch")
                    return response.json()

                def checked(condition, description):
                    require(condition, description)
                    report["checks"].append(description)

                checked(call("GET", "/health")["mode"] == "mock", "Mock API only")
                event = dict(request_id="rehearsal-" + case_id, source="oliveyoung",
                             source_url="https://example.com/mock-ranking", mode="mock", fault=fault)
                snapshot = call("POST", "/jobs", event, role="trigger", status=202)
                job_id = snapshot["job_id"]
                report["job_id"] = job_id
                review_path = f"/jobs/{job_id}/review"
                checked(workflow.store.operations(job_id) == [], "No operations before HITL1")

                if case_id == "T2":
                    snapshot = call("POST", review_path, approval(snapshot, "cancel"), status=202)
                elif case_id == "T5-b":
                    decision = approval(snapshot)
                    call("POST", review_path, decision, role="trigger", status=403)
                    call("POST", review_path, decision | {"actor_id": "forged"}, status=422)
                    after = call("GET", f"/jobs/{job_id}")
                    checked(after["review"] == snapshot["review"], "Denied requests preserve review")
                    snapshot = after
                else:
                    stages = []
                    for _ in range(4):
                        if not snapshot.get("review"):
                            break
                        stage = snapshot["review"]["stage"]
                        stages.append(stage)
                        operations = workflow.store.operations(job_id)
                        if stage in ("product", "analysis", "script"):
                            checked(not operations, "No video/publication before HITL3")
                        elif stage == "video":
                            checked({op["kind"] for op in operations} == {"video"},
                                    "No publication before HITL4")
                        decision = approval(snapshot)
                        snapshot = call("POST", review_path, decision, status=202)
                        if case_id == "T5-a" and stage == "product":
                            audits_before = workflow.store.audits(job_id)
                            replay = call("POST", review_path, decision, status=202)
                            checked(replay == snapshot, "Same approval returns original response")
                            checked(workflow.store.audits(job_id) == audits_before,
                                    "Approval replay adds no graph events")
                    report["visited_stages"] = stages
                    if expected == "SUCCEEDED":
                        checked(stages == ["product", "analysis", "script", "video"], "Four gates visited")

                operations = workflow.store.operations(job_id)
                audits = workflow.store.audits(job_id)
                if case_id == "T4":
                    replay = call("POST", "/jobs", event, role="trigger", status=202)
                    checked(replay == snapshot, "Same event returns same completed job")
                    checked(workflow.store.operations(job_id) == operations, "Event replay adds no operations")
                    checked(workflow.store.audits(job_id) == audits, "Event replay adds no graph events")
                if expected == "SUCCEEDED":
                    checked({op["kind"] for op in operations} == {"video", "drive", "sheets", "slack"},
                            "Mock final result has all operation kinds")
                    checked(call("GET", f"/jobs/{job_id}/result") == snapshot["payload"]["final_result"],
                            "API result matches snapshot")
                if case_id in ("T2", "T3", "T5-b"):
                    checked(not operations, "No writes in rejected/invalid path")
                if case_id == "T6-a":
                    checked(len(operations) == 1 and operations[0]["status"] == "REQUESTED",
                            "Unknown submission is not repeated")
                if case_id == "T6-b":
                    checked(any(a["event_type"] == "DRIVE_RESPONSE_LOST" for a in audits),
                            "Response loss and readback recorded")
                    checked(sum(op["kind"] == "drive" for op in operations) == 1, "One Drive operation")
                if case_id == "T7":
                    checked(workflow.store.get_mock(job_id + ":drive:1") is None, "Compensated Mock Drive absent")
                    checked(any(op["status"] == "COMPENSATED_MOCK" for op in operations),
                            "Compensation operation recorded")
                if case_id == "T8":
                    checked(workflow.store.get_mock(job_id + ":drive:1") is not None, "Residual Mock Drive preserved")
                    checked(snapshot["payload"].get("error") == "drive_compensation_failed",
                            "Compensation error retained")
                checked(snapshot["status"] == expected, "Expected final status")
                report.update(verdict="PASS", actual_status=snapshot["status"], snapshot=snapshot,
                              audit_events=audits, operations=operations)
        except Exception as exc:
            # 예외 메시지에 비밀정보가 섞일 수 있으므로 예외 형식만 저장한다.
            report["error_type"] = type(exc).__name__
            if report.get("job_id"):
                report["actual_status"] = workflow.snapshot(report["job_id"])["status"]
        finally:
            workflow.close()
    return report


def run_suite():
    results = [run_case(case) for case in CASES]
    return dict(schema_version=1, generated_at=datetime.now(timezone.utc).isoformat(), mode="mock",
                actual_external_calls=0, real_api_verified=False,
                notice="MOCK ONLY. 실제 T1/T2/T4/T5/T7 제출 증빙을 대체하지 않는다.",
                total=len(results), passed=sum(r["verdict"] == "PASS" for r in results), results=results)


def save_report(report, directory):
    directory = Path(directory)
    # 기존 기록은 덮어쓰지 않고 새로운 전용 디렉터리에 저장한다.
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# C 리허설 결과 — MOCK ONLY", "", "실제 외부 API 증빙이 아닙니다. 실제 호출 0건.", "",
             "| 시험 | 예상 상태 | 실제 상태 | 모의 판정 | 실제 API |", "|---|---|---|---|---|"]
    for row in report["results"]:
        lines.append(f"| {row['id']} | {row['expected_status']} | {row.get('actual_status', 'ERROR')} | {row['verdict']} | 미검증 |")
    (directory / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="존재하지 않는 새 결과 디렉터리")
    args = parser.parse_args()
    output = args.output or Path("artifacts/rehearsal") / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + token_hex(4))
    if output.exists():
        parser.error("결과 디렉터리가 이미 있습니다. 새 이름을 지정하세요.")
    report = run_suite()
    save_report(report, output)
    print(f"MOCK ONLY: {report['passed']}/{report['total']} PASS. 실제 외부 호출 0건.")
    print(f"결과: {output / 'summary.md'}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
