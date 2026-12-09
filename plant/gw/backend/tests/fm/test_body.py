"""02 7.2 본문 틀과 본문 검사: `form_body_check`(본문 JSON 꼴·필수·형식·금액 원천·계산 덮어쓰기·자유 본문 거르기·ERP 조각)와 틀의 새 판."""

from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from plant_common.errors import Conflict, Invalid

from gw.modules.fm import services as fm
from gw.modules.fm.body import CalcError, calc_eval, calc_names, sanitize_html
from gw.modules.sy.services import env_set

from .conftest import new_form

SYS = 1


def appr_body(**over) -> dict:
    """7.2절 예시 모양의 품의서 본문(올바른 값)."""
    b = {"tpl_cd": "TPL_APPR", "tpl_rev": 1, "parts": [
        {"part_no": 1, "kind": "머리표", "src": "입력", "items": [
            {"key": "exec_date", "value": "2027-01-25"}, {"key": "pjt_no", "value": "HRS-260302-001"}, {"key": "vendor", "value": "가나 상사"}]},
        {"part_no": 2, "kind": "명세표", "src": "입력", "rows": [
            {"item": "용접 보호구", "qty": 40, "unit": "개", "unit_price": 35000},
            {"item": "장갑", "spec": "L", "qty": 2.5, "unit_price": 1000}]},
        {"part_no": 3, "kind": "자유 본문", "src": "입력", "html": "<p>현장 안전 보호구 보충</p>"}]}
    b.update(over)
    return b


def check(s, body, mode="상신", cd="GEN_APPR"):
    return fm.form_body_check(fm.form_get(cd, session=s)["form_seq"], body, mode, session=s)


def errs(r):
    return {(e["part_no"], e["key"], e["row"]) for e in r["errors"]}


def test_valid_body_and_recalc_72(db):  # 02 7.2 2·3·4: 계산식 칸과 합계는 서버가 다시 계산해 덮어쓴다(화면이 보낸 값을 믿지 않는다), 결재 금액
    with db() as s:
        b = appr_body()
        b["parts"][1]["rows"][0]["amount"] = 1  # 화면이 틀린 값을 보냈다
        b["parts"][1]["total"] = {"amount": 7}
        r = check(s, b)
        assert r["ok"] is True and r["errors"] == []
        rows = r["body"]["parts"][1]["rows"]
        assert rows[0]["amount"] == 1_400_000 and rows[1]["amount"] == 2500  # 2.5 × 1000
        assert r["body"]["parts"][1]["total"] == {"amount": 1_402_500}
        assert r["amount"] == Decimal(1_402_500) and isinstance(r["amount"], Decimal)  # 결재 금액 = 명세표 금액 합계
        assert r["body"]["tpl_cd"] == "TPL_APPR" and r["body"]["tpl_rev"] == 1
        p1 = r["body"]["parts"][0]
        assert p1["kind"] == "머리표" and p1["items"][0] == {"key": "exec_date", "label": "집행 예정일", "value": "2027-01-25"}
        assert [c["key"] for c in r["body"]["parts"][1]["cols"]][:2] == ["item", "spec"]
        assert r["body"]["parts"][2]["html"] == "<p>현장 안전 보호구 보충</p>"
        assert len(r["erp_hash"]) == 64


def test_amount_rounding_72(db):  # 02 7.2 3: 금액은 원 단위 반올림(0.5는 올림)
    with db() as s:
        b = appr_body()
        b["parts"][1]["rows"] = [{"item": "x", "qty": 0.25, "unit_price": 3}]  # 0.75 → 1
        r = check(s, b)
        assert r["body"]["parts"][1]["rows"][0]["amount"] == 1 and r["amount"] == Decimal(1)
        b["parts"][1]["rows"] = [{"item": "x", "qty": 0.5, "unit_price": 5}]  # 2.5 → 3
        assert check(s, b)["amount"] == Decimal(3)


