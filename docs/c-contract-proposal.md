# 화장품 쇼츠 추가 데이터 — 협의안, 런타임 계약 변경 아님

현재 app/shared/schemas.py·interfaces.py·contracts.py와 A/B Mock은 변경하지 않았다.
아래 내용은 전달된 쇼츠 템플릿을 반영하기 위한 팀 협의 목록이다. 기존 Pydantic 모델은
extra=forbid이므로 이 필드를 Product/Candidate/AdScript에 임의로 추가해 넘기면 안 된다.

| 제안 데이터 | 제공/확인 | 연결 기준 |
|---|---|---|
| 브랜드·용량·제형·피부 타입·사용법 | A 수집, 사람 확인 | 원문 evidence_id에 연결 |
| 대표 효능과 우선순위 | A 자료 + B 기획 | HITL2 승인 feature_id 중 선택 |
| 모델 얼굴 이미지 | B 준비, 사람 승인 | 상품 이미지와 별도 자산. 현재 참조 이미지 계약 확장 합의 필요 |
| 비교 이미지 유형·주석·기간·조건 | A 수집, B 해석, 사람 승인 | 원본 유지, 실제 사진/설명도/그래프 구분 |
| 이미지 사용권 상태 | A 자료, 사람 확인 | unknown/internal_only/approved/excluded 등 명시적 정책 합의 |
| 컷 구성 | B와 C 합의 | PDF의 5컷/6개 구간 중 선택. 합계 20초 검증은 기존 계약 사용 |
| 모델별 비용 근거 | B 공급자 결과, C 기록 | 예상 비용과 확인된 실제 사용량 구분 |

A가 VerifiedFeature를 생성해 승인한 것으로 처리하지 않는다. A의 Candidate를 HITL2에서
사람이 검토한 후 C가 승인 ID·승인자·시각을 붙인다. 샘플은 examples/c/cosmetic-context.json.
이 샘플은 설계 논의용 별도 문서이며 현재 API에 제출하는 요청이 아니다.
