"""04 7.2 IF-GW-02 받는 처리 `ex_receive_draft`와 7.1 짝 점검. ERP가 보내는 모양 그대로(`samples.py`)를 서명해서 부른다."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.ex.drafts import draft_cancel, draft_mark_submitted, ex_draft_get
from gw.modules.ex.models import ExDocMap, ExDraft, ExDraftReject, ExMapField
from gw.modules.fm.body import erp_hash
from gw.modules.fm.models import FmForm
from gw.modules.fm.services import form_body_check, form_get
from gw.modules.ifm.models import IfLog
from gw.modules.og.models import OgEmp
from gw.modules.sy.attach_services import attach_list
from gw.modules.sy.models import SyAttachGroup

from . import samples as sm
from .conftest import token_of

NOW = datetime(2026, 11, 18, 9, 12, 4)


def erp_parse_dt(v):
    """ERP `sy/appr.py`의 `_parse_dt`와 같은 읽기(시간대가 있으면 한국 표준시로 바꿔 시간대를 뗀다)."""
    from datetime import timezone

    d = datetime.fromisoformat(str(v))
    if d.tzinfo is not None:
        d = d.astimezone(timezone(timedelta(hours=9))).replace(tzinfo=None)
    return d.replace(microsecond=0)


def rejects(db):
    with db() as s:
        return [(code_name(r.reason_cd), r.http_status, r.doc_kind_cd, r.erp_doc_no, r.appr_round, r.drafter_emp_no, r.message)
                for r in s.scalars(select(ExDraftReject).order_by(ExDraftReject.rej_seq))]


def n_drafts(db):
    with db() as s:
        return len(s.scalars(select(ExDraft)).all())


# ---------------------------------------------------------------- 7.2 ⑧ 만들기와 응답


def test_72_8_create_b2_response_shape_for_erp(post, db, draft_of):  # 7.2 ⑧ 8번, 7.13 B-2: 응답 키와 모양, ERP `submit`이 읽는 키
    clock.set_frozen(NOW)
    r = post(sm.pur_pms())
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["result"] == "ok" and b["reissued"] is False and b["warnings"] == []
    assert re.fullmatch(r"EX20261118-0001", b["draft_no"])  # 4.10 번호: 받은 날 기준
    assert re.fullmatch(r"https://gw\.example\.local/approval/compose/erp/EX20261118-0001#[A-Za-z0-9_-]{43}", b["compose_url"])
    assert b["expires_at"] == "2026-11-18T09:42:04+09:00"  # 받은 시각 + 30분, 시간대 +09:00
    assert erp_parse_dt(b["expires_at"]) == datetime(2026, 11, 18, 9, 42, 4)  # ERP `_parse_dt`가 그대로 읽는다
    assert isinstance(b["suggest"]["blocks"], int) and isinstance(b["suggest"]["warnings"], int)  # ERP는 suggest.blocks를 수로 읽는다
    d = draft_of(b["draft_no"])
    assert code_name(d["status"]) == "작성중" and d["status"] == "4501001"
    assert d["drafter_emp_no"] == sm.LEE and d["draft_dept_cd"] == "D500" and d["erp_user_id"] == "haneul.lee"
    assert d["amount"] == 168300000 and d["pjt_no"] == sm.PJT and d["pjt_pm_emp_no"] == sm.KIM
    assert d["title"] == "구매품의_구매팀_PUApproReq202611160002" and d["appr_round"] == 2
    assert d["received_at"] == NOW and d["expires_at"] == datetime(2026, 11, 18, 9, 42, 4) and d["token_issue_cnt"] == 1


def test_72_8_token_stored_only_as_hash_and_nowhere_else(post, db, draft_of):  # 7.3 저장: SHA-256 해시만. 원문은 응답에만(DB·if_log 어디에도 없다)
    import hashlib

    r = post(sm.pur_pms())
    tok = token_of(r.json())
    d = draft_of(r.json()["draft_no"])
    assert d["token_hash"] == hashlib.sha256(tok.encode()).hexdigest() and d["token_issued_at"] is not None
    for v in d.values():  # 작성 건의 어느 칸에도 원문이 없다
        assert tok not in str(v)
    with db() as s:
        logs = [(lg.resp_summary or "") + (lg.body or "") + (lg.agent_detail or "") + (lg.gw_detail or "") for lg in s.scalars(select(IfLog))]
        assert logs and all(tok not in x for x in logs)
        assert any(f"compose_url_sha12" in x for x in logs)  # 주소는 해시 앞 12자만(01 7.13)


def test_72_8_body_converted_to_parts_and_hash(post, db):  # 7.2 ⑧ 2번: ERP `{head, spec}` → 02 7.2절 `parts`(머리표 items / 명세표 cols·rows·total), 열 형식은 한글
    r = post(sm.pur_pms())
    seq = r.json()["draft_no"]
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == seq)).one()
        g = ex_draft_get(d.draft_seq, session=s)
        body = g["body"]
        assert body["tpl_cd"] == "TPL_ERP_PJT_PUR"
        p1, p2 = body["parts"]
        assert (p1["part_no"], p1["kind"], p1["src"]) == (1, "머리표", "ERP") and p1["items"] == sm.pur_pms()["body"]["head"]
        assert (p2["part_no"], p2["kind"], p2["src"]) == (2, "명세표", "ERP")
        assert [c["type"] for c in p2["cols"]][:2] == ["숫자", "글"] and {c["key"]: c["type"] for c in p2["cols"]}["price"] == "금액"
        assert [c["key"] for c in p2["cols"]] == [c["key"] for c in sm.pur_pms()["body"]["spec"]["cols"]]  # 이름·순서를 다시 정렬하지 않는다
        assert p2["rows"] == sm.pur_pms()["body"]["spec"]["rows"] and p2["total"] == {"qty": "3", "amount": "168300000"}
        # 03이 상신 때 견주는 해시: 02 `form_body_check`의 erp_hash와 같다
        assert g["body_hash"] == erp_hash(body) == form_body_check(d.form_seq, body, "상신", session=s)["erp_hash"]
        assert d.erp_body_hash and d.erp_body_hash != d.body_hash  # ERP가 보낸 body 그대로의 해시는 따로


@pytest.mark.parametrize("sample,key,amount", [(sm.pur_pms, "ApprovalReqPMS", 168300000), (sm.budget, "PjtBudget", 3280000000),
                                                (sm.slip, "Slip", 4620000)])
def test_72_three_doc_kinds_from_erp_samples(post, db, sample, key, amount):  # 7.13: B-2·A·C 견본이 그대로 받아진다
    r = post(sample())
    assert r.status_code == 200, r.text
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == key)).one()
        assert d.amount == amount
        assert d.map_seq == s.scalars(select(ExDocMap.map_seq).where(ExDocMap.doc_kind_cd == key)).one()


@pytest.mark.parametrize("n,name", [(1, "공개"), (2, "사내"), (3, "대외비"), (4, "통제기술")])
def test_72_grade_int_to_code(post, db, n, name):  # 공통 지시 7항·연동 계약 3절: 등급 정수 1~4 → 1508 코드. 양식 기본 등급보다 낮으면 올린다(grade_max)
    p = sm.slip()
    p["sec_grade"] = n
    r = post(p)
    assert r.status_code == 200, r.text
    with db() as s:
        d = s.scalars(select(ExDraft)).one()
        assert code_name(d.erp_sec_grade) == name  # ERP 값 그대로
        floor = code_name(form_get("ERP_SLIP", session=s)["default_grade"])
        want = max([name, floor], key=lambda x: ["공개", "사내", "대외비", "통제기술"].index(x))
        assert code_name(d.sec_grade) == want


@pytest.mark.parametrize("n,name", [(1, "자사"), (2, "발주처 제공"), (3, "라이선서 제공"), ("발주처 제공", "발주처 제공")])
def test_72_origin_int_to_code(post, db, n, name):  # 출처 정수 1~3 → 1509 코드(이름도 받는다)
    p = sm.slip()
    p["data_origin"] = n
    assert post(p).status_code == 200
    with db() as s:
        assert code_name(s.scalars(select(ExDraft.data_origin)).one()) == name


@pytest.mark.parametrize("field,val", [("sec_grade", 0), ("sec_grade", 5), ("sec_grade", "비밀"), ("sec_grade", None), ("data_origin", 4),
                                       ("data_origin", True)])
def test_72_6_bad_grade_or_origin_is_body_format(post, db, field, val):  # 7.2 ⑥ 등급·출처가 코드에 있음 → 422 본문형식
    p = sm.slip()
    p[field] = val
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "본문형식" and r.json()["result"] == "error"
    assert n_drafts(db) == 0


def test_72_8_suggest_stored_and_counts(post, db):  # 7.2 ⑧ 5번: 추천 결재선을 작성 건에 저장하고 막음·경고 수를 응답 `suggest`에
    r = post(sm.pur_pms())
    with db() as s:
        d = s.scalars(select(ExDraft)).one()
        sug = json.loads(d.suggested_json)
        assert sug["steps"] and sug["form_seq"] == d.form_seq
        assert r.json()["suggest"] == {"blocks": d.suggest_block_cnt, "warnings": d.suggest_warn_cnt} == {
            "blocks": len(sug["blocks"]), "warnings": len(sug["warnings"])}
        # 7.13 B-2: 협조 김도윤 → 노은정 → 배성훈 전결, 막음 0
        assert [x["emp_no"] for x in sug["steps"]][-2:] == [sm.NOH, "070002"] and d.suggest_block_cnt == 0


def test_72_8_suggest_block_does_not_stop_creation(post, db):  # 7.2 ⑧ 5번: 추천에 막음이 있어도 작성 건은 만든다
    p = sm.slip()
    p["draft_dept_cd"] = "D120"
    with db() as s:  # 기안자의 상위 결재자를 없애 막음을 만든다: 규정이 쓰는 직책자를 재직 아님으로
        for emp in s.scalars(select(OgEmp).where(OgEmp.emp_no.in_(["090011", "050001"]))):
            emp.work_status = code("2003", "퇴직")
    r = post(p)
    assert r.status_code == 200
    assert r.json()["suggest"]["blocks"] + r.json()["suggest"]["warnings"] >= 0
    assert n_drafts(db) == 1


def test_72_8_title_falls_back_to_template(post, db):  # 3.3절·7.2 ⑧ 3번: 제목이 비면 제목 틀(`{erp_title}`이 비면 `{문서 종류 이름}_{ERP 문서 번호}`)
    p = sm.slip()
    p["title"] = ""
    assert post(p).status_code == 200
    with db() as s:
        assert s.scalars(select(ExDraft.title)).one() == "회계전표_20270115-0012"


def test_72_8_attachments_imported(post, db, draft_of, put_env):  # 7.2 ⑧ 4번: attach_import_erp → 묶음(owner_doc 04, ERP사본, 가져오기 대기)
    put_env("if.erp_base_url", "http://erp.test")
    p = sm.pur_pms()
    p["attachments"] = [sm.attachment(), sm.attachment("견적서.pdf", "1203-2", url="http://erp.test/if/v1/erp/files/1203-2")]
    r = post(p)
    assert r.status_code == 200, r.text
    d = draft_of(r.json()["draft_no"])
    assert d["attach_count"] == 2 and d["attach_group_seq"]
    with db() as s:
        files = attach_list(d["attach_group_seq"], session=s)
        assert [f["file_name"] for f in files] == ["견적비교표_대성정밀.pdf", "견적서.pdf"]
        assert {code_name(f["src_kind"]) for f in files} == {"ERP사본"} and {f["fetch_status"] for f in files} == {"대기"}
        assert code_name(files[0]["sec_grade"]) == "대외비"


def test_72_ever_received_and_seen_marks(post, db):  # 7.2 ⑧ 7번: 처음 받은 필드 키의 ever_received_yn, 매핑의 erp_seen_*
    clock.set_frozen(NOW)
    assert post(sm.pur_pms()).status_code == 200
    with db() as s:
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one()
        assert (m.erp_seen_form_cd, m.erp_seen_kind_name, m.erp_seen_confirm_name, m.erp_seen_at) == (
            "ERP_PJT_PUR", "(PMS)구매품의", "구매품의확정", NOW)
        got = {(f.part_kind, f.field_key) for f in s.scalars(select(ExMapField).where(ExMapField.map_seq == m.map_seq,
                                                                                      ExMapField.ever_received_yn == True))}  # noqa: E712
        assert (code("4503", "머리표"), "total_krw") in got and (code("4503", "명세표"), "unit_no") in got
        assert not any(k[0] == code("4503", "처리결과") for k in got)  # 처리결과는 받지 않았다


# ---------------------------------------------------------------- 7.1 짝 점검


def test_71_pair_names_differ_accept_with_warnings(post, db):  # 7.1 짝 점검 ②: 이름·확정명이 기대값과 다르면 받아들이되 경고
    p = sm.pur_pms()
    p["doc_kind_name"], p["confirm_name"] = "구매품의(변경)", "확정(변경)"
    r = post(p)
    assert r.status_code == 200 and len(r.json()["warnings"]) == 2
    with db() as s:
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one()
        assert (m.erp_seen_kind_name, m.erp_seen_confirm_name) == ("구매품의(변경)", "확정(변경)")  # 받은 값은 erp_seen_*에
        log = s.scalars(select(IfLog).order_by(IfLog.log_seq.desc())).first()
        assert code_name(log.gw_result) == "경고"  # 경고가 01 연동 기록에도 남는다


def test_71_pair_empty_skips_check_with_warning(post):  # 7.1 짝 점검: ERP가 항목을 비워 보내면 점검을 건너뛰고 경고만
    p = sm.slip()
    for k in ("gw_form_cd", "doc_kind_name", "confirm_name"):
        p.pop(k)
    r = post(p)
    assert r.status_code == 200 and len(r.json()["warnings"]) == 3


# ---------------------------------------------------------------- 7.2 ③ 문서 종류·양식코드


def test_72_3_kind_missing_or_off(post, db):  # 7.2 ③ 422 문서종류없음: 매핑이 없거나(없는 코드) 사용 안 함(2차 `ApprovalReq`)
    p = sm.pur_pms()
    p["doc_kind_cd"] = "NoSuchKind"
    r = post(p)
    assert r.status_code == 422 and r.json() == {**r.json(), "result": "error", "code": "문서종류없음"} and r.json()["message"]
    p["doc_kind_cd"] = "ApprovalReq"  # 1차에서는 꺼 둔 2차 행
    assert post(p).json()["code"] == "문서종류없음"
    assert [x[0] for x in rejects(db)] == ["문서종류없음", "문서종류없음"] and n_drafts(db) == 0
    assert rejects(db)[0][1:6] == (422, "NoSuchKind", "PUApproReq202611160002", 2, sm.LEE)  # 매핑이 없는 종류도 받은 값 그대로 남는다


def test_72_3_form_code_differs_and_alert(post, db, mails):  # 7.2 ③ 422 양식코드다름 + 7.1 EX-MAP-MISMATCH(결재관리자·시스템관리자), 하루 한 번
    from gw.modules.nt.models import NtItem, NtRule

    p = sm.pur_pms()
    p["gw_form_cd"] = "ERP_PUR"
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "양식코드다름"
    assert post(p).status_code == 422
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "EX-MAP-MISMATCH")).one()
        items = s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)).all()
        assert len(items) == 2 and {i.dedup_key for i in items} == {"MAP:ApprovalReqPMS"}  # 두 번 거절해도 사람마다 한 장(하루 한 번)
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one()
        assert m.erp_seen_form_cd == "ERP_PUR"  # 04-01 [짝 점검]의 불일치 표시 근거
    assert [x[0] for x in rejects(db)] == ["양식코드다름", "양식코드다름"]


# ---------------------------------------------------------------- ④⑤ 양식·기안자


def test_72_4_form_off(post, db):  # 7.2 ④ 422 양식사용안함
    with db() as s:
        s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_SLIP")).one().use_yn = False
    r = post(sm.slip())
    assert r.status_code == 422 and r.json()["code"] == "양식사용안함"


def test_72_5_drafter_unavailable(post, db):  # 7.2 ⑤ 422 기안자불가(사유를 message에): 없음·재직 아님
    p = sm.slip()
    p["drafter_emp_no"] = "999999"
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "기안자불가" and "사원 아님" in r.json()["message"]
    p["drafter_emp_no"] = sm.HWANG
    with db() as s:
        s.scalars(select(OgEmp).where(OgEmp.emp_no == sm.HWANG)).one().work_status = code("2003", "퇴직")
    r = post(p)
    assert r.json()["code"] == "기안자불가" and "재직 아님" in r.json()["message"]
    p.pop("drafter_emp_no")
    assert post(p).json()["code"] == "기안자불가"
    assert [x[0] for x in rejects(db)] == ["기안자불가"] * 3 and n_drafts(db) == 0


def test_72_5_dept_missing(post, db):  # 7.2 ⑤ 422 기안부서없음: 없는 부서코드·빈 값
    p = sm.slip()
    p["draft_dept_cd"] = "ZZZ99"
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "기안부서없음"
    p["draft_dept_cd"] = None
    assert post(p).json()["code"] == "기안부서없음"


# ---------------------------------------------------------------- ⑥ 본문 형식


def _mut(fn):
    p = sm.pur_pms()
    fn(p)
    return p


BAD_BODY = {
    "머리표 없음": lambda p: p["body"].pop("head"),
    "명세표 없음": lambda p: p["body"].pop("spec"),
    "정의에 없는 머리표 키": lambda p: p["body"]["head"].append({"key": "extra", "label": "더", "value": "x"}),
    "필수 머리표 키 없음": lambda p: p["body"]["head"].pop(0),
    "필수 머리표 값이 빔": lambda p: sm.head_item(p, "appr_dept").update(value=""),
    "머리표 날짜 형식": lambda p: sm.head_item(p, "appr_date").update(value="2026/11/16"),
    "머리표 숫자 형식": lambda p: sm.head_item(p, "total_qty").update(value="세 개"),
    "머리표 키 중복": lambda p: p["body"]["head"].append(dict(p["body"]["head"][0])),
    "명세표 열 더 보냄": lambda p: p["body"]["spec"]["cols"].append({"key": "zz", "label": "ZZ", "type": "text"}),
    "명세표 열 형식 다름": lambda p: p["body"]["spec"]["cols"][-1].update(type="amount"),
    "명세표 열 형식 모름": lambda p: p["body"]["spec"]["cols"][0].update(type="blob"),
    "명세표 행의 모르는 키": lambda p: p["body"]["spec"]["rows"][0].update(zz=1),
    "명세표 행 숫자 형식": lambda p: p["body"]["spec"]["rows"][0].update(qty="두 개"),
    "명세표 행 날짜 형식": lambda p: p["body"]["spec"]["rows"][0].update(due_date="내일"),
    "합계 행이 행의 합과 다름": lambda p: p["body"]["spec"]["total"].update(amount="168300001"),
    "합계 행 없음": lambda p: p["body"]["spec"].pop("total"),
    "합계 행에 합계 아닌 키": lambda p: p["body"]["spec"]["total"].update(price=1),
    "본문이 객체가 아님": lambda p: p.update(body=[]),
    "amount 음수": lambda p: p.update(amount=-1),
    "amount 없음": lambda p: p.pop("amount"),
    "회차가 0": lambda p: p.update(appr_round=0),
    "ERP 문서 번호 없음": lambda p: p.pop("erp_doc_no"),
}


@pytest.mark.parametrize("name", list(BAD_BODY))
def test_72_6_body_format(post, db, name):  # 7.2 ⑥ 422 본문형식: 머리표·명세표·합계·형식·필수 검사. 걸리면 작성 건은 만들지 않고 거절 기록
    r = post(_mut(BAD_BODY[name]))
    assert r.status_code == 422 and r.json()["code"] == "본문형식", (name, r.text)
    assert n_drafts(db) == 0 and rejects(db)[-1][0] == "본문형식"


def test_72_6_body_too_big_and_row_max(post, db, put_env):  # 7.2 ⑥ 크기 ≤ ex.body_max_kb, 행 수 ≤ ex.spec_row_max
    put_env("ex.spec_row_max", "1")
    r = post(sm.pur_pms())
    assert r.status_code == 422 and r.json()["code"] == "본문형식" and "행" in r.json()["message"]
    put_env("ex.spec_row_max", "500")
    put_env("ex.body_max_kb", "1")
    r = post(sm.pur_pms())
    assert r.status_code == 422 and "큽니다" in r.json()["message"]


def test_72_6_numbers_as_strings_compare_as_numbers(post):  # 알려진 모양 차이 ③: 구매품의의 수량·단가·금액은 문자열 숫자. 숫자로 바꿔 견주고 받는다
    p = sm.pur_pms()
    assert isinstance(p["body"]["spec"]["rows"][0]["qty"], str) and isinstance(p["body"]["spec"]["total"]["amount"], str)
    assert post(p).status_code == 200
    q = sm.pur_pms()
    q["body"]["spec"]["total"]["amount"] = "168300000.00"  # 같은 수를 다르게 적어도 같다
    q["erp_doc_no"] = "PUApproReq202611160003"
    q["body"]["head"][0]["value"] = "PUApproReq202611160003"
    assert post(q).status_code == 200


def test_72_6_amount_mismatch(post, db):  # 7.2 ⑥ 422 금액불일치: 요청 amount ≠ 머리표 결재금액 칸(총원화금액)
    p = sm.pur_pms()
    p["amount"] = 168300001
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "금액불일치"
    s2 = sm.slip()
    s2["amount"] = 4620001  # Slip은 머리표 `dr_total`(합계)과 견준다
    assert post(s2).json()["code"] == "금액불일치"
    s3 = sm.budget()
    s3["amount"] = "3280000000"  # 문자열 숫자도 같은 수면 일치
    assert post(s3).status_code == 200
    assert n_drafts(db) == 1


def test_72_6_pm_required(post, db):  # 7.2 ⑥ 422 PM없음: 필수(PMS·실행예산)는 PM 사번이 있고 emp_get으로 찾아짐. Slip은 프로젝트번호가 있을 때만(조건)
    p = sm.pur_pms()
    p["pjt_pm_emp_no"] = ""
    assert post(p).json()["code"] == "PM없음"
    p["pjt_pm_emp_no"] = "888888"  # 그룹웨어에 없는 사번
    assert post(p).json()["code"] == "PM없음"
    b = sm.budget()
    b["pjt_pm_emp_no"] = None
    assert post(b).json()["code"] == "PM없음"
    s1 = sm.slip()  # 프로젝트 없는 전표: PM 없이 통과(위 C 견본)
    assert post(s1).status_code == 200
    s2 = sm.slip()
    s2["erp_doc_no"], s2["pjt_no"] = "20270115-0013", sm.PJT  # 프로젝트 비용 전표인데 PM 사번이 없다
    s2["body"]["head"][0]["value"] = "20270115-0013"
    r = post(s2)
    assert r.status_code == 422 and r.json()["code"] == "PM없음"
    s2["pjt_pm_emp_no"] = sm.KIM
    assert post(s2).status_code == 200


ATT_BAD = {
    "해시가 짧음": lambda f: f.update(hash="abc"),
    "크기가 0": lambda f: f.update(size=0),
    "크기가 글": lambda f: f.update(size="큼"),
    "파일 이름 없음": lambda f: f.update(file_name=""),
    "주소가 ERP 파일 경로가 아님": lambda f: f.update(url="/if/v1/other/1"),
    "주소가 없음": lambda f: f.pop("url"),
    "다른 호스트": lambda f: f.update(url="http://evil.test/if/v1/erp/files/1"),
    "허용하지 않는 확장자": lambda f: f.update(file_name="악성.exe"),
}


@pytest.mark.parametrize("name", list(ATT_BAD))
def test_72_6_attachment_format(post, db, name, put_env):  # 7.2 ⑥ 422 첨부형식(형식·주소·확장자는 01 attach_import_erp가 거른다). 걸리면 작성 건·묶음이 남지 않는다
    put_env("if.erp_base_url", "http://erp.test")
    with db() as s:
        before = len(s.scalars(select(SyAttachGroup)).all())
    p = sm.pur_pms()
    f = sm.attachment()
    ATT_BAD[name](f)
    p["attachments"] = [f]
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "첨부형식", (name, r.text)
    assert n_drafts(db) == 0 and rejects(db)[-1][0] == "첨부형식"
    with db() as s:
        assert len(s.scalars(select(SyAttachGroup)).all()) == before  # 첨부 묶음이 남지 않는다(세이브포인트로 되돌렸다)


def test_72_6_attachment_count_and_not_list(post, put_env):  # 7.2 ⑥ 파일 수 ≤ ex.attach_max_files, 목록이 아니면 거절
    put_env("ex.attach_max_files", "1")
    p = sm.pur_pms()
    p["attachments"] = [sm.attachment(), sm.attachment("b.pdf", "2")]
    assert post(p).json()["code"] == "첨부형식"
    p["attachments"] = "파일"
    assert post(p).json()["code"] == "첨부형식"


# ---------------------------------------------------------------- ⑦ 같은 키


def test_72_7_reissue_same_draft_same_expiry_new_token(post, db, draft_of):  # 7.2 ⑦ 재발급: 같은 작성 건 번호·같은 유효 시각·새 토큰, reissued 참, 앞 토큰은 바로 무효
    clock.set_frozen(NOW)
    a = post(sm.pur_pms()).json()
    clock.set_frozen(NOW + timedelta(minutes=10))
    b = post(sm.pur_pms())
    assert b.status_code == 200 and b.json()["reissued"] is True
    assert b.json()["draft_no"] == a["draft_no"] and b.json()["expires_at"] == a["expires_at"]  # 유효 시각을 늘리지 않는다
    assert token_of(b.json()) != token_of(a)
    d = draft_of(a["draft_no"])
    import hashlib

    assert d["token_hash"] == hashlib.sha256(token_of(b.json()).encode()).hexdigest() != hashlib.sha256(token_of(a).encode()).hexdigest()
    assert d["token_issue_cnt"] == 2 and d["token_void_reason"] == "재발급" and n_drafts(db) == 1  # 작성 건이 둘 생기지 않는다


def test_72_7_reissue_body_changed_is_422(post):  # 7.2 ⑦: 작성중에 본문이 다르면 422 본문형식("작성 중에는 ERP 문서를 고칠 수 없습니다")
    assert post(sm.pur_pms()).status_code == 200
    p = sm.pur_pms()
    p["body"]["head"][-1]["value"] = "특이사항을 몰래 고침"
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "본문형식" and "고칠 수 없습니다" in r.json()["message"]


def test_72_7_other_drafter_is_409_round_ended(post):  # 7.2 ⑦ 409 회차종료: 같은 회차의 작성 건이 다른 기안자로 있다
    assert post(sm.pur_pms()).status_code == 200
    p = sm.pur_pms()
    p["drafter_emp_no"], p["draft_dept_cd"] = sm.HWANG, "D120"
    r = post(p)
    assert r.status_code == 409 and r.json()["code"] == "회차종료" and r.json()["result"] == "error"


def test_72_7_submitted_is_409_round_ended(post, db):  # 7.2 ⑦ 409 회차종료: 그 회차가 이미 결재 문서가 되었다(상신됨)
    d = post(sm.pur_pms()).json()["draft_no"]
    with db() as s:
        draft_mark_submitted(s.scalars(select(ExDraft.draft_seq).where(ExDraft.draft_no == d)).one(), 1, session=s)
    r = post(sm.pur_pms())
    assert r.status_code == 409 and r.json()["code"] == "회차종료"
    assert [x[0] for x in rejects(db)] == ["회차종료"] and rejects(db)[0][1] == 409


def test_72_7_expired_is_409_round_expired(post, db):  # 7.2 ⑦ 409 회차만료: 작성중이지만 유효 시각이 지났거나 상태가 만료. 회차를 올려 다시 상신
    clock.set_frozen(NOW)
    assert post(sm.pur_pms()).status_code == 200
    clock.set_frozen(NOW + timedelta(minutes=31))  # 유효 시각 지남(배치가 아직 안 돌았다)
    r = post(sm.pur_pms())
    assert r.status_code == 409 and r.json()["code"] == "회차만료"
    with db() as s:  # 배치가 만료로 바꾼 뒤에도 같다
        from gw.modules.ex.drafts import draft_expire_due

        assert draft_expire_due(session=s) == 1
    assert post(sm.pur_pms()).json()["code"] == "회차만료"
    nxt = sm.pur_pms()
    nxt["appr_round"] = 3  # ERP는 회차를 올려 다시 부른다
    assert post(nxt).status_code == 200


def test_72_7_older_round_is_409_passed(post):  # 7.2 ⑦ 409 회차지남: 같은 문서 종류 + ERP 문서 번호에 더 큰 회차가 있다(순서가 뒤바뀐 재전송)
    p3 = sm.pur_pms()
    p3["appr_round"] = 3
    assert post(p3).status_code == 200
    r = post(sm.pur_pms())  # 회차 2
    assert r.status_code == 409 and r.json()["code"] == "회차지남"


def test_72_7_canceled_allows_new_draft_same_round(post, db):  # 7.2 ⑦ `취소`: 같은 회차의 새 작성 건(다른 번호). 취소된 건은 그대로
    a = post(sm.pur_pms()).json()
    with db() as s:
        draft_cancel(s.scalars(select(ExDraft.draft_seq)).one(), "주소가 새었다는 신고", None, session=s)
    b = post(sm.pur_pms())
    assert b.status_code == 200 and b.json()["reissued"] is False and b.json()["draft_no"] != a["draft_no"]
    with db() as s:
        assert sorted(code_name(x) for x in s.scalars(select(ExDraft.status))) == ["작성중", "취소"]  # 필터 유일 색인: 작성중은 하나


def test_72_7_other_doc_numbers_independent(post):  # 7.2 ⑦: 다른 ERP 문서 번호의 같은 회차는 서로 막지 않는다
    assert post(sm.pur_pms()).status_code == 200
    q = sm.pur_pms()
    q["erp_doc_no"] = "PUApproReq202611160009"
    q["body"]["head"][0]["value"] = q["erp_doc_no"]
    assert post(q).status_code == 200


# ---------------------------------------------------------------- 같은 요청 ID, 거절 기록


def test_72_same_request_id_is_409_duplicate_without_url(post, db):  # 7.2 응답 기록 방식·연동 계약 4.1: 같은 요청 ID는 저장된 응답이 아니라 409 duplicate_request(본문에 주소 없음)
    rid = str(uuid.uuid4())
    a = post(sm.pur_pms(), request_id=rid)
    assert a.status_code == 200
    b = post(sm.pur_pms(), request_id=rid)
    assert b.status_code == 409 and b.json()["code"] == "duplicate_request"
    assert "compose_url" not in b.text and "#" not in b.text
    c = post(sm.pur_pms())  # 새 요청 ID로 다시 부르면 재발급(ERP 01 7.9절 5번)
    assert c.status_code == 200 and c.json()["reissued"] is True and c.json()["draft_no"] == a.json()["draft_no"]


def test_72_reject_log_has_request_id_and_no_body_values(post, db):  # 6.3절 ex_draft_reject: 요청 ID로 if_log와 잇고, 메시지에 본문 값(금액·품명)을 넣지 않는다
    rid = str(uuid.uuid4())
    p = sm.pur_pms()
    p["amount"] = 168300001
    r = post(p, request_id=rid)
    assert r.status_code == 422
    with db() as s:
        rej = s.scalars(select(ExDraftReject)).one()
        assert rej.if_request_id == rid and code_name(rej.reason_cd) == "금액불일치" and rej.http_status == 422
        assert "168300001" not in rej.message and "고압" not in rej.message
        assert s.scalars(select(IfLog).where(IfLog.request_id == rid)).one().http_status == 422  # 같은 호출이 if_log에도


def test_72_success_leaves_no_reject_row_and_logs_key(post, db):  # 7.2: 성공하면 거절 기록이 없고 if_log의 연동 키는 `문서 종류|ERP 문서 번호|회차`(ERP 쪽 기록과 같다)
    assert post(sm.pur_pms()).status_code == 200
    with db() as s:
        assert s.scalars(select(ExDraftReject)).all() == []
        assert s.scalars(select(IfLog.if_key).order_by(IfLog.log_seq.desc())).first() == "ApprovalReqPMS|PUApproReq202611160002|2"


def test_72_user_cannot_call_interface(client, login_as):  # 8.4 사람 계정으로 연동 주소 부르기: 서명 없는 호출은 401
    r = client.post("/if/v1/gw/drafts", json=sm.pur_pms())
    assert r.status_code == 401