def test_draft_mode_skips_required_72(db):  # 02 7.2 mode: 임시저장은 필수 검사를 생략한다(형식은 본다)
    with db() as s:
        r = check(s, {"tpl_cd": "TPL_APPR", "tpl_rev": 1, "parts": []}, "임시저장")
        assert r["ok"] is True and r["amount"] == Decimal(0)
        assert [p["kind"] for p in r["body"]["parts"]] == ["머리표", "명세표", "자유 본문"]  # 빈 조각을 틀대로 채운다
        r = check(s, {"parts": [{"part_no": 1, "items": [{"key": "exec_date", "value": "2027-13-45"}]}]}, "임시저장")
        assert r["ok"] is False and errs(r) == {(1, "exec_date", None)}  # 형식 오류는 임시저장에서도 막는다
        assert check(s, {"parts": []}, "상신")["ok"] is False


def test_required_checks_on_submit_72(db):  # 02 7.2 2: 필수 조각·칸·행 수 범위(상신)
    with db() as s:
        r = check(s, {"tpl_cd": "TPL_APPR", "tpl_rev": 1, "parts": []})
        keys = errs(r)
        assert (1, "exec_date", None) in keys  # 필수 칸
        assert (2, None, None) in keys  # 명세표 1행 이상
        assert (3, None, None) in keys  # 필수 자유 본문
        b = appr_body()
        b["parts"][1]["rows"] = [{"item": "", "qty": None, "unit_price": None}]
        r = check(s, b)
        assert {(2, "item", 1), (2, "qty", 1), (2, "unit_price", 1)} <= errs(r)
        assert not any(k[1] == "amount" for k in errs(r))  # 계산 칸은 필수 검사를 하지 않는다
        b = appr_body()
        b["parts"][2]["html"] = "<p>  </p>"
        assert (3, None, None) in errs(check(s, b))  # 태그만 있는 본문은 비었다


def test_type_checks_72(db):  # 02 7.2 2: 형식(날짜·숫자 소수 자리·금액 정수·글 길이)
    with db() as s:
        b = appr_body()
        b["parts"][0]["items"][0]["value"] = "2027-02-30"
        b["parts"][0]["items"][1]["value"] = "X" * 21  # 글 20
        b["parts"][1]["rows"][0]["qty"] = 1.234  # 소수 2자리
        b["parts"][1]["rows"][0]["unit_price"] = 10.5  # 금액은 정수
        b["parts"][1]["rows"][1]["item"] = "가" * 51
        b["parts"][1]["rows"][1]["qty"] = "열"
        r = check(s, b)
        assert errs(r) == {(1, "exec_date", None), (1, "pjt_no", None), (2, "qty", 1), (2, "unit_price", 1), (2, "item", 2), (2, "qty", 2)}
        assert all(e["message"] for e in r["errors"])
        b = appr_body()
        b["parts"][0]["items"][0]["value"] = 20270125  # 날짜는 문자열
        assert (1, "exec_date", None) in errs(check(s, b))
        b = appr_body()
        b["parts"][1]["rows"][0]["qty"] = True  # 불리언은 숫자가 아니다
        assert (2, "qty", 1) in errs(check(s, b))


def test_unknown_parts_and_fields_dropped_72(db):  # 02 7.2 2: 틀에 없는 조각·칸은 버린다
    with db() as s:
        b = appr_body()
        b["parts"].append({"part_no": 9, "kind": "자유 본문", "src": "입력", "html": "<p>x</p>"})
        b["parts"][0]["items"].append({"key": "evil", "value": "x"})
        b["parts"][1]["rows"][0]["evil"] = "x"
        r = check(s, b)
        assert r["ok"] and len(r["body"]["parts"]) == 3
        assert "evil" not in str(r["body"])


