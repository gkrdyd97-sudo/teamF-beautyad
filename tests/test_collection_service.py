"""A: 랭킹 수집·상품 분석 테스트. 외부 호출 없음(가짜 클립보드·가짜 LLM). 상품은 모두 가상이다."""
import contextlib
import copy
import hashlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.collection import worksheet
from app.collection.clipboard import import_ranking, parse
from app.collection.ranking import CollectionError
from app.collection.service import BeautyCollection
from app.creative.service import BeautyCreative
from app.orchestration.workflow import Workflow
from app.shared.schemas import Product, ReviewRequest
from app.video.teamf import TeamFWorkflow
from tests.test_creative_service import PLAN
from tests.test_video_service import IMG

RANK_URL = "https://www.oliveyoung.co.kr/store/main/getBestList.do"
PID, PID2 = "A000000001001", "A000000001002"
URL = "https://www.oliveyoung.co.kr/store/goods/getGoodsDetail.do?goodsNo="
NOW = datetime(2026, 12, 29, 4, 0, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + b"fake"
PRODUCT = Product(source="oliveyoung", product_id=PID, rank=1, name="가상 수분 크림",
                  product_url=URL + PID, source_url=RANK_URL, collected_at=NOW)


def full_sheet():
    sheet = worksheet.blank(PID, URL + PID)
    sheet["확인일시"] = "2026-12-29T13:00:00+09:00"
    values = {"상품명": "가상 수분 크림", "브랜드명": "가상랩", "용량": "50mL", "타깃": "20대 여성", "브랜드톤": "산뜻함",
              "브랜드색": "흰색", "추천피부타입": "건조한 피부", "후기사용감": "가볍다", "용기설명": "흰색 원통",
              "색질감": "반투명한 질감", "사용법": "세안 후 얇게 바른다", "제형종류": "크림"}
    for name, value in values.items():
        sheet["항목"][name] = {"값": value, "원문": "", "위치": ""}
    sheet["효능"] = [{"이름": "보습", "원문": "촉촉한 보습 케어", "위치": "상세 이미지 2번째",
                    "근거특징": [{"내용": "히알루론산 함유", "원문": "히알루론산 함유", "위치": "상세 이미지 3번째"}]},
                   {"이름": "진정", "원문": "편안한 진정 케어", "위치": "상세 이미지 4번째", "근거특징": []}]
    sheet["인증시험"] = [{"원문": "피부 자극 테스트 완료", "위치": "상세 이미지 5번째"}]
    sheet["이미지"] = [{"종류": "제품정면", "주소": "https://cdn.example.com/front.png", "원본주소": "",
                     "설명": "정면", "사용권": "확인"},
                    {"종류": "사용컷", "주소": "https://cdn.example.com/use.png", "원본주소": "", "설명": "", "사용권": "확인"}]
    sheet["비교자료"] = []
    return sheet


def comparison(**changes):
    return {"이미지ID": "C1", "유형": "설명도", "파일": "compare.png", "주소": "https://cdn.example.com/c.png",
            "원본주소": "https://brand.example.com/detail", "위치": "6번째", "왼쪽": "전", "오른쪽": "후",
            "주석원문": "이해를 돕기 위한 그림", "근거효능": "보습", "사용권": "확인", "검토결과": "광고 검토 대상", **changes}


def copied(body, source=RANK_URL):
    """브라우저가 클립보드에 남기는 HTML Format 모양."""
    head = f"Version:0.9\r\nStartHTML:0\r\nSourceURL:{source}\r\n" if source else "Version:0.9\r\n"
    return (head + f"<html><body><!--StartFragment-->{body}<!--EndFragment--></body></html>").encode() + b"\0"


def card(pid, badge, name, price="<span>20,000</span>원 <span>15,900</span>원", css=""):
    link = f"{URL}{pid}&amp;dispCatNo=9&amp;trackingCd=Best"
    return (f'<li><a href="{link}"><span>{badge}</span><img src="x.jpg"></a><a href="{link}"><span>가상랩</span>'
            f'<p class="{css}">{name}</p></a><p>{price}</p><button>장바구니</button></li>')


class ClipboardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_copy_to_collected_products(self):
        raw = copied(card(PID, 4, "가상 3,000원 할인 &amp; 크림") + card(PID2, 5, "선크림", "품절", "tx_name"),
                     RANK_URL + "?dispCatNo=9")
        import_ranking(self.root, raw)
        items = BeautyCollection(root=self.root).collect_products("oliveyoung", RANK_URL, 20)
        self.assertEqual([(p.rank, p.product_id, p.name, p.price_krw) for p in items],
                         [(4, PID, "가상 3,000원 할인 & 크림", 15900), (5, PID2, "선크림", None)])
        self.assertEqual(str(items[0].product_url), URL + PID)
        self.assertTrue(str(items[0].source_url).endswith("?dispCatNo=9"))
        self.assertEqual(len(BeautyCollection(root=self.root).collect_products("oliveyoung", RANK_URL, 1)), 1)

    def test_rank_falls_back_to_copy_order(self):
        products, basis = parse(copied(card(PID, "세일", "크림") + card(PID2, 7, "로션")), NOW)
        self.assertEqual([p.rank for p in products], [1, 2])
        self.assertIn("복사한 순서", basis)

    def test_bad_copy_keeps_previous_file(self):
        import_ranking(self.root, copied(card(PID, 1, "크림")))
        before = (self.root / "ranking.csv").read_bytes()
        good = card(PID, 1, "크림")
        for raw in (copied(good, ""), copied(good, "https://example.com/store/main/getBestList.do"),
                    copied(good, URL + PID), copied("<p>상품 없음</p>"), copied(card(PID, 1, "")[:120]),
                    copied(good.replace("www.oliveyoung.co.kr", "example.com"))):
            with self.subTest(raw=raw[:80]), self.assertRaises(CollectionError):
                import_ranking(self.root, raw)
        self.assertEqual((self.root / "ranking.csv").read_bytes(), before)
        self.assertEqual(len(list(self.root.iterdir())), 1)
        import_ranking(self.root, copied(card(PID2, 1, "로션")))
        backup = next(self.root.glob("ranking-*.csv"))
        self.assertEqual(backup.read_bytes(), before)

    def test_saved_page(self):
        page = (card(PID, "01", "크림", css="tx_name") + card(PID2, "02", "로션", css="tx_name")).encode()
        products, _ = parse(page, NOW, RANK_URL)
        self.assertEqual([(p.rank, p.name) for p in products], [(1, "크림"), (2, "로션")])
        for bad in (b"<h1>403</h1>", card(PID, "02", "크림").encode(), card(PID, "세일", "크림").encode()):
            with self.subTest(bad=bad[:60]), self.assertRaises(CollectionError):
                parse(bad, NOW, RANK_URL)
        saved = self.root / "page.html"
        saved.write_bytes(page)
        old = (datetime.now(timezone.utc) - timedelta(hours=30)).timestamp()
        with patch.dict(os.environ, {"TEAMF_COLLECTION_DIR": str(self.root)}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(worksheet.main(["import", "--file", str(saved)]), 0)
            os.utime(saved, (old, old))
            self.assertEqual(worksheet.main(["import", "--file", str(saved)]), 1)

    def test_import_command(self):
        out = io.StringIO()
        with patch.dict(os.environ, {"TEAMF_COLLECTION_DIR": str(self.root)}), contextlib.redirect_stdout(out), \
                patch("app.collection.clipboard.read_clipboard", return_value=copied(card(PID, 1, "크림"))):
            self.assertEqual(worksheet.main(["import"]), 0)
        self.assertIn("15,900원", out.getvalue())


class RankingFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def collect(self, rows, encoding="utf-8-sig"):
        text = ",".join(worksheet.COLUMNS) + "\n" + "\n".join(rows)
        (self.root / "ranking.csv").write_bytes(text.encode(encoding))
        return BeautyCollection(root=self.root).collect_products("oliveyoung", RANK_URL, 10)

    def row(self, pid="", when=None, url=URL + PID + "&dispCatNo=5"):
        when = when or datetime.now(timezone.utc)
        return f'1,{pid},가상 크림,"17,000원",{url},,,{when.isoformat()}'

    def test_reads_excel_encodings_and_id_from_url(self):
        for encoding in ("utf-8-sig", "cp949"):
            product = self.collect([self.row()], encoding)[0]
            self.assertEqual((product.product_id, product.name, product.price_krw), (PID, "가상 크림", 17000))

    def test_bad_files_fail(self):
        old = datetime.now(timezone.utc) - timedelta(hours=30)
        for rows in ([], [self.row(when=old)], [self.row(pid="9")], [self.row(), self.row()]):
            with self.subTest(rows=rows), self.assertRaises(CollectionError):
                self.collect(rows)

    def test_unknown_source_or_page(self):
        self.collect([self.row()])
        for source, url in (("coupang", RANK_URL), ("oliveyoung", "https://example.com/rank")):
            with self.subTest(source=source), self.assertRaises(CollectionError):
                BeautyCollection(root=self.root).collect_products(source, url, 5)

    def test_missing_file_fails(self):
        with self.assertRaises(CollectionError):
            BeautyCollection(root=self.root).collect_products("oliveyoung", RANK_URL, 10)


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.assets = Path(tmp.name) / "c", Path(tmp.name) / "comparisons"
        (self.root / PID).mkdir(parents=True)
        (self.root / f"{PID}/compare.png").write_bytes(PNG)

    def service(self, sheet, llm=None):
        (self.root / f"{PID}/product.json").write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")
        return BeautyCollection(root=self.root, llm=llm or Mock(side_effect=AssertionError("AI 호출 없어야 함")),
                                comparison_dir=self.assets)

    def analyze(self, sheet, llm=None, feedback=""):
        return self.service(sheet, llm).analyze_product(PRODUCT, feedback=feedback)

    def claims(self, candidate):
        return {f.feature_id: f.claim for f in candidate.features}

    def test_full_template(self):
        c = self.analyze(full_sheet())
        claims = self.claims(c)
        self.assertEqual(c.ad_fit_score, 100)
        self.assertEqual((claims["EFF1"], claims["EFF2"]), ("대표 효능: 보습", "진정"))
        self.assertEqual(claims["EFF1-WHY1"], "히알루론산 함유")
        self.assertEqual(claims["CERT1"], "인증·시험 문구: 피부 자극 테스트 완료")
        self.assertEqual([i.image_id for i in c.detail.images], ["packshot:1", "IMG002"])
        kinds = {e.evidence_id: e.source_type for e in c.detail.evidence}
        target = next(f for f in c.features if f.feature_id == "TARGET")
        self.assertEqual(kinds[target.evidence_ids[0]], "manual")

    def test_analysis_is_repeatable(self):
        self.assertEqual(self.analyze(full_sheet()), self.analyze(full_sheet()))

    def test_uncertified_functional_words_never_reach_claims(self):
        sheet = full_sheet()
        sheet["효능"].insert(0, {"이름": "주름", "원문": "주름 케어", "위치": ""})
        sheet["인증시험"].append({"원문": "미백 시험 완료", "위치": ""})
        sheet["기능성인증"]["미백"]["인증"] = True  # 원문 없음 → 인정하지 않음
        c = self.analyze(sheet)
        self.assertEqual(self.claims(c)["EFF1"], "대표 효능: 보습")
        self.assertFalse([x for x in self.claims(c).values() if "주름" in x or "미백" in x])
        self.assertIn("주름", c.reason)
        sheet["기능성인증"]["주름"] = {"인증": True, "원문": "주름 기능성 화장품", "위치": "하단"}
        claims = self.claims(self.analyze(sheet))
        self.assertEqual((claims["EFF1"], claims["FUNC-주름"]), ("대표 효능: 주름", "기능성 인증: 주름"))

    def test_missing_optional_is_reported_and_missing_essential_fails(self):
        sheet = full_sheet()
        sheet["항목"]["용량"]["값"] = ""
        c = self.analyze(sheet)
        self.assertLess(c.ad_fit_score, 100)
        self.assertIn("빠진 항목: 용량", c.reason)
        for key, value in (("효능", [{"이름": "보습", "원문": ""}]), ("이미지", [])):
            with self.subTest(key=key), self.assertRaises(CollectionError):
                self.analyze({**full_sheet(), key: value})

    def test_images_need_rights_and_non_store_address(self):
        sheet = full_sheet()
        sheet["이미지"][0]["사용권"] = "미확인"
        sheet["이미지"].append(dict(sheet["이미지"][1], 주소="https://image.oliveyoung.co.kr/a.jpg"))
        c = self.analyze(sheet)
        self.assertEqual([i.image_id for i in c.detail.images], ["IMG002"])
        self.assertIn("제품 정면 사진", c.reason)

    def test_no_certification_is_passed_on(self):
        sheet = full_sheet()
        self.assertIn("기능성 인증 여부 미확인", self.analyze(sheet).reason)
        sheet["기능성인증"]["미백"]["원문"] = "기능성 심사필 여부: 해당사항 없음"
        c = self.analyze(sheet)
        self.assertEqual(self.claims(c)["FUNC-NONE"], "기능성 인증: 해당 없음")
        self.assertNotIn("미확인", c.reason)

    def test_trial_images_are_labelled(self):
        sheet = full_sheet()
        sheet["이미지"] = [{"종류": "제품정면", "주소": "https://image.oliveyoung.co.kr/a.png", "파일": "compare.png",
                         "사용권": "시험용"}]
        c = self.analyze(sheet)
        self.assertEqual([i.image_id for i in c.detail.images], ["packshot:1"])
        self.assertIn("실제 광고 사용 금지", c.reason)
        self.assertIn("실제 광고 사용 금지", c.detail.evidence[-1].locator)
        self.assertEqual(c.detail.evidence[-1].asset_ref, "sha256:" + hashlib.sha256(PNG).hexdigest())
        sheet["이미지"][0]["파일"] = "없음.png"
        with self.assertRaises(CollectionError):
            self.analyze(sheet)

    def test_comparison_for_ads_or_internal(self):
        digest = hashlib.sha256(PNG).hexdigest()
        c = self.analyze({**full_sheet(), "비교자료": [comparison()]})
        self.assertEqual(c.detail.images[-1].image_id, f"comparison:ad:diagram:EFF1:{digest}")
        self.assertEqual((self.assets / digest).read_bytes(), PNG)
        for changes in ({"사용권": "미확인"}, {"주석원문": ""}, {"유형": "시험그래프"}, {"파일": "../product.json"},
                        {"유형": "전후사진"}, {"검토결과": "내부 참고"}, {"근거효능": "탄력"}):
            with self.subTest(changes=changes):
                c = self.analyze({**full_sheet(), "비교자료": [comparison(**changes)]})
                self.assertEqual(c.detail.images[-1].image_id, "comparison:internal:C1")

    def test_ai_only_keeps_text_found_in_source(self):
        sheet = full_sheet()
        sheet.update({"효능": [], "상세페이지_원문": "촉촉한 보습 케어\n판테놀 함유 크림 50mL 대용량"})
        sheet["항목"]["용량"]["값"] = ""
        sheet["항목"]["브랜드명"]["값"] = ""
        llm = Mock(return_value={
            "items": [{"field": "용량", "value": "50mL", "quote": "크림 50mL 대용량"},
                      {"field": "브랜드명", "value": "지어낸 브랜드", "quote": "지어낸 브랜드"},
                      {"field": "상품명", "value": "크림", "quote": "크림"}],
            "effects": [{"name": "보습", "quote": "촉촉한 보습 케어", "support": ["판테놀 함유", "72시간 지속"]}]})
        c = self.analyze(sheet, llm, feedback="용량 확인")
        claims = self.claims(c)
        self.assertEqual((claims["VOLUME"], claims["EFF1-WHY1"]), ("용량: 50mL", "판테놀 함유"))
        self.assertNotIn("BRAND", claims)
        self.assertEqual(claims["NAME"], "상품명: 가상 수분 크림")  # 사람이 적은 값 우선
        self.assertIn("2건 제외", c.reason)
        self.assertIn("용량 확인", llm.call_args.args[1])

    def test_ai_failure_is_visible(self):
        sheet = {**full_sheet(), "상세페이지_원문": "촉촉한 보습 케어"}
        c = self.analyze(sheet, Mock(side_effect=RuntimeError("비밀 내용")))
        self.assertIn("AI 추출 실패(RuntimeError)", c.reason)
        self.assertNotIn("비밀", c.reason)

    def test_wrong_or_missing_sheet(self):
        with self.assertRaises(CollectionError):
            self.analyze({**full_sheet(), "상품ID": "2"})
        other = PRODUCT.model_copy(update={"product_id": "../" + PID})
        with self.assertRaises(CollectionError):
            BeautyCollection(root=self.root).analyze_product(other)

    @staticmethod
    def approve(flow, state, **ids):
        r = state["review"]
        return flow.review(state["job_id"], ReviewRequest(
            request_id="t-" + r["review_id"], review_id=r["review_id"], stage=r["stage"],
            target_hash=r["target_hash"], action="approve", **ids), "tester")

    @patch.dict(os.environ, {"TEAMF_MODEL_URL": IMG})
    def test_real_workflow_to_script_approval(self):
        service = self.service({**full_sheet(), "비교자료": [comparison()]})
        import_ranking(self.root, copied(card(PID, 1, PRODUCT.name)))
        plan = copy.deepcopy(PLAN)
        for scene, seconds in zip(plan["scenes"], [3, 3, 4, 7, 3]):
            scene["seconds"] = seconds
        plan.update(hero_feature_id="EFF1", used_feature_ids=["EFF1", "EFF1-WHY1"])
        video = Mock()
        flow = TeamFWorkflow(":memory:", ":memory:", collection=service,
                             creative=BeautyCreative(llm=lambda *_: copy.deepcopy(plan)), video=video)
        self.addCleanup(flow.close)
        state = flow.start("a", "oliveyoung", RANK_URL)
        self.assertEqual(state["status"], "WAITING_SELECTION")
        state = self.approve(flow, state, product_id=PID)
        self.assertEqual(state["status"], "WAITING_ANALYSIS")
        a = state["payload"]["analysis"]
        state = self.approve(flow, state, product_id=PID, feature_ids=[f["feature_id"] for f in a["features"]],
                             image_ids=[i["image_id"] for i in a["detail"]["images"]])
        self.assertEqual(state["status"], "WAITING_SCRIPT_APPROVAL")
        scenes = state["review"]["target"]["scenes"]
        self.assertIn("보습 고민", scenes[0]["description"])
        self.assertIn("comparison:ad:diagram:EFF1", scenes[3]["description"])
        self.assertIn("[end_card:packshot:1]", scenes[4]["description"])
        self.assertIn("제형 판단: cream · 바르는 부위: 오른쪽 볼", scenes[4]["description"])
        video.submit_video.assert_not_called()

    def test_collection_failure_is_not_no_new_products(self):
        service = self.service(full_sheet())
        flow = Workflow(collection=service)
        self.addCleanup(flow.close)
        self.assertEqual(flow.start("f", "oliveyoung", RANK_URL)["status"], "FAILED")


class WorksheetCommandTest(unittest.TestCase):
    def test_new_never_overwrites_and_check_reports(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TEAMF_COLLECTION_DIR": tmp}):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(worksheet.main(["ranking"]), 0)
                url = URL + PID + "&dispCatNo=3"
                self.assertEqual(worksheet.main(["new", url]), 0)
                self.assertEqual(worksheet.main(["new", url]), 1)
                self.assertEqual(worksheet.main(["check", PID]), 1)
                path = Path(tmp) / f"{PID}/product.json"
                path.write_text(json.dumps(full_sheet(), ensure_ascii=False), encoding="utf-8")
                self.assertEqual(worksheet.main(["check", PID]), 0)
            self.assertIn("덮어쓰지 않음", err.getvalue())
            self.assertIn("상품명 값 없음", err.getvalue())
            self.assertIn("100점", out.getvalue())


if __name__ == "__main__":
    unittest.main()
