"""워크센터등록 (ERP 04 5.1.5절): 코스트센터 06 처리 호출과 IF-MES-01."""

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoCostCenter
from erp.modules.da.models import DaCust, DaDept, DaWh
from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdItemProcWc, PdWorkcenter, PdWorkorder

P = "/api/v1/pd/FrmWPDWorkcenter"


@pytest.fixture()
def base(db):
    with db() as s:
        dept = s.scalars(select(DaDept).where(DaDept.dept_name == "제관팀")).one()
        dept2 = s.scalars(select(DaDept).where(DaDept.dept_name == "조립팀")).one()
        cust = s.scalars(select(DaCust).where(DaCust.cust_class == code("1102", "검사용역"))).first()
        field = DaWh(wh_cd="TFW01", wh_name="시험 현장창고", biz_unit_seq=dept.biz_unit_seq, wh_kind=code("1110", "관리창고"),
                     wh_type=code("1111", "현장창고"), is_avail=True, use_yn=True)  # 시연 seed에는 현장창고가 없다
        s.add(field)
        s.flush()
        other = s.scalars(select(DaWh).where(DaWh.wh_type == code("1111", "자재창고"))).first()
        return {"dept": dept.dept_seq, "dept2": dept2.dept_seq, "bu": dept.biz_unit_seq, "cust": cust.cust_seq,
                "field": field.wh_seq, "other": other.wh_seq}


def _row(base, cd, name, kind="사내생산", **kw):
    return {"_state": "A", "wc_cd": cd, "wc_name": name, "wc_kind": code("6010", kind), "prod_dept_seq": base["dept"],
            "use_yn": True, **kw}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _list(c, **cond):
    return {r["wc_cd"]: r for r in c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]}


def _cc(db, wc_cd):
    with db() as s:
        wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == wc_cd)).first()
        cc = s.get(CoCostCenter, wc.cc_seq) if wc and wc.cc_seq else None
        return wc, cc


def test_def_and_seed_listing(admin):  # 5.1.5 시트 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "워크센터코드", "워크센터명", "워크센터구분", "생산부서", "외주거래처", "현장창고", "코스트센터", "코스트센터명", "1일 가용시간(분)", "사용여부"]
    assert [c["label"] for c in d["cond"]] == ["사업단위", "생산부서", "워크센터구분", "사용여부"]
    rows = _list(admin)
    assert len([k for k in rows if k.startswith("WC1")]) == 10
    w = rows["WC170"]
    assert w["wc_kind_nm"] == "사내외주" and w["prod_dept_nm"] == "NDE팀" and w["os_cust_nm"] and w["cc_cd"] == "WC170"


def test_first_save_creates_cost_center_via_06(admin, db, base):  # 5.1.5 첫 저장 → 06 생성 처리 → cc_seq
    r = _save(admin, [_row(base, "TWC01", "시험 작업장", day_capa_min=480)])
    assert r.status_code == 200, r.text
    wc, cc = _cc(db, "TWC01")
    assert cc is not None and wc.cc_seq == cc.cc_seq and wc.biz_unit_seq == base["bu"]
    assert cc.src_wc_seq == wc.wc_seq and cc.cc_code == "TWC01" and cc.cc_name == "시험 작업장" and cc.resp_dept_seq == base["dept"]
    with db() as s:
        assert s.get(CoCostCenter, cc.cc_seq).cc_kind == code("8002", "WorkCenter", session=s)
    row = _list(admin)["TWC01"]
    assert row["cc_cd"] == "TWC01" and row["cc_nm"] == "시험 작업장" and row["day_capa_min"] == 480 and row["prod_dept_nm"] == "제관팀"


def test_rename_and_dept_change_calls_update(admin, db, base):  # 5.1.5 이름·생산부서 변경 → 06 변경 처리
    _save(admin, [_row(base, "TWC02", "이름 전")])
    row = _list(admin)["TWC02"]; row["_state"] = "U"; row["wc_name"] = "이름 후"; row["prod_dept_seq"] = base["dept2"]
    assert _save(admin, [row]).status_code == 200
    wc, cc = _cc(db, "TWC02")
    assert cc.cc_name == "이름 후" and cc.resp_dept_seq == base["dept2"] and cc.use_yn is True


def test_use_yn_off_and_on_calls_stop_and_update(admin, db, base):  # 5.1.5 사용여부 끔 → 사용중지, 켬 → 변경(사용 켬)
    _save(admin, [_row(base, "TWC03", "사용 전환")])
    row = _list(admin)["TWC03"]; row["_state"] = "U"; row["use_yn"] = False
    assert _save(admin, [row]).status_code == 200
    assert _cc(db, "TWC03")[1].use_yn is False
    row = _list(admin)["TWC03"]; row["_state"] = "U"; row["use_yn"] = True
    assert _save(admin, [row]).status_code == 200
    assert _cc(db, "TWC03")[1].use_yn is True