def test_row_limits_72(db):  # 02 7.2 2·6.3: 행 수 범위(조각의 row_max, 환경설정 fm.spec_row_max가 상한)
    with db() as s:
        b = appr_body()
        b["parts"][1]["rows"] = [{"item": f"i{n}", "qty": 1, "unit_price": 1} for n in range(5)]
        env_set("fm.spec_row_max", "3", session=s)
        r = check(s, b)
        assert not r["ok"] and (2, None, None) in errs(r) and len(r["body"]["parts"][1]["rows"]) == 3
        env_set("fm.spec_row_max", "100", session=s)
        assert check(s, b)["ok"]
        b["parts"][1]["rows"] = [{"item": f"i{n}", "qty": 1, "unit_price": 1} for n in range(101)]
        assert not check(s, b)["ok"]  # 조각의 row_max 100


def test_negative_amount_72(db):  # 02 7.2 4: 결재 금액이 음수면 오류
    with db() as s:
        b = appr_body()
        b["parts"][1]["rows"] = [{"item": "반품", "qty": -1, "unit_price": 1000}]
        r = check(s, b)
        assert not r["ok"] and r["amount"] == Decimal(-1000) and any("음수" in e["message"] for e in r["errors"])


def test_no_amount_form_72(db):  # 02 7.1 결재 금액: 금액 없는 양식(기안서)은 NULL
    with db() as s:
        r = check(s, {"tpl_cd": "TPL_DRAFT", "tpl_rev": 1, "parts": [
            {"part_no": 1, "items": [{"key": "enforce_date", "value": "2027-01-14"}, {"key": "coop_dept", "value": "D120"}]},
            {"part_no": 3 - 1, "html": "<p>본문</p>"}]}, cd="GEN_DRAFT")
        assert r["ok"] and r["amount"] is None
        assert r["body"]["parts"][0]["items"][1]["value"] is None  # 안 쓴 선택 칸(관련 프로젝트번호)


def test_free_body_whitelist_72(db):  # 02 7.2 5: 서식 허용 목록으로 걸러 다시 쓴다(속성 없음, script·iframe·img·a·table·form·주석은 내용째)
    cases = {
        "<p>안녕</p>": "<p>안녕</p>",
        "<p onclick=\"x()\" style='color:red' class=a>가</p>": "<p>가</p>",
        "<p>가<script>alert(1)</script>나</p>": "<p>가나</p>",
        "<iframe src=//x><p>안</p></iframe><p>밖</p>": "<p>밖</p>",
        "<p>가<img src=x onerror=y>나</p>": "<p>가나</p>",
        "<p>가<a href='http://x'>링크</a>나</p>": "<p>가나</p>",
        "<table><tr><td>표</td></tr></table><p>뒤</p>": "<p>뒤</p>",
        "<form><input></form><p>뒤</p>": "<p>뒤</p>",
        "<p>가<!-- 주석 -->나</p>": "<p>가나</p>",
        "<div><span>글</span></div>": "글",  # 허용 목록 밖 태그는 벗기고 글자만
        "<ul><li><strong>a</strong><em>b</em></li></ul><ol><li>c</li></ol>": "<ul><li><strong>a</strong><em>b</em></li></ul><ol><li>c</li></ol>",
        "<h3>제목</h3><h4>소</h4><blockquote>인용</blockquote><u>밑</u><s>줄</s><b>굵</b><i>기</i>": "<h3>제목</h3><h4>소</h4><blockquote>인용</blockquote><u>밑</u><s>줄</s><b>굵</b><i>기</i>",
        "첫줄<br>둘째<br/>": "첫줄<br>둘째<br>",
        "<p>닫지 않음": "<p>닫지 않음</p>",
        "<p>a &lt;script&gt; &amp; b</p>": "<p>a &lt;script&gt; &amp; b</p>",  # 글자로 온 꺾쇠는 글자로 남는다
        "<style>p{}</style><p>x</p>": "<p>x</p>",
        "<script><script>x</script>y</script><p>z</p>": "y<p>z</p>",  # 첫 </script>가 script를 닫는다(브라우저도 같다). 남은 y는 글자일 뿐이다
        "<img src=x /><p>q</p>": "<p>q</p>",
        "<svg><p>x</p></svg><p>y</p>": "<p>y</p>",
    }
    for raw, want in cases.items():
        assert sanitize_html(raw) == want, raw
    for raw in ("<a href=javascript:alert(1)>x</a>", "<p style=x>a</p>"):
        out = sanitize_html(raw)
        assert "javascript" not in out and "style" not in out and "href" not in out


