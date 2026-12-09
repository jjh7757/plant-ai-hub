"""검사항목등록 (ERP 04 5.2.1절)."""

import json
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdProc
from erp.modules.qc.models import QcInspItem, QcProcInspItem

P = "/api/v1/qc/FrmWQCInspItem"


def _save(c, item=(), types=(), causes=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"item": list(item), "defect_type": list(types), "defect_cause": list(causes)}})


def _q(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]


def _item(cd, name, **kw):
    return {"_state": "A", "insp_item_cd": cd, "insp_item_name": name, "is_incoming": False, "is_process": True, "is_final": False,
            "use_yn": True, **kw}


def _live(db, prefix):
    with db() as s:
        return [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key.startswith(prefix) and o.state == code("1010", "대기")]


def test_def_three_tabs(admin):  # 5.2.1 탭 1 검사항목, 탭 2 불량유형, 탭 3 불량원인
    d = admin.get(f"{P}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["검사항목", "불량유형", "불량원인"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["item"] == ["검사항목코드", "검사항목명", "수입검사", "공정검사", "최종검사", "검사방법", "판정방식", "기준값", "하한", "상한", "단위", "사용여부"]
    assert cols["defect_type"] == ["불량유형코드", "불량유형명", "관련 검사항목", "사용여부"]
    assert cols["defect_cause"] == ["불량원인코드", "불량원인명", "사용여부"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"] and [c["label"] for c in d["cond"]] == ["검사항목명", "검사종류", "사용여부"]


def test_query_seed_and_filters(admin):  # 3.6 견본
    sh = _q(admin)
    assert len(sh["item"]["rows"]) >= 15 and len(sh["defect_type"]["rows"]) >= 9 and len(sh["defect_cause"]["rows"]) >= 7
    dt = {r["defect_type_cd"]: r for r in sh["defect_type"]["rows"]}
    assert dt["DT01"]["defect_type_name"] == "기공" and dt["DT01"]["insp_item_cd"] == "RT" and dt["DT01"]["insp_item_nm"] == "방사선투과(RT)"
    assert {r["insp_item_cd"] for r in _q(admin, insp_kind="수입검사")["item"]["rows"]} >= {"MTR", "DIM"}
    assert "MTR" not in {r["insp_item_cd"] for r in _q(admin, insp_kind="공정검사")["item"]["rows"]}
    assert {r["insp_item_cd"] for r in _q(admin, insp_item_name="치수")["item"]["rows"]} == {"DIM"}


def test_save_all_tabs_and_if_mes_01(admin, db):  # 5.2.1 저장 → IF-MES-01 insp-items·defect-types·defect-causes
    r = _save(admin, [_item("TI01", "시험검사", is_final=True, method="VT", judge_kind="N", std_value="10", lower_limit="9.5",
                            upper_limit="10.5", unit_name="mm")],
              [{"_state": "A", "defect_type_cd": "TDT1", "defect_type_name": "시험 불량", "use_yn": True}],
              [{"_state": "A", "defect_cause_cd": "TDC1", "defect_cause_name": "시험 원인", "use_yn": True}])
    assert r.status_code == 200, r.text
    row = next(x for x in _q(admin, insp_item_name="시험검사")["item"]["rows"] if x["insp_item_cd"] == "TI01")
    assert row["is_final"] and row["judge_kind"] == "N" and Decimal(row["lower_limit"]) == Decimal("9.5") and row["unit_name"] == "mm"
    sent = _live(db, "insp-items:TI01")
    assert sent and sent[0]["insp_item_name"] == "시험검사" and sent[0]["is_process"] is True and sent[0]["judge_kind"] == "N"
    assert _live(db, "defect-types:TDT1")[0]["defect_type_name"] == "시험 불량"
    assert _live(db, "defect-causes:TDC1")[0]["defect_cause_name"] == "시험 원인"
    # 불량유형이 같은 요청에서 만든 것이 아닌 검사항목을 가리킨다
    seq = row["insp_item_seq"]
    dt = next(x for x in _q(admin)["defect_type"]["rows"] if x["defect_type_cd"] == "TDT1")
    dt["_state"] = "U"; dt["insp_item_seq"] = seq
    assert _save(admin, types=[dt]).status_code == 200
    assert _live(db, "defect-types:TDT1")[0]["insp_item_cd"] == "TI01"


def test_code_unique_and_limits(admin):  # 5.2.1 코드* 유일, 하한 ≤ 상한
    r = _save(admin, [_item("DIM", "중복")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "insp_item_cd"
    r = _save(admin, types=[{"_state": "A", "defect_type_cd": "DT01", "defect_type_name": "중복", "use_yn": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "defect_type"
    r = _save(admin, causes=[{"_state": "A", "defect_cause_cd": "DC01", "defect_cause_name": "중복", "use_yn": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "defect_cause"
    r = _save(admin, [_item("TI02", "한계", lower_limit="5", upper_limit="1")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "lower_limit"


def test_process_flag_locked_by_proc_item_and_delete_blocked(admin, db):  # 5.2.2 공정검사 체크된 항목만 공정별검사항목에, 쓰는 코드는 지우지 않는다
    row = next(x for x in _q(admin)["item"]["rows"] if x["insp_item_cd"] == "HYDRO")
    row["_state"] = "U"; row["is_process"] = False
    r = _save(admin, [row])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_process"
    row["_state"] = "D"
    r = _save(admin, [row])
    assert r.status_code == 409 and "쓰여 지울 수 없습니다" in r.json()["message"]
    # 불량유형이 가리키는 검사항목도 지울 수 없다. 쓰지 않는 코드는 지우고 deleted를 보낸다
    assert _save(admin, [_item("TI03", "지울 항목")]).status_code == 200
    gone = next(x for x in _q(admin)["item"]["rows"] if x["insp_item_cd"] == "TI03"); gone["_state"] = "D"
    assert _save(admin, [gone]).status_code == 200
    assert [x for x in _live(db, "insp-items:TI03") if x.get("deleted")]
    # 부적합·실적이 쓰는 불량유형은 지울 수 없다
    from erp.modules.pd.models import PdWorkResult
    dt = next(x for x in _q(admin)["defect_type"]["rows"] if x["defect_type_cd"] == "DT02")
    with db() as s:
        from erp.modules.qc.models import QcDefectType
        seq = s.scalars(select(QcDefectType).where(QcDefectType.defect_type_cd == "DT02")).one().defect_type_seq
        s.add(PdWorkResult(result_no="TWR0001", source=code("6013", "ERP"), work_date=__import__("datetime").date(2026, 12, 1),
                           wo_seq=1, item_seq=1, defect_type_seq=seq))
    dt["_state"] = "D"
    r = _save(admin, types=[dt])
    assert r.status_code == 409 and "작업실적" in r.json()["message"]


def test_rw_needed(make_user, login_as):  # 8.1 [PJT품질] 공정검사: 생산은 읽기, 품질은 읽고쓰기
    make_user("pdviewer", ["생산"]); make_user("qcmgr", ["품질"])
    assert _save(login_as("pdviewer"), [_item("TI09", "권한")]).status_code == 403
    assert _save(login_as("qcmgr"), [_item("TI09", "권한")]).status_code == 200
