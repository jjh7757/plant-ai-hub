"""전표입력 (ERP 05 5.15절, 7.1·7.3·7.5절, 5.20절 ④⑤)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services
from erp.modules.ac.models import AcClose, AcSlip, AcSlipRow
from erp.modules.da.models import DaSlipUnit

from .slipfix import acc_unit, acct, cust, item, project, other_cc, req, slip_type
from .slipkit import system_ctx

P = "/api/v1/ac/FrmWACSlip"


@pytest.fixture()
def base(db):
    """회계단위·전표관리단위·유형·계정 seq와 프로젝트 하나."""
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == unit)).one().slip_unit_seq
        p, (u1, _), cc = project(s, "HRS-S001")
        out = {"unit": unit, "su": su, "gen": slip_type(s, "일반전표").slip_type_seq, "open": slip_type(s, "기초잔액").slip_type_seq,
               "tax": slip_type(s, "세금계산서매출").slip_type_seq, "pjt": p.pjt_seq, "unit1": u1.unit_seq, "cc": cc.cc_seq,
               "gen_cc": other_cc(s).cc_seq, "c3": cust(s, "C00003").cust_seq}
        for cd in ("52500", "13500", "25300", "10100", "10300", "59100", "51100"):
            out[cd] = acct(s, cd).acct_seq
    return out


def _head(b, t="gen", d="2026-12-10", **kw):
    return {"_state": "A", "acc_unit_seq": b["unit"], "slip_unit_seq": b["su"], "slip_type_seq": b[t], "acct_date": d,
            "remark": "시험", **kw}


def _row(serl, acct_seq, dr=0, cr=0, summary="비파괴검사 용역", **kw):
    return {"_state": "A", "serl": serl, "acct_seq": acct_seq, "dr_amt": dr, "cr_amt": cr, "summary": summary, **kw}


def _sample_rows(b, cc=None):  # 7.2 #1 일반전표 예: (제)지급수수료 50,000,000·부가세대급금 5,000,000 / 미지급금 55,000,000
    return [_row(1, b["52500"], dr=50_000_000, cc_seq=cc or b["gen_cc"], cost_item_kind=code("3004", "프로젝트"), cost_item_seq=b["pjt"]),
            _row(2, b["13500"], dr=5_000_000),
            _row(3, b["25300"], cr=55_000_000, cust_seq=b["c3"])]


def _save(c, head, rows, **sheets):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"rows": rows, **sheets}})


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "전표입력" and d["kind"] == "입력"
    assert [a["id"] for a in d["actions"]] == ["copy_save", "approve", "cancel_approve", "to_origin"]
    assert d["change_log"]["tables"] == ["ac_slip", "ac_slip_row"] and d["appr"] == {"doc_kind_cd": "Slip", "key": "slip_seq"}
    assert [t["label"] for t in d["tabs"]] == ["전표", "추가정보", "관리항목정보", "원천정보"]
    head = {f["name"]: f for f in d["head"]["fields"]}
    assert head["slip_no"]["readonly"] and head["acct_date"]["required"] and head["appr_disp"]["label"] == "전자결재진행상태"
    cols = {f["name"]: f for f in d["sheets"][0]["columns"]}
    assert cols["pjt_seq"]["readonly"] and cols["unit_seq"]["readonly"] and cols["summary"]["required"]


def test_save_query_7_2_no1_and_7_3(acc, base):  # 7.2 #1 일반전표: CC = 프로젝트 활동센터, 원가항목 = 프로젝트(7.3절)
    r = _save(acc, _head(base), _sample_rows(base))
    assert r.status_code == 200, r.text
    assert "활동센터" in r.json()["message"]  # 일반센터를 넣었으나 활동센터로 바꾸고 알린다(7.3절)
    q = acc.post(f"{P}/query", json={"cond": {}, "key": r.json()["key"]}).json()
    h = q["head"]
    assert len(h["slip_no"]) == 13 and h["slip_no"].startswith("20261210-") and h["acct_slip_no"] is None
    assert h["appr_disp"] == "전자결재진행전" and h["is_approved"] is False and h["slip_type_nm"] == "일반전표"
    rows = q["sheets"]["rows"]["rows"]
    assert rows[0]["cc_seq"] == base["cc"] and rows[0]["pjt_seq"] == base["pjt"] and rows[0]["unit_seq"] is None
    assert rows[0]["acct_cd"] == "52500" and rows[0]["cost_type_nm"] == "제조" and rows[0]["cost_item_cd"] == "HRS-S001"
    assert rows[2]["cust_cd"] == "C00003"
    tot = q["sheets"]["rows"]["total"]
    assert (tot["summary"], tot["dr_amt"], tot["cr_amt"]) == ("차대 0", 55_000_000, 55_000_000)
    # 관리항목정보: 미지급금의 관리항목1 거래처
    mg = q["sheets"]["mgmt"]["rows"]
    assert {(m["serl"], m["mgmt_name"]) for m in mg} >= {(3, "거래처")}
    # 행 수정: 호기를 원가항목으로 → 프로젝트·호기 열(7.3절)
    row0 = {**rows[0], "_state": "U", "cost_item_kind": code("3004", "호기"), "cost_item_seq": base["unit1"]}
    r2 = _save(acc, {**h, "_state": "U"}, [row0])
    assert r2.status_code == 200, r2.text
    rows = acc.post(f"{P}/query", json={"cond": {}, "key": r.json()["key"]}).json()["sheets"]["rows"]["rows"]
    assert rows[0]["unit_seq"] == base["unit1"] and rows[0]["pjt_seq"] == base["pjt"] and rows[0]["unit_nm"] == "HRS-S001 1호기"


def test_7_1_save_checks(acc, base):  # 7.1: 차대 불일치, 행에 차변·대변 하나만, 적요, 거래처필수, 코스트센터필수, 기표가능
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10), _row(2, base["25300"], cr=9, cust_seq=base["c3"])])
    assert r.status_code == 422 and any("같지 않습니다" in e["message"] for e in r.json()["errors"])
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10, cr=10), _row(2, base["10300"], cr=0)])
    assert r.status_code == 422 and {e["row"] for e in r.json()["errors"] if e["field"] == "dr_amt"} >= {0, 1}
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10, summary=""), _row(2, base["25300"], cr=10, cust_seq=base["c3"])])
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "rows", "row": 0, "field": "summary",
                                                              "message": "적요은(는) 필수 항목입니다."}
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10), _row(2, base["25300"], cr=10)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cust_seq" and r.json()["errors"][0]["row"] == 1
    r = _save(acc, _head(base), [_row(1, base["51100"], dr=10), _row(2, base["10100"], cr=10)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cc_seq"
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10), _row(2, base["59100"], cr=10, cc_seq=base["gen_cc"])])
    assert r.status_code == 422 and "기표할 수 없습니다" in r.json()["message"]
    r = _save(acc, _head(base), [_row(1, base["10100"], dr=10), _row(1, base["10300"], cr=10)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "serl"


def test_auto_type_not_created_here_4_4(acc, base):  # 자동전표 유형은 원천 화면 [전표처리]로만 만든다
    r = _save(acc, _head(base, "tax"), [_row(1, base["10100"], dr=10), _row(2, base["10300"], cr=10)])
    assert r.status_code == 409 and "전표처리" in r.json()["message"]


def test_approve_cancel_and_lock_4_3(acc, base):  # 4.3: 결재연동 유형은 승인처리 불가, 결재연동 아닌 유형은 승인·승인취소, 승인 뒤 잠금
    gen = _save(acc, _head(base), _sample_rows(base)).json()["key"]
    r = acc.post(f"{P}/actions/approve", json={"key": gen})
    assert r.status_code == 409 and "결재" in r.json()["message"]
    key = _save(acc, _head(base, "open"), [_row(1, base["10300"], dr=100), _row(2, base["25300"], cr=100, cust_seq=base["c3"])]).json()["key"]
    r = acc.post(f"{P}/actions/approve", json={"key": key})
    assert r.status_code == 200, r.text
    h = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert h["is_approved"] and h["acct_slip_no"].startswith("20261210-") and h["approved_by_nm"] == "acc1님" and h["appr_disp"] is None
    r = _save(acc, {**h, "_state": "U", "remark": "고침"}, [])
    assert r.status_code == 409 and "승인취소" in r.json()["message"]
    assert acc.post(f"{P}/delete", json={"key": key}).status_code == 409
    assert acc.post(f"{P}/actions/cancel_approve", json={"key": key}).status_code == 200
    h = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert not h["is_approved"] and h["acct_slip_no"] is None
    assert _save(acc, {**h, "_state": "U", "remark": "고침"}, []).status_code == 200


def test_mgmt_only_edit_after_close_5_20_5(acc, base, db):  # 5.20 ⑤ 관리항목만 고치는 수정은 승인·전표입력 월마감 뒤에도 된다
    key = _save(acc, _head(base, "open"), [_row(1, base["10300"], dr=100), _row(2, base["25300"], cr=100, cust_seq=base["c3"])]).json()["key"]
    acc.post(f"{P}/actions/approve", json={"key": key})
    with system_ctx(), db() as s:
        s.add(AcClose(acc_unit_seq=base["unit"], yyyymm="202612", input_closed=True))
    h = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    r = _save(acc, {**h}, [], mgmt=[{"_state": "U", "serl": 1, "mgmt_no": 2, "mgmt_value": "123-456"}])
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(AcSlipRow, (key["slip_seq"], 1)).mgmt2_value == "123-456"  # 보통예금의 관리항목2 계좌번호
    r = _save(acc, {**h}, [], mgmt=[{"_state": "U", "serl": 1, "mgmt_no": 4, "mgmt_value": "x"}])
    assert r.status_code == 422  # 그 계정에 없는 관리항목


def test_7_5_input_close_and_super_user_5_20_4(acc, admin, base, db):  # 전표입력 월마감 뒤 신규 막음, 회계SuperUser는 된다(5.20 ④)
    with system_ctx(), db() as s:
        s.add(AcClose(acc_unit_seq=base["unit"], yyyymm="202612", input_closed=True))
    rows = [_row(1, base["10300"], dr=100), _row(2, base["25300"], cr=100, cust_seq=base["c3"])]
    r = _save(acc, _head(base, "open"), rows)
    assert r.status_code == 409 and "전표입력 월마감" in r.json()["message"]
    assert _save(admin, _head(base, "open"), rows).status_code == 200  # admin은 Action권한이 모두 있다 → 회계SuperUser
    from erp.modules.sy.models import SyEnv

    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "AC_SUPER_EDIT")).one().env_value = "0"
    assert _save(admin, _head(base, "open"), rows).status_code == 409  # 환경설정을 끄면 SuperUser 예외 없음
    assert _save(acc, _head(base, "open", d="2027-01-04"), rows).status_code == 200  # 다른 달


def test_delete_rules_4_4(acc, base, db):  # 전표에서 삭제불가 유형은 409, 삭제 가능 유형은 원천에 통지
    with system_ctx(), db() as s:
        r = services.create_auto_slip(s, req(s, "세금계산서매출", [services.AutoSlipLine(
            {"SUPPLY": 100, "VAT": 10}, cust_seq=cust(s).cust_seq, pjt_seq=base["pjt"], unit_seq=base["unit1"],
            item_seq=item(s, "PL-SA516G70-25").item_seq)], origin=("SLTAXBILL", 1)))
        services.cancel_slip_approval(s, r.slip_seq, user_seq=None)
        tax_seq = r.slip_seq
    res = acc.post(f"{P}/delete", json={"key": {"slip_seq": tax_seq}})
    assert res.status_code == 409 and "전표취소" in res.json()["message"]
    seen = []
    services.register_slip_origin("TSTORG", on_deleted=lambda s, o, sl: seen.append((o, sl)) or True)
    try:
        with system_ctx(), db() as s:
            r = services.create_auto_slip(s, req(s, "구매매입정산처리", [services.AutoSlipLine(
                {"SUPPLY": 100, "VAT": 10}, cust_seq=cust(s, "C00002").cust_seq, item_seq=item(s, "TB-SA210A1-508").item_seq)],
                origin=("TSTORG", 55)))
            pur = r.slip_seq
        assert acc.post(f"{P}/delete", json={"key": {"slip_seq": pur}}).status_code == 409  # 자동승인 → 먼저 승인취소
        assert acc.post(f"{P}/actions/cancel_approve", json={"key": {"slip_seq": pur}}).status_code == 200
        res = acc.post(f"{P}/delete", json={"key": {"slip_seq": pur}})
        assert res.status_code == 200, res.text
        assert seen == [(55, pur)]
        with db() as s:
            assert s.get(AcSlip, pur) is None
    finally:
        services.SLIP_ORIGINS.pop("TSTORG", None)


def test_extra_sheet_and_copy_save(acc, base):  # 추가정보 탭, 복사하여저장
    key = _save(acc, _head(base, "open"), [_row(1, base["10300"], dr=100), _row(2, base["25300"], cr=100, cust_seq=base["c3"])],
                extra=[{"_state": "A", "serl": 1, "currency": "USD", "exch_rate": "1450.5", "fc_amt": "0.0689", "due_date": "2026-12-31"}]
                ).json()["key"]
    q = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    ex = q["sheets"]["extra"]["rows"][0]
    assert ex["currency"] == "USD" and ex["exch_rate"] == "1450.5" and ex["due_date"] == "2026-12-31"
    r = acc.post(f"{P}/actions/copy_save", json={"key": key})
    assert r.status_code == 200, r.text
    new = r.json()["open"]["key"]
    assert new["slip_seq"] != key["slip_seq"] and r.json()["open"]["program_id"] == "FrmWACSlip"
    q2 = acc.post(f"{P}/query", json={"cond": {}, "key": new}).json()
    assert q2["head"]["slip_no"] != q["head"]["slip_no"] and len(q2["sheets"]["rows"]["rows"]) == 2
    assert q2["sheets"]["extra"]["rows"][0]["currency"] == "USD"


def test_query_without_key_and_permissions(make_user, login_as, acc, base):  # 8절: 구매는 읽기만
    _save(acc, _head(base, "open"), [_row(1, base["10300"], dr=100), _row(2, base["25300"], cr=100, cust_seq=base["c3"])])
    make_user("pur1", ["구매/수입"])
    c = login_as("pur1")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"] and d["def"]["actions"] == [{"id": "to_origin", "label": "원천문서",
                                                                                          "need": "read", "scope": "doc"}]
    q = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": base["unit"]}}).json()
    assert q["head"]["slip_no"]
    assert _save(c, _head(base, "open"), []).status_code == 403
    assert c.post(f"{P}/actions/approve", json={"key": {"slip_seq": q["head"]["slip_seq"]}}).status_code == 403



def test_menu_implemented(admin):  # 맡은 네 화면은 메뉴에서 "준비 중"이 아니다(팝업은 메뉴에 보이지 않아도 화면이 있다)
    def walk(nodes):
        for n in nodes:
            yield n
            yield from walk(n.get("children") or [])

    nodes = {n.get("program_id"): n for n in walk(admin.get("/api/v1/sy/menu").json()["menu"]) if n.get("program_id")}
    for pid in ("FrmWACSlip", "FrmWACSlipList", "FrmWACSlipApprove"):
        assert nodes[pid].get("implemented", True) is True, pid
    assert admin.get("/api/v1/ac/FrmWACSlipAuto/def").status_code == 200


def test_slip_no_follows_changed_acct_date(acc, base):  # 4.6 전표번호는 회계일 기준: 승인 전 전표의 회계일을 바꾸면 새 회계일로 다시 채번한다
    key = _save(acc, _head(base), _sample_rows(base)).json()["key"]
    h = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert h["slip_no"].startswith("20261210-")
    same = _save(acc, {**h, "_state": "U", "remark": "메모만 바꿈"}, [])
    assert same.status_code == 200, same.text
    h2 = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert h2["slip_no"] == h["slip_no"]  # 회계일이 그대로면 번호도 그대로
    moved = _save(acc, {**h2, "_state": "U", "acct_date": "2026-12-11"}, [])
    assert moved.status_code == 200, moved.text
    h3 = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert h3["acct_date"] == "2026-12-11" and h3["slip_no"].startswith("20261211-") and len(h3["slip_no"]) == 13
