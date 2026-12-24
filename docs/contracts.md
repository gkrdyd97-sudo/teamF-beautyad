# 공통 데이터·함수 계약 v0.3 — 주말 개발 기준

정확한 필드 정의는 app/shared/schemas.py, interfaces.py, contracts.py. 본 문서와 코드 차이가 있다면 C에 확인 후 수정.

## A: 랭킹 수집, 선택 상품 분석
```python
collect_products(source, source_url, limit) -> list[Product]
analyze_product(product: Product, *, feedback="") -> Candidate
```
- Product는 source(oliveyoung/coupang), product_id, rank, name, source_url, product_url, collected_at(시간대 포함), 선택적 price_krw/image_url.
- Product ID는 출처의 안정적인 ID. URL 문자열 전체나 순위를 ID로 쓰지 않는다.
- 목록 수집은 가벼운 메타데이터만. 실패 시 예외, 실제 정상 빈 결과만 [].
- Candidate는 HITL1로 선택된 상품 하나의 ProductDetail(출처별 Evidence, ProductImage), ExtractedFeature 목록, ad_fit_score, reason.
- Feature에는 해당 상품의 product_id, feature_id, claim, 연결된 evidence_ids. 이미지는 image_id, URL, 상품 ID, 근거 ID. LLM 생성 내용에 근거 없는 효능/표현 금지. 이미지 사용 가능 여부 별도 확인.
- A가 Verified 객체 구조를 제공할 수 있지만 실제 승인 정보(approval_id, actor, 시각)는 C의 공통 verify_analysis_selection만 확정한다. A의 AI는 승인자가 아니다.
- 서비스 함수는 C가 호출한다. A는 DB, API, n8n 스케줄, LangGraph를 중복 구현하지 않는다.

## B: 대본 및 영상 생성
```python
generate_script(product, verified, *, verified_images, version, feedback="", previous=None) -> AdScript
submit_video(request: VideoRequest) -> VideoResult
get_video_status(operation_id, provider_task_id, video_version) -> VideoResult
```
- AdScript: product_id/version/target/hook/script/used_feature_ids/scenes/video_prompt/duration_seconds/aspect_ratio/reference_image_url/provider_model/estimated_credits/credit_limit. 콘티 길이 합계 일치. 승인 특징·이미지만 사용하고 HITL3 이전 실제 생성 요청 금지.
- VideoRequest: job_id, operation_id, video_version, 승인된 ApprovedScript(대본 hash 포함 승인 기록), verified_features, verified_images, reference_image_url.
- VideoResult: operation_id, video_version, provider_task_id, status PROCESSING/COMPLETED/FAILED/UNKNOWN, artifact_ref, video_sha256, used_credits, error_code.
- 생성 완료 시 실제 임시 영상 파일 식별자/검증 hash/사용 크레딧을 반환해야 한다. Mock은 가상 값.
- submit과 status 조회 분리. 일시적인 조회 오류는 제한 재시도. 생성 요청 timeout에서 기존 요청인지 모른 채 쓰기를 반복하지 않는다. B는 Drive/Sheets/Slack에 결과를 쓰지 않는다.
- 수정 버전은 C가 전달한 version으로 구분한다. 영상 재생성 전에 HITL3 재승인 필수.

## C: 실행 경계와 승인 계약
| 단계 | 대상 hash | 허용 액션 |
|---|---|---|
| HITL1 product | 현재 상품 목록 | approve(product_id), reselect(선택적 제외 product_id), cancel |
| HITL2 analysis | 선택 상품의 Candidate 전체 | approve(product_id, feature_ids, image_ids), reanalyze(feedback), reselect, cancel |
| HITL3 script | AdScript 전체 (프롬프트 및 비용 포함) | approve, revise(feedback), cancel |
| HITL4 video | VideoResult + 최종 저장 계획 | approve, revise(feedback), cancel |

요청은 request_id/review_id/stage/target_hash/action 필수. actor_id는 서버 토큰으로 결정, 클라이언트 입력 금지. 기존 리뷰에 대해 다른 request_id나 승인 내용 변경은 거부. HITL4 수정은 프롬프트 재작성 → HITL3 재승인 → 새로운 video_version.

## 정책 — 이번 기반의 기본 결정
- 누적 DB 첫 발견 후보 정책: 선택되지 않은 상품은 다음 날 신규 후보가 아니다. 현재 Job 내 재선택은 허용. 후보 재활용이 필요하면 합의해서 추가.
- 출처 1개씩 작업 시작. OLIVEYOUNG/Coupang 동시 수집·동일 실물 상품 매칭은 후속 확장.
- 상품 재선택 최대 3회 / 상세 분석 최대 3회 / 기획 수정 최대 3회 / 영상 제작 최대 2회 / Mock 상태 조회 최대 3회. 실제 비용 한도·대기 시간·실패 정책은 실서비스 확인 후 확정.
- Mock 성공은 SUCCEEDED, 신규 없음 NO_NEW_PRODUCTS, 사용자 취소 REJECTED, 검증/확정 실패 FAILED, 안전한 보상 COMPENSATED, 불명확 MANUAL_REQUIRED.
- 로컬 API는 trigger/approver 분리 토큰. 실제 서비스 배포는 사용자별 인증·권한·감사 정책 보강.
