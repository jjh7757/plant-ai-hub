"""전표승인 (ERP 05 5.18절 규칙 ①②③, 7.5절 전표승인 월마감, 8절 Action권한)."""

from datetime import date

from plant_common.codes import code

from erp.modules.ac.models import AcClose, AcSlip

from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACSlipApprove"


def _data(db):
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        a = make_slip(s, "20261210-9001", date(2026, 12, 10), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)],
                      type_name="기초잔액", approved=False)
        b = make_slip(s, "20261211-9001", date(2026, 12, 11), [("10100", 20, 0, None, None), ("25300", 0, 20, "C00003", None)],
                      type_name="기초잔액", approved=False)
        g = make_slip(s, "20261212-9001", date(2026, 12, 12), [("10100", 30, 0, None, None), ("25300", 0, 30, "C00003", None)],
                      approved=False)  # 일반전표 = 결재연동
        g.appr_status = code("1008", "상신전")
        return {"unit": unit, "a": a.slip_seq, "b": b.slip_seq, "g": g.slip_seq}


def _q(c, unit, **cond):
    return c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "acct_date_from": "2026-12-01", "acct_date_to": "2026-12-31",
                                               **cond}}).json()["sheets"]["sheet1"]["rows"]


def test_def_and_default_unapproved(acc, admin, db):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "처리" and [a["id"] for a in d["actions"]] == ["approve", "cancel"]
    assert d["actions"][0]["params"][0]["name"] == "approve_date"
    assert {c["name"]: c for c in d["cond"]}["approved"]["default"] == "N"
    data = _data(db)
    rows = _q(acc, data["unit"], approved="N")
    assert [r["slip_no"] for r in rows] == ["20261210-9001", "20261211-9001", "20261212-9001"]
    assert [r["need_appr"] for r in rows] == [False, False, True]


def test_approve_by_acct_date_and_cancel_5_18(acc, db):  # ② 회계일로 회계전표번호, ③ 승인취소하면 번호를 비우고 다시 쓰지 않는다
    data = _data(db)
    r = acc.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["a"], "sel": True}, {"slip_seq": data["b"], "sel": False}],
                                               "params": {"approve_date": "2026-12-31"}})
    assert r.status_code == 200, r.text
    with db() as s:
        a, b = s.get(AcSlip, data["a"]), s.get(AcSlip, data["b"])
        assert a.is_approved and a.acct_slip_no.startswith("20261210-") and a.approved_at.date() == date(2026, 12, 31)
        assert not b.is_approved  # 선택하지 않은 행
        first = a.acct_slip_no
    assert acc.post(f"{P}/actions/cancel", json={"rows": [{"slip_seq": data["a"]}]}).status_code == 200
    assert acc.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["a"]}], "params": {}}).status_code == 200
    with db() as s:
        a = s.get(AcSlip, data["a"])
        assert a.acct_slip_no.startswith("20261210-") and a.acct_slip_no != first and a.approved_at.date() != date(2026, 12, 31)


def test_appr_type_rejected_all_or_nothing_5_18_1(acc, db):  # ① 결재연동 유형은 고를 수 없다. 하나라도 실패하면 아무것도 승인하지 않는다
    data = _data(db)
    r = acc.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["a"]}, {"slip_seq": data["g"]}], "params": {}})
    assert r.status_code == 409 and "20261212-9001" in r.json()["message"]
    with db() as s:
        assert not s.get(AcSlip, data["a"]).is_approved


def test_approve_close_7_5(acc, db):  # 전표승인 월마감 뒤 승인·승인취소 막음
    data = _data(db)
    acc.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["a"]}], "params": {}})
    with system_ctx(), db() as s:
        s.add(AcClose(acc_unit_seq=data["unit"], yyyymm="202612", approve_closed=True))
    r = acc.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["b"]}], "params": {}})
    assert r.status_code == 409 and "전표승인 월마감" in r.json()["message"]
    assert acc.post(f"{P}/actions/cancel", json={"rows": [{"slip_seq": data["a"]}]}).status_code == 409


def test_action_auth_8(make_user, login_as, db):  # [승인처리]·[승인취소]는 Action권한 AC.SLIP.APPROVE
    data = _data(db)
    make_user("cost1", ["원가"])  # [회계] 전표 읽기만
    c = login_as("cost1")
    assert c.get(f"{P}/def").json()["def"]["actions"] == []
    assert c.post(f"{P}/actions/approve", json={"rows": [{"slip_seq": data["a"]}], "params": {}}).status_code == 403
