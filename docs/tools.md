# 도구 연동 공통 명세 (실제 설정은 담당자 확정 후)
| 서비스 | 담당 | 승인 경계 | 입력 / 결과 | 오류 및 검증 | 보상 |
|---|---|---|---|---|---|
| 랭킹/상세 정보 | A | 조회 허용 범위, 상세는 HITL1 이후 | source, Product ID / Product, Candidate | 정상 빈 결과와 수집 오류 구분, 근거 출처 확인 | 외부 변경 없음 |
| LLM | A·B | 특징 분석은 HITL1 이후, 대본은 HITL2 이후 | 근거 또는 승인 자산 / 구조화 출력 | Pydantic·근거·승인 ID 검증, 제한 재시도 | 생성 결과 폐기 |
| Higgsfield | B | HITL3 | VideoRequest / provider task ID, 상태, artifact, 크레딧 | 동일 operation ID, 제한 조회, 타임아웃 무조건 쓰기 금지 | 가능한 임시 작업 취소/정리, 크레딧 복구 가정 금지 |
| Google Drive | C | HITL4 | 승인 영상 + 테스트 폴더 / file ID | file ID 및 실제 파일 조회, 가능하면 사전 ID 또는 명시 작업 키 | 해당 작업 생성 파일만 정리 및 조회 |
| Google Sheets | C | HITL4, Drive 검증 후 | job_id + file ID / 행 키·범위 | 기존 기록 및 수정 전 값 보존, 행·값 재조회 | 해당 작업 행/값 복원 및 조회 |
| Slack | C | Drive·Sheets 검증 뒤 | job_id, 링크 / 채널 ID와 메시지 ID | 메시지 실제 존재 확인, 불명확 시 수동 전환 | 이미 전달된 의미 취소 불가. 무조건 재전송·삭제 금지 |

각 실제 서비스는 자격 증명 최소 권한, 테스트 대상 ID, 타임아웃 초, 최대 재시도, 조회 API, 오류 코드, 결과 식별 방식, 보상 가능 범위를 PR에 기재한다.