def test_free_body_filtered_in_check_and_size_72(db):  # 02 7.2 5: 검사 처리가 본문을 거른다, 크기는 fm.body_html_max_kb
    with db() as s:
        b = appr_body()
        b["parts"][2]["html"] = "<p onclick=x>가<script>y</script></p><a href=http://x>z</a>"
        assert check(s, b)["body"]["parts"][2]["html"] == "<p>가</p>"
        b["parts"][2]["html"] = "<p>" + "가" * 1000 + "</p>"
        env_set("fm.body_html_max_kb", "1", session=s)
        r = check(s, b)
        assert not r["ok"] and any("KB" in e["message"] for e in r["errors"]) and r["body"]["parts"][2]["html"] == ""
        env_set("fm.body_html_max_kb", "200", session=s)
        assert check(s, b)["ok"]
        b["parts"][2]["html"] = 5
        assert not check(s, b)["ok"]


def test_bad_shape_and_template_72(db):  # 02 7.2 1: 본문 JSON 꼴, tpl_cd·tpl_rev가 그 양식의 틀(또는 옛 판)인지
    with db() as s:
        for bad in (None, "x", [], {}, {"parts": "x"}):
            r = check(s, bad)
            assert r["ok"] is False and r["body"] is None and r["amount"] is None and r["errors"][0]["message"]
        r = check(s, appr_body(tpl_cd="TPL_DRAFT"))
        assert not r["ok"] and "틀" in r["errors"][0]["message"]
        r = check(s, appr_body(tpl_rev=2))  # 지금 판(1)보다 새 판은 없다
        assert not r["ok"]
        assert check(s, {k: v for k, v in appr_body().items() if k != "tpl_rev"})["ok"]  # 판이 없으면 지금 판
        with pytest.raises(Invalid):
            check(s, appr_body(), "엉뚱")


def test_old_template_rev_accepted_72(db):  # 02 7.2 1: 임시저장 문서가 판이 오르기 전에 만들어졌으면 옛 판으로 검사한다
    with db() as s:
        spec = fm.tpl_get("TPL_DRAFT", session=s)
        parts = [{"kind": p["kind"], "src": p["src"], "title": p["title"], "required": p["required"], "fields": [
            {k: f[k] for k in ("key", "label", "type", "required", "max_len")} for f in p["fields"]]} for p in spec["parts"]]
        parts[0]["fields"].append({"key": "extra", "label": "추가", "type": "글", "required": True, "max_len": 10})
        new = fm.tpl_new_rev("TPL_DRAFT", parts, user_seq=SYS, session=s)
        assert new["tpl_rev"] == 2
        old_body = {"tpl_cd": "TPL_DRAFT", "tpl_rev": 1, "parts": [{"part_no": 2, "html": "<p>본문</p>"}]}
        r = check(s, old_body, cd="GEN_DRAFT")
        assert r["ok"] and r["body"]["tpl_rev"] == 1  # 옛 판: 추가 칸이 없다
        r = check(s, {**old_body, "tpl_rev": 2}, cd="GEN_DRAFT")
        assert not r["ok"] and (1, "extra", None) in errs(r)  # 새 판: 새 필수 칸
        assert not check(s, {**old_body, "tpl_rev": 3}, cd="GEN_DRAFT")["ok"] and not check(s, {**old_body, "tpl_rev": 0}, cd="GEN_DRAFT")["ok"]


