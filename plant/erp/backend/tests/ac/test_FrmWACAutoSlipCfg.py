"""자동전표환경설정 (ERP 05 5.14절)."""

import json

from sqlalchemy import func, select

from erp.modules.ac import services
from erp.modules.ac.models import AcAutoSlipCfg, AcSlipType
from erp.modules.da.models import DaAccUnit

from .slipfix import cust, journal, project, req
from .slipkit import system_ctx

P = "/api/v1/ac/FrmWACAutoSlipCfg"
L = services.AutoSlipLine


def _unit(db):
    with db() as s:
        return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq


def _type_seq(db, name):
    with db() as s:
        return s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == name)).one().slip_type_seq


def _acct(db, cd):
    with db() as s:
        return services.find_account(s, cd).acct_seq


def _rows(c, unit, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _of(rows, kind):
    return [r for r in rows if r["cfg_kind"] == kind]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _new(unit, kind, stype=None, **kw):
    return {"_state": "A", "acc_unit_seq": unit, "slip_type_seq": stype, "cfg_kind": kind, **kw}


def test_definition_and_query(acc, db):  # 5.14 조회조건(회계단위 필수, 전표유형 빈칸 = 공통)·시트 열
    unit = _unit(db)
    d = acc.get(f"{P}/def").json()["def"]
    assert [(f["name"], f.get("required", False)) for f in d["cond"]] == [("acc_unit_seq", True), ("slip_type_seq", False)]
    assert [c["name"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == ["cfg_kind", "acct_seq", "cfg_value", "remark"]
    r = acc.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acc_unit_seq"
    rows = _rows(acc, unit)
    assert len(rows) == 29  # 공통 29행(비용계정 범위 여러 행 포함)
    assert _of(rows, "VAT_RATE")[0]["cfg_value"] == "10" and _of(rows, "SLIP_NO_GEN")[0]["cfg_value"] == "예"
    assert _of(rows, "RECV_ACCT")[0]["acct_cd"] == "10800" and _of(rows, "RECV_ACCT")[0]["acct_nm"] == "외상매출금"
    assert [r["acct_cd"] for r in _of(rows, "DEFAULT_COUNTER")] == ["10100", "25300"]
    assert [r["acct_cd"] for r in _of(rows, "VAT_ACCT_RANGE")] == ["13500", "25500"]
    assert _rows(acc, unit, slip_type_seq=_type_seq(db, "세금계산서매출")) == []  # 전표유형별 행은 아직 없다


def test_seed_resave_is_unchanged(acc, db):  # 환경설정 29행(회계단위마다)을 화면으로 다시 저장해도 같은 값
    def snap():
        with db() as s:
            return [tuple(getattr(c, k.key) for k in AcAutoSlipCfg.__table__.columns if k.key not in ("updated_at", "updated_by"))
                    for c in s.scalars(select(AcAutoSlipCfg).order_by(AcAutoSlipCfg.cfg_seq))]

    before = snap()
    with db() as s:
        units = [u.acc_unit_seq for u in s.scalars(select(DaAccUnit))]
        assert s.scalar(select(func.count()).select_from(AcAutoSlipCfg)) == 29 * len(units)
    for unit in units:
        rows = _rows(acc, unit)
        assert len(rows) == 29
        r = _save(acc, [{**x, "_state": "U"} for x in rows])
        assert r.status_code == 200, r.text
    assert snap() == before


def test_add_update_delete(acc, db):
    unit = _unit(db)
    r = _save(acc, [_new(unit, "EXP_ACCT_RANGE", acct_seq=_acct(db, "45500"), remark="시험")])
    assert r.status_code == 200, r.text
    row = next(x for x in _of(_rows(acc, unit), "EXP_ACCT_RANGE") if x["acct_cd"] == "45500")
    assert row["remark"] == "시험" and row["slip_type_seq"] is None and row["acc_unit_seq"] == unit
    # 비용계정 코드도움이 이 범위를 읽는다(5.14)
    h = acc.get("/api/v1/sy/codehelp/account", params={"ctx": json.dumps({"cfg_range": "EXP_ACCT_RANGE", "acc_unit_seq": unit})})
    assert "45500" in [x["account_cd"] for x in h.json()["rows"]]
    assert _save(acc, [{**row, "_state": "U", "remark": "시험2"}]).status_code == 200
    assert next(x for x in _of(_rows(acc, unit), "EXP_ACCT_RANGE") if x["acct_cd"] == "45500")["remark"] == "시험2"
    assert _save(acc, [{**row, "_state": "D"}]).status_code == 200
    assert all(x["acct_cd"] != "45500" for x in _of(_rows(acc, unit), "EXP_ACCT_RANGE"))


def test_rules_by_kind(acc, db):  # 설정구분별 값 검사와 한 행 규칙
    unit = _unit(db)
    bad = lambda rows: (lambda r: (r.status_code, r.json()["errors"][0]["field"]))(_save(acc, rows))  # noqa: E731
    assert bad([_new(unit, "RECV_ACCT")]) == (422, "acct_seq")  # 계정이 필수
    assert bad([_new(unit, "RECV_ACCT", acct_seq=_acct(db, "10800"), cfg_value="x")]) == (422, "cfg_value")
    assert bad([_new(unit, "VAT_RATE", cfg_value="abc")]) == (422, "cfg_value")
    assert bad([_new(unit, "VAT_RATE", cfg_value="150")]) == (422, "cfg_value")
    assert bad([_new(unit, "VAT_RATE", cfg_value="10", acct_seq=_acct(db, "10800"))]) == (422, "acct_seq")
    assert bad([_new(unit, "SLIP_NO_GEN", cfg_value="네")]) == (422, "cfg_value")
    assert bad([_new(unit, "NOPE")]) == (422, "cfg_kind")
    assert bad([_new(unit, None)]) == (422, "cfg_kind")  # 설정구분 필수
    assert bad([_new(unit, "RECV_ACCT", acct_seq=999999)]) == (422, "acct_seq")
    assert bad([{"_state": "A", "acc_unit_seq": 99999, "cfg_kind": "VAT_RATE", "cfg_value": "10"}]) == (422, "acc_unit_seq")
    assert bad([_new(unit, "VAT_RATE", stype=99999, cfg_value="10")]) == (422, "slip_type_seq")
    # 한 행뿐인 구분을 또 넣으면 안 된다(같은 범위), 다른 범위(전표유형별)는 된다
    assert bad([_new(unit, "RECV_ACCT", acct_seq=_acct(db, "12000"))]) == (422, "cfg_kind")
    assert bad([_new(unit, "VAT_RATE", cfg_value="8"), _new(unit, "VAT_RATE", cfg_value="9", stype=_type_seq(db, "입금"))]) == (422, "cfg_kind")
    # 여러 행 구분은 같은 계정을 두 번 넣을 수 없다
    assert bad([_new(unit, "DEFAULT_COUNTER", acct_seq=_acct(db, "10100"))]) == (422, "acct_seq")
    assert _save(acc, [_new(unit, "VAT_RATE", stype=_type_seq(db, "입금"), cfg_value="0")]).status_code == 200
    # 값은 앞뒤 공백을 지워 저장하고, 반올림하지 않는다
    sn = _of(_rows(acc, unit), "SLIP_NO_GEN")[0]
    assert _save(acc, [{**sn, "_state": "U", "cfg_value": " 아니오 "}]).status_code == 200
    assert _of(_rows(acc, unit), "SLIP_NO_GEN")[0]["cfg_value"] == "아니오"


def test_saved_config_drives_auto_slip(acc, db):  # 저장한 설정을 create_auto_slip의 `get_cfg_acct`가 읽는다(공통과 전표유형별)
    unit = _unit(db)
    recv = _of(_rows(acc, unit), "RECV_ACCT")[0]
    r = _save(acc, [{**recv, "_state": "U", "acct_seq": _acct(db, "12000")}])  # 채권계정: 외상매출금 → 미수금
    assert r.status_code == 200, r.text
    with system_ctx(), db() as s:
        p, (u1, _), _ = project(s, "HRS-CFG1")
        lines = [L({"SUPPLY": 1_000, "VAT": 100}, cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=u1.item_seq)]
        res = services.create_auto_slip(s, req(s, "세금계산서매출", lines, origin=("SLTAXBILL", 8801)))
        assert journal(s, res.slip_seq)[0] == ("12000", 1_100, 0, "C00001")
        s.rollback()
    # 전표유형별 행이 공통보다 먼저 쓰인다
    st = _type_seq(db, "세금계산서매출")
    assert _save(acc, [_new(unit, "RECV_ACCT", stype=st, acct_seq=_acct(db, "25900"))]).status_code == 200
    assert [x["acct_cd"] for x in _rows(acc, unit, slip_type_seq=st)] == ["25900"]
    with system_ctx(), db() as s:
        p, (u1, _), _ = project(s, "HRS-CFG2")
        lines = [L({"SUPPLY": 2_000, "VAT": 200}, cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=u1.item_seq)]
        res = services.create_auto_slip(s, req(s, "세금계산서매출", lines, origin=("SLTAXBILL", 8802)))
        assert journal(s, res.slip_seq)[0] == ("25900", 2_200, 0, "C00001")
        s.rollback()
    # 기본 상대계정은 앞 순서(`cfg_seq`)가 기본이다: 현금 행을 지우면 미지급금이 기본이 된다
    with db() as s:
        assert services.get_cfg_acct(s, unit, "DEFAULT_COUNTER") == _acct(db, "10100")
    cash = next(x for x in _of(_rows(acc, unit), "DEFAULT_COUNTER") if x["acct_cd"] == "10100")
    assert _save(acc, [{**cash, "_state": "D"}]).status_code == 200
    with db() as s:
        assert services.get_cfg_acct(s, unit, "DEFAULT_COUNTER") == _acct(db, "25300")


def test_permissions(make_user, login_as, db):
    unit = _unit(db)
    make_user("cost7", ["원가"])
    c = login_as("cost7")
    assert len(_rows(c, unit)) == 29 and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert _save(c, [_new(unit, "VAT_RATE", cfg_value="10")]).status_code == 403