def test_calls_06_with_expected_arguments(admin, db, base, monkeypatch):  # 5.1.5 / NEEDS 14~17: 06 처리에 넘기는 인자
    import erp.modules.co.services as co
    calls = []
    for fn in ("create_cost_center", "update_cost_center", "stop_cost_center", "delete_cost_center"):
        real = getattr(co, fn)
        monkeypatch.setattr(co, fn, (lambda real, fn: lambda s, kind, key, **kw: (calls.append((fn, kind, kw)), real(s, kind, key, **kw))[1])(real, fn))
    _save(admin, [_row(base, "TWC04", "호출 시험")])
    row = _list(admin)["TWC04"]
    row.update(_state="U", wc_name="호출 시험2")
    assert _save(admin, [row]).status_code == 200
    row = _list(admin)["TWC04"]  # 앞 저장으로 최종작업일시가 바뀌었을 수 있으니 다시 읽는다(초가 넘어가면 낙관적 잠금에 걸린다)
    row.update(_state="U", use_yn=False)
    assert _save(admin, [row]).status_code == 200
    row = _list(admin)["TWC04"]; row["_state"] = "D"
    assert _save(admin, [row]).status_code == 200
    assert [c[0] for c in calls] == ["create_cost_center", "update_cost_center", "stop_cost_center", "delete_cost_center"]
    assert all(c[1] == "WorkCenter" for c in calls)
    assert calls[0][2] == {"code_value": "TWC04", "name": "호출 시험", "biz_unit_seq": base["bu"], "resp_dept_seq": base["dept"]}
    assert calls[1][2]["name"] == "호출 시험2" and calls[1][2]["resp_dept_seq"] == base["dept"]
    assert _cc(db, "TWC04") == (None, None)


def test_delete_removes_cost_center_and_blocks_when_used(admin, db, base):  # 5.1.5 지우면 06 삭제 처리, 실적이 있으면 거절
    _save(admin, [_row(base, "TWC05", "지울 센터"), _row(base, "TWC06", "쓰는 센터")])
    wc, cc = _cc(db, "TWC05")
    cc_seq = cc.cc_seq
    with db() as s:
        wc6 = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "TWC06")).one()
        s.add(PdWorkorder(wo_no="TWO9001", item_seq=1, wo_qty=1, wc_seq=wc6.wc_seq))
    rows = _list(admin)
    rows["TWC06"]["_state"] = "D"
    r = _save(admin, [rows["TWC06"]])
    assert r.status_code == 409 and "작업지시" in r.json()["message"]
    assert _cc(db, "TWC06")[1] is not None
    rows["TWC05"]["_state"] = "D"
    assert _save(admin, [rows["TWC05"]]).status_code == 200
    with db() as s:
        assert s.get(CoCostCenter, cc_seq) is None
        live = [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key == "workcenters:TWC05" and o.state == code("1010", "대기")]
        assert live and live[0]["deleted"] is True


def test_outsource_requires_customer_and_field_wh_kind(admin, base):  # 5.1.5 외주거래처(사내외주일 때), 현장창고는 창고종류 현장창고
    r = _save(admin, [_row(base, "TWC07", "외주", "사내외주")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "os_cust_seq"
    assert _save(admin, [_row(base, "TWC07", "외주", "사내외주", os_cust_seq=base["cust"])]).status_code == 200
    r = _save(admin, [_row(base, "TWC08", "창고", field_wh_seq=base["other"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "field_wh_seq"
    assert _save(admin, [_row(base, "TWC08", "창고", field_wh_seq=base["field"])]).status_code == 200
    assert _list(admin)["TWC08"]["field_wh_nm"] == "시험 현장창고"
    # 사내생산이면 외주거래처는 비워진다
    assert _save(admin, [_row(base, "TWC09", "사내", os_cust_seq=base["cust"])]).status_code == 200
    assert _list(admin)["TWC09"]["os_cust_seq"] is None
    r = _save(admin, [_row(base, "WC110", "중복")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "wc_cd"


def test_if_mes_01_workcenters_row_has_biz_unit_code(admin, db, base):  # 9.1 워크센터 행에는 사업단위코드를 싣는다
    _save(admin, [_row(base, "TWC10", "송신", "사내외주", os_cust_seq=base["cust"], day_capa_min=300)])
    with db() as s:
        rows = [json.loads(o.payload) for o in s.scalars(select(IfOutbox)) if o.if_key == "workcenters:TWC10"]
        assert len(rows) == 1 and rows[0]["bundle"] == "workcenters"
        b = rows[0]["rows"][0]
        bu = s.scalars(select(DaDept).where(DaDept.dept_seq == base["dept"])).one()
        assert b["wc_cd"] == "TWC10" and b["wc_kind"]["name"] == "사내외주" and b["biz_unit_cd"] == "P1"
        assert b["prod_dept_cd"] == bu.dept_cd and b["os_cust_cd"] and b["day_capa_min"] == 300 and b["use_yn"] is True


def test_help_filters_field_wh(admin, base):  # 5.1.5 현장창고 코드도움
    r = admin.get("/api/v1/sy/codehelp/pd_wh", params={"program_id": "FrmWPDWorkcenter"}).json()
    assert [x["pd_wh_cd"] for x in r["rows"]] == ["TFW01"]


def test_rw_needed(make_user, login_as, base):  # 8.1
    make_user("qcviewer4", ["품질"])
    assert _save(login_as("qcviewer4"), [_row(base, "TWC11", "권한")]).status_code == 403