def test_code_emp_dept_fields_72(db):  # 02 7.2 2: 코드는 code_list의 값, 사원은 emp_get, 부서는 dept_get
    with db() as s:
        tpl = [{"kind": "머리표", "fields": [
            {"key": "grade", "label": "등급", "type": "코드", "code_major": "1508"}, {"key": "who", "label": "담당", "type": "사원"},
            {"key": "dept", "label": "부서", "type": "부서"}, {"key": "ok", "label": "확인", "type": "체크", "required": True}]}]
        fm.tpl_new_rev("TPL_TST", tpl, user_seq=SYS, tpl_name="시험", tpl_kind="일반", session=s)
        seq = fm.form_save(new_form(tpl_cd="TPL_TST"), user_seq=SYS, session=s)["form_seq"]
        item = lambda k, v: {"key": k, "value": v}  # noqa: E731
        good = {"parts": [{"part_no": 1, "items": [item("grade", "대외비"), item("who", "150012"), item("dept", "D310"), item("ok", True)]}]}
        r = fm.form_body_check(seq, good, "상신", session=s)
        assert r["ok"], r["errors"]
        vals = {i["key"]: i["value"] for i in r["body"]["parts"][0]["items"]}
        assert vals == {"grade": "1508003", "who": "150012", "dept": "D310", "ok": True}  # 이름으로 와도 코드값으로
        bad = {"parts": [{"part_no": 1, "items": [item("grade", "1508999"), item("who", "000000"), item("dept", "ZZ9"), item("ok", "예")]}]}
        r = fm.form_body_check(seq, bad, "상신", session=s)
        assert {e["key"] for e in r["errors"]} == {"grade", "who", "dept", "ok"}


def test_erp_parts_shape_only_72(db):  # 02 7.2 6: ERP 조각은 모양만 본다. 값은 고치지 않는다. 결재 금액은 IF-GW-02가 준다(None)
    with db() as s:
        erp_head = {"part_no": 1, "kind": "머리표", "src": "ERP", "items": [
            {"key": "slip_no", "label": "전표번호", "value": "20270115-0012"}, {"key": "dr_total", "label": "합계", "value": "4620000.00"}]}
        erp_spec = {"part_no": 2, "kind": "명세표", "src": "ERP", "cols": [{"key": "acct", "label": "계정과목", "type": "글"}],
                    "rows": [{"acct": "복리후생비", "extra": {"a": 1}}], "total": {"dr_amt": 4620000}}
        body = {"tpl_cd": "TPL_ERP_SLIP", "tpl_rev": 1, "parts": [erp_head, erp_spec]}
        r = check(s, body, cd="ERP_SLIP")
        assert r["ok"] and r["amount"] is None
        assert r["body"]["parts"] == [erp_head, erp_spec]  # 고치지 않는다
        assert r["body"]["parts"][1] is not erp_spec  # 깊은 복사
        h1 = r["erp_hash"]
        body2 = copy.deepcopy(body)
        body2["parts"][1]["rows"][0]["acct"] = "접대비"
        assert check(s, body2, cd="ERP_SLIP")["erp_hash"] != h1  # ERP 조각이 달라지면 해시가 달라진다
        body3 = copy.deepcopy(body)
        body3["parts"].reverse()
        assert check(s, body3, cd="ERP_SLIP")["erp_hash"] == h1  # 조각 순서와 키 순서에 흔들리지 않는다
        for bad in ({"part_no": 1, "kind": "머리표", "src": "ERP", "items": "x"},
                    {"part_no": 1, "kind": "머리표", "src": "ERP", "items": [{"label": "키 없음"}]}):
            assert not check(s, {"parts": [bad, erp_spec]}, cd="ERP_SLIP")["ok"]
        assert not check(s, {"parts": [erp_head, {"part_no": 2, "cols": [{"label": "x"}], "rows": []}]}, cd="ERP_SLIP")["ok"]
        assert not check(s, {"parts": [erp_head, {"part_no": 2, "cols": [], "rows": "x"}]}, cd="ERP_SLIP")["ok"]
        r = check(s, {"parts": [erp_head]}, "상신", cd="ERP_SLIP")
        assert not r["ok"]  # 명세표 조각이 없다
        assert check(s, {"parts": [erp_head]}, "임시저장", cd="ERP_SLIP")["ok"]


