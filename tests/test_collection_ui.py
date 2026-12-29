"""A 화면 테스트. 임시 폴더와 가상 상품만 쓰며 외부 호출은 없다."""
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

from app.collection.clipboard import import_ranking
from app.collection.ranking import CollectionError
from app.collection.service import BeautyCollection
from tests.test_collection_service import PID, PID2, PNG, RANK_URL, card, copied, full_sheet

APP = str(Path(__file__).resolve().parents[1] / "app/collection/ui.py")


@unittest.skipUnless(importlib.util.find_spec("streamlit"), "ui 선택 의존성 미설치")
class CollectionUiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"TEAMF_COLLECTION_DIR": tmp.name, "TEAMF_COMPARISON_DIR": tmp.name + "/cmp",
                                      "LOCAL_TRIGGER_TOKEN": "", "LOCAL_APPROVER_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)
        self.path = self.root / PID / "product.json"

    def ranking(self, when=None):
        import_ranking(self.root, copied(card(PID, 1, "가상 수분 크림") + card(PID2, 2, "선크림")), when)

    def write(self, sheet):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")

    def open(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(APP, default_timeout=30).run()
        self.assertFalse(list(at.exception))
        return at

    def click(self, at, label):
        next(b for b in at.button if b.label == label).click().run()
        self.assertFalse(list(at.exception))

    def test_empty_folder_then_import_saved_page(self):
        at = self.open()
        self.assertTrue(next(b for b in at.button if b.label == "저장한 페이지 가져오기").disabled)
        (self.root / "page.html").write_text(f"<html>{card(PID, 1, '가상 수분 크림')}</html>", encoding="utf-8")
        at.run()
        self.click(at, "저장한 페이지 가져오기")
        self.assertEqual(at.selectbox(key="pid").value, PID)

    def test_old_page_is_not_shown_as_fresh(self):
        page = self.root / "page.html"
        page.write_text(f"<html>{card(PID, 1, '가상 수분 크림')}</html>", encoding="utf-8")
        old = (datetime.now(timezone.utc) - timedelta(days=3)).timestamp()
        os.utime(page, (old, old))
        at = self.open()
        self.click(at, "저장한 페이지 가져오기")
        self.assertTrue(any("오래된" in e.value for e in at.error))
        self.assertFalse((self.root / "ranking.csv").exists())

    def test_create_sheet(self):
        self.ranking()
        at = self.open()
        self.click(at, "시트 만들기")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["상품ID"], PID)
        self.assertTrue(any("분석할 수 없음" in e.value for e in at.error))

    def test_save_keeps_analysis_and_unknown_keys(self):
        self.ranking()
        sheet = {**full_sheet(), "메모": "사람이 추가"}
        self.write(sheet)
        service = BeautyCollection(root=self.root)
        product = service.collect_products("oliveyoung", RANK_URL, 1)[0]
        before = service.analyze_product(product)
        at = self.open()
        next(t for t in at.text_input if t.label == "작성자").set_value("검토자")
        self.click(at, "시트 저장")
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((saved["작성자"], saved["메모"]), ("검토자", "사람이 추가"))
        self.assertEqual(saved["효능"], sheet["효능"])
        self.assertEqual(saved["이미지"], [{**r, "파일": ""} for r in sheet["이미지"]])
        self.assertEqual(service.analyze_product(product), before)

    def test_external_edit_is_not_overwritten(self):
        self.ranking()
        self.write(full_sheet())
        at = self.open()
        self.write({**full_sheet(), "작성자": "다른 사람"})
        self.click(at, "시트 저장")
        self.assertTrue(any("저장하지 않음" in e.value for e in at.error))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["작성자"], "다른 사람")
        self.click(at, "다시 불러오기")
        self.assertEqual(next(t for t in at.text_input if t.label == "작성자").value, "다른 사람")

    def test_ai_runs_only_on_click_and_result_expires(self):
        self.ranking()
        self.write({**full_sheet(), "상세페이지_원문": "가상 원문"})
        with patch("app.creative.service.openai_llm", return_value=lambda s, u: {}) as llm:
            at = self.open()
            llm.assert_not_called()
            self.click(at, "AI 포함 분석 실행 · OpenAI 비용 발생")
            llm.assert_called_once()
            self.assertIn("AI 포함 분석 결과", [s.value for s in at.success])
            self.click(at, "시트 저장")
            at.run()
            self.assertNotIn("AI 포함 분석 결과", [s.value for s in at.success])
            llm.assert_called_once()

    def test_sheet_outside_ranking_can_be_checked(self):
        self.write(full_sheet())
        at = self.open()
        self.assertEqual(at.selectbox(key="pid").value, PID)
        self.assertTrue(any("현재 랭킹에 없는" in i.value for i in at.info))
        self.assertEqual(at.metric[0].label, "자료 준비도")

    def server(self):
        """실제 A 수집 + C의 API. 화면의 HTTP 요청만 TestClient로 돌린다."""
        from fastapi.testclient import TestClient
        from app.api.app import create_app
        from app.api.client import BeautyClient
        from app.orchestration.workflow import Workflow
        tokens = patch.dict(os.environ, {"LOCAL_TRIGGER_TOKEN": "t", "LOCAL_APPROVER_TOKEN": "a",
                                         "LOCAL_APPROVER_ID": "reviewer"})
        tokens.start()
        self.addCleanup(tokens.stop)
        flow = Workflow(collection=BeautyCollection(root=self.root))
        self.addCleanup(flow.close)
        http = TestClient(create_app(flow))

        def transport(request):
            got = http.request(request.method, str(request.url), headers=dict(request.headers), content=request.content)
            return httpx.Response(got.status_code, content=got.content, headers=dict(got.headers), request=request)
        client = patch("app.api.client.BeautyClient", side_effect=lambda *a: BeautyClient(
            *a, httpx.Client(transport=httpx.MockTransport(transport))))
        client.start()
        self.addCleanup(client.stop)
        return flow

    def button(self, at, label):
        return next(b for b in at.button if b.label == label)

    def test_approve_through_hitl2_and_stop(self):
        self.ranking()
        self.write(full_sheet())
        flow = self.server()
        at = self.open()
        self.click(at, "작업 시작")
        self.click(at, "작업 시작")
        self.assertEqual(len(flow.list_jobs()), 1)  # 두 번 눌러도 작업은 하나
        self.click(at, "상품 승인")
        self.assertEqual(flow.list_jobs()[0]["status"], "WAITING_ANALYSIS")
        self.assertTrue(self.button(at, "특징·이미지 승인").disabled)
        next(m for m in at.multiselect if m.label == "광고에 쓸 특징").set_value(["EFF1"])
        next(m for m in at.multiselect if m.label.startswith("광고에 쓸 이미지")).set_value(["IMG002"]).run()
        self.click(at, "특징·이미지 승인")
        snap = flow.list_jobs()[0]
        self.assertEqual(snap["status"], "WAITING_SCRIPT_APPROVAL")
        self.assertEqual([(f["feature_id"], f["approved_by"]) for f in snap["payload"]["verified_features"]],
                         [("EFF1", "reviewer")])
        self.assertEqual([i["image_id"] for i in snap["payload"]["verified_images"]], ["IMG002"])
        self.assertTrue(any("A 단계 완료" in s.value for s in at.success))
        self.assertFalse(any("승인" in b.label for b in at.button))  # HITL 3 버튼은 없다

    def test_product_without_sheet_cannot_be_approved(self):
        self.ranking()
        flow = self.server()
        at = self.open()
        self.click(at, "작업 시작")
        self.assertTrue(self.button(at, "상품 승인").disabled)
        self.click(at, "이 상품을 후보에서 제외")
        self.assertEqual([p["product_id"] for p in flow.list_jobs()[0]["payload"]["products"]], [PID2])
        self.click(at, "작업 취소")
        self.assertEqual(flow.list_jobs()[0]["status"], "REJECTED")

    def test_hitl1_is_on_ranking_tab_and_follows_choice(self):
        self.ranking()
        self.write(full_sheet())
        flow = self.server()
        at = self.open()
        self.click(at, "작업 시작")
        ranking, approval = at.tabs[0], at.tabs[3]
        self.assertIn("상품 승인", [b.label for b in ranking.button])
        self.assertNotIn("상품 승인", [b.label for b in approval.button])
        at.selectbox(key="pid").set_value(PID2).run()
        self.assertEqual(next(s for s in at.tabs[0].selectbox if s.label == "광고할 상품").value, PID2)
        self.assertTrue(self.button(at, "상품 승인").disabled)  # PID2는 시트가 없다
        at.selectbox(key="pid").set_value(PID).run()
        self.click(at, "상품 승인")
        self.assertEqual(flow.list_jobs()[0]["payload"]["selected_product"]["product_id"], PID)
        self.assertIn("특징·이미지 승인", [b.label for b in at.tabs[3].button])

    def test_choice_outside_job_is_warned(self):
        self.ranking()
        self.write(full_sheet())
        self.server()
        at = self.open()
        at.number_input(key="limit").set_value(1).run()
        self.click(at, "작업 시작")
        at.selectbox(key="pid").set_value(PID2).run()
        self.assertTrue(any("후보가 아닙니다" in w.value for w in at.warning))

    def test_table_row_sets_product(self):
        from app.collection import ui
        state = {"ranking_rows": {"selection": {"rows": [1]}}, "pid": PID}
        with patch.object(ui.st, "session_state", state):
            ui.pick_row([PID, PID2])
            self.assertEqual(state["pid"], PID2)
            state["ranking_rows"]["selection"]["rows"] = []
            ui.pick_row([PID, PID2])
            self.assertEqual(state["pid"], PID2)

    def test_reanalyze_reads_edited_sheet_then_reselect(self):
        self.ranking()
        self.write(full_sheet())
        flow = self.server()
        at = self.open()
        self.click(at, "작업 시작")
        self.click(at, "상품 승인")
        sheet = full_sheet()
        sheet["항목"]["용량"]["값"] = "80mL"
        self.write(sheet)
        self.assertTrue(self.button(at, "재분석").disabled)
        next(t for t in at.text_input if t.label == "재분석 사유").set_value("용량 수정").run()
        self.click(at, "재분석")
        claims = [f["claim"] for f in flow.list_jobs()[0]["payload"]["analysis"]["features"]]
        self.assertIn("용량: 80mL", claims)
        self.click(at, "상품 다시 고르기")
        self.assertEqual(flow.list_jobs()[0]["status"], "WAITING_SELECTION")

    def test_effect_order_and_orphan_support(self):
        from app.collection.ui import join_effects, split_effects
        effects, support = split_effects(full_sheet()["효능"])
        effects[0]["순서"], effects[1]["순서"] = 2, 1
        joined = join_effects(effects, support)
        self.assertEqual([r["이름"] for r in joined], ["진정", "보습"])
        self.assertEqual(joined[1]["근거특징"][0]["내용"], "히알루론산 함유")
        with self.assertRaises(CollectionError):
            join_effects(effects[1:], support)

    def test_photo_stays_in_folder_and_is_not_overwritten(self):
        from app.collection.ui import save_image
        self.assertEqual(save_image(self.root, "..\\..\\a.png", PNG), "images/a.png")
        with self.assertRaises(CollectionError):
            save_image(self.root, "a.png", PNG)
        with self.assertRaises(CollectionError):
            save_image(self.root, "b.png", b"<html>")


if __name__ == "__main__":
    unittest.main()
