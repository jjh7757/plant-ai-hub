"""창고 코드도움 `wh` (ERP 01 5.0절, 창고는 5.55절)."""

import json

from sqlalchemy import select

from plant_common.codes import code

from erp.lookups import fill_help
from erp.modules.da.models import DaBizUnit, DaCust, DaWh

H = "/api/v1/sy/codehelp/wh"


def _setup(db):
    with db() as s:
        p1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().biz_unit_seq
        s1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "S1")).one().biz_unit_seq
        cust = DaCust(cust_cd="T91001", cust_name="시험 외주", trade_status=code("1104", "거래중"))
        s.add(cust)
        s.flush()
        kind = code("1110", "관리창고")

        def wh(cd, bu, t, **kw):
            return DaWh(wh_cd=cd, wh_name=f"시험{cd}", biz_unit_seq=bu, wh_kind=kind, wh_type=code("1111", t), **kw)

        s.add_all([wh("TX1", p1, "자재창고"), wh("TX2", p1, "현장창고"), wh("TX3", s1, "자재창고"),
                   wh("TX4", p1, "자재창고", use_yn=False), wh("TX5", p1, "외주처창고", cust_seq=cust.cust_seq),
                   wh("TX6", p1, "자재창고", is_avail=False)])
        return {"p1": p1, "s1": s1, "cust": cust.cust_seq}


def _cds(admin, **ctx):
    r = admin.get(H, params={"q": "TX", "ctx": json.dumps(ctx)})
    assert r.status_code == 200, r.text
    return [x["wh_cd"] for x in r.json()["rows"]]


def test_wh_help_rows_and_filters(admin, db):
    k = _setup(db)
    r = admin.get(H, params={"q": "TX1"}).json()
    assert r["value"] == "wh_seq" and [c["name"] for c in r["columns"]] == ["wh_cd", "wh_nm", "biz_unit_nm", "wh_type_nm"]
    row = r["rows"][0]
    assert set(row) >= {"wh_seq", "wh_cd", "wh_nm"} and row["biz_unit_nm"] and row["wh_type_nm"] == "자재창고"
    # 사용 중지 창고는 새 입력에 내지 않는다 (01 5.0절)
    assert _cds(admin) == ["TX1", "TX2", "TX3", "TX5", "TX6"]
    assert "TX4" in _cds(admin, include_unused=True)
    # 사업단위·창고종류(이름·코드·여럿)·거래처·가용
    assert _cds(admin, biz_unit_seq=k["s1"]) == ["TX3"]
    assert _cds(admin, biz_unit_seq=k["p1"], wh_type="현장창고") == ["TX2"]
    assert _cds(admin, wh_type=code("1111", "현장창고")) == ["TX2"]
    assert _cds(admin, wh_type="현장창고,외주처창고") == ["TX2", "TX5"]
    assert _cds(admin, cust_seq=k["cust"]) == ["TX5"]
    assert "TX6" not in _cds(admin, avail_only=True)


def test_wh_lookup_fills_code_and_name(db):
    _setup(db)
    with db() as s:
        w = s.scalars(select(DaWh).where(DaWh.wh_cd == "TX1")).one()
        rows = fill_help(s, [{"in_wh_seq": w.wh_seq}, {"in_wh_seq": None}], "in_wh_seq", "wh")
    assert rows[0]["in_wh_cd"] == "TX1" and rows[0]["in_wh_nm"] == "시험TX1" and rows[1]["in_wh_cd"] is None