def test_input_parts_ignore_erp_src_claims_72(db):  # 02 7.2: 입력 조각은 본문이 src를 바꿔 말해도 틀의 원천을 따른다
    with db() as s:
        b = appr_body()
        b["parts"][0]["src"] = "ERP"
        r = check(s, b)
        assert r["ok"] and r["body"]["parts"][0]["src"] == "입력"


# ---------------------------------------------------------------- 계산식 파서(6.3 calc_expr)

def test_calc_parser_63():  # 02 6.3: 같은 행 칸 키의 사칙연산만(eval 없음)
    v = {"a": Decimal(3), "b": Decimal(4), "c": None}
    assert calc_eval("a*b", v) == 12 and calc_eval("(a+b)*2-1", v) == 13 and calc_eval("a/b", v) == Decimal("0.75")
    assert calc_eval("-a+b", v) == 1 and calc_eval("a*c", v) is None and calc_eval("a/(b-4)", v) is None
    assert calc_names("qty*unit_price") == {"qty", "unit_price"}
    for bad in ("a+", "__import__('os')", "a**b", "a;b", "(a", "a b", "a.b", "", "1+*2"):
        with pytest.raises(CalcError):
            calc_names(bad)
    with pytest.raises(CalcError):
        calc_eval("zzz", v)


# ---------------------------------------------------------------- 본문 틀 새 판(6.3, 7.2)

def _parts(**amount_over):
    return [{"kind": "머리표", "fields": [{"key": "d", "label": "날짜", "type": "날짜"}]},
            {"kind": "명세표", "row_max": 10, "sum": True, "fields": [
                {"key": "q", "label": "수량", "type": "숫자", "decimals": 1}, {"key": "p", "label": "단가", "type": "금액"},
                {"key": "amt", "label": "금액", "type": "금액", "calc_expr": "q*p", "sum": True, "amount": True, **amount_over}]}]


def test_tpl_new_rev_moves_current_and_forms_63(db):  # 02 6.3: 판마다 한 행, 지금 판은 같은 tpl_cd에서 하나, fm_form.tpl_seq는 지금 판
    with db() as s:
        first = fm.tpl_new_rev("TPL_NEW", _parts(), user_seq=SYS, tpl_name="새 틀", tpl_kind="일반", session=s)
        assert (first["tpl_rev"], first["current"], first["tpl_kind"]) == (1, True, "일반")
        f = fm.form_save(new_form(tpl_cd="TPL_NEW", amount_src="body:2:amt:sum"), user_seq=SYS, session=s)
        assert f["tpl"]["tpl_seq"] == first["tpl_seq"]
        second = fm.tpl_new_rev("TPL_NEW", _parts(), user_seq=SYS, remark="고침", session=s)
        assert second["tpl_rev"] == 2 and second["tpl_seq"] != first["tpl_seq"] and second["tpl_name"] == "새 틀" and second["remark"] == "고침"
        assert fm.tpl_get("TPL_NEW", session=s)["tpl_rev"] == 2 and fm.tpl_get("TPL_NEW", 1, session=s)["current"] is False
        assert fm.tpl_get(first["tpl_seq"], session=s)["tpl_rev"] == 1 and fm.tpl_get("TPL_NOPE", session=s) is None
        assert fm.form_get(f["form_seq"], session=s)["tpl"]["tpl_rev"] == 2  # 양식이 새 판을 가리킨다
        cur = [t for t in fm.tpl_list(session=s) if t["tpl_cd"] == "TPL_NEW"]
        assert len(cur) == 1 and cur[0]["tpl_rev"] == 2 and cur[0]["revs"] == 2
        assert [t["tpl_cd"] for t in fm.tpl_list("연동", session=s)] == ["TPL_ERP_PJT_PUR", "TPL_ERP_PJT_BGT", "TPL_ERP_SLIP",
                                                                      "TPL_ERP_PUR", "TPL_ERP_PJT_OSC"]
        with pytest.raises(Conflict, match="종류"):
            fm.tpl_new_rev("TPL_NEW", _parts(), user_seq=SYS, tpl_kind="연동", session=s)


def test_tpl_rules_63(db):  # 02 6.3: 칸 키는 조각 안에서 유일, 결재 금액 칸은 틀 안에서 하나, 계산식은 같은 조각 칸만, 행 수 상한
    with db() as s:
        def new(parts, **kw):
            return fm.tpl_new_rev("TPL_RULES", parts, user_seq=SYS, tpl_name="규칙", tpl_kind=kw.pop("kind", "일반"), session=s)

        dup = _parts()
        dup[1]["fields"][1]["key"] = "q"
        with pytest.raises(Invalid, match="두 번"):
            new(dup)
        two = _parts()
        two[0]["fields"].append({"key": "m", "label": "금액", "type": "금액", "amount": True})
        with pytest.raises(Invalid, match="하나만"):
            new(two)
        for expr in ("zzz*p", "amt*2", "q*", "q**p"):
            bad = _parts()
            bad[1]["fields"][2]["calc_expr"] = expr
            with pytest.raises(Invalid, match="계산식"):
                new(bad)
        over = _parts()
        over[1]["row_max"] = 101
        with pytest.raises(Invalid, match="fm.spec_row_max"):
            new(over)
        for fld, msg in ((dict(key="Bad Key", label="x", type="글"), "칸 키"), (dict(key="a", label="x", type="없는형식"), "형식"),
                         (dict(key="a", label="x", type="코드"), "코드 대분류"), (dict(key="a", label="x", type="글", sum=True), "합계"),
                         (dict(key="a", label="", type="글"), "이름")):
            bad = _parts()
            bad[0]["fields"].append(fld)
            with pytest.raises(Invalid, match=msg):
                new(bad)
        noamt = _parts()
        noamt[1]["fields"][2]["sum"] = False
        with pytest.raises(Invalid, match="합계 칸"):
            new(noamt)
        with pytest.raises(Invalid, match="입력 조각"):
            new([{"kind": "자유 본문", "src": "ERP"}])
        with pytest.raises(Invalid):
            fm.tpl_new_rev("TPL_RULES", [], user_seq=SYS, tpl_name="규칙", tpl_kind="일반", session=s)
        with pytest.raises(Invalid):
            fm.tpl_new_rev("lower", _parts(), user_seq=SYS, tpl_name="규칙", tpl_kind="일반", session=s)
        with pytest.raises(Invalid, match="종류와 이름"):
            fm.tpl_new_rev("TPL_RULES", _parts(), user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="ERP"):
            new([{"kind": "머리표", "src": "입력", "fields": [{"key": "a", "label": "a", "type": "글"}]}], kind="연동")
        with pytest.raises(Invalid, match="자유 본문|머리표·명세표"):
            new([{"kind": "자유 본문", "src": "ERP"}], kind="연동")
        ok = new(_parts())
        assert ok["parts"][1]["row_min"] == 1 and ok["parts"][1]["row_max"] == 10 and ok["parts"][0]["head_cols"] == 2


def test_tpl_new_rev_keeps_amount_src_valid_63(db):  # 02 7.1: 양식의 결재 금액 칸이 새 판에서 깨지면 새 판을 만들지 않는다
    with db() as s:
        fm.tpl_new_rev("TPL_KEEP", _parts(), user_seq=SYS, tpl_name="유지", tpl_kind="일반", session=s)
        fm.form_save(new_form(tpl_cd="TPL_KEEP", amount_src="body:2:amt:sum"), user_seq=SYS, session=s)
        broken = _parts()
        broken[1]["fields"][2]["key"] = "amt2"
        broken[1]["fields"][2]["calc_expr"] = "q*p"
        with pytest.raises(Conflict, match="결재 금액 칸"):
            fm.tpl_new_rev("TPL_KEEP", broken, user_seq=SYS, session=s)
        assert fm.tpl_get("TPL_KEEP", session=s)["tpl_rev"] == 1  # 그대로
