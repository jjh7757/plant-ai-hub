"""02-07 공정별배분워크센터등록 (02 5.7절, 3.3절, 7.7절, 8.1~8.3절)."""

from __future__ import annotations

from sqlalchemy import delete, select

from mes.modules.md.models import MdItemProcWc
from mes.modules.sy.models import SyDataChangeLog, SyFunc, SyGroupFuncAuth
from mes.modules.wo.models import WoProcWc

from ..md.helpers import grant_plants, make_crew, make_wc
from .helpers import p1, proc, wc_of

P = "/api/v1/mes/wo/02-07"


def _ids(db):
    with db() as s:
        return {"plant": p1(s).plant_seq, "p50": proc(s, "P50").proc_seq, "p10": proc(s, "P10").proc_seq,
                "p70": proc(s, "P70").proc_seq, "wc150": wc_of(s, "WC150").wc_seq, "wc151": wc_of(s, "WC151").wc_seq,
                "wc110": wc_of(s, "WC110").wc_seq, "wc170": wc_of(s, "WC170").wc_seq, "wc140": wc_of(s, "WC140").wc_seq}


def _left(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return {x["proc_cd"]: x for x in r.json()["sheets"]["proc"]["rows"]}


def _right(c, plant, proc_seq, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}, "key": {"proc_seq": proc_seq, "plant_seq": plant}, "from": "proc"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert set(j["sheets"]) == {"cand"}  # 오른쪽만 준다
    return j["head"], j["sheets"]["cand"]["rows"]


def _save(c, plant, proc_seq, rows):
    return c.post(f"{P}/save", json={"head": {"plant_seq": plant, "proc_seq": proc_seq}, "sheets": {"cand": rows}})


def _new(plant, proc_seq, wc_seq, **kw):
    return {"_state": "A", "plant_seq": plant, "proc_seq": proc_seq, "wc_seq": wc_seq, "use_yn": True, "reason": "시험 사유", **kw}


def _db_rows(db, plant, proc_seq):
    with db() as s:
        return {wc_of_seq: r for wc_of_seq, r in ((r.wc_seq, (r.is_erp, r.sort_no, r.use_yn, r.reason))
                                                   for r in s.scalars(select(WoProcWc).where(WoProcWc.plant_seq == plant,
                                                                                            WoProcWc.proc_seq == proc_seq)))}


def test_def(admin):  # 02 5.7: 버튼·조회조건·왼쪽/오른쪽 시트 열(항목명 글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "공정별배분워크센터등록" and d["kind"] == "입력" and d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [a["label"] for a in d["actions"]] == ["ERP 등록 가져오기"]
    assert [f["label"] for f in d["cond"]] == ["공장", "공정", "사용 안 함 포함"] and d["cond"][0]["required"] is True
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("proc") == ["공정코드", "공정명", "공정검사여부", "후보 워크센터 수"]
    assert all(f.get("readonly") for f in sh["proc"]["columns"] if not f.get("hidden")) and sh["proc"]["select_query"] is True
    assert vis("cand") == ["워크센터", "워크센터명", "워크센터구분", "생산부서", "ERP 등록", "작업반 수", "순서", "사용", "사유", "등록자", "등록일시"]
    ro = {f["label"] for f in sh["cand"]["columns"] if f.get("readonly") and not f.get("hidden")}
    assert ro == {"워크센터명", "워크센터구분", "생산부서", "ERP 등록", "작업반 수", "등록자", "등록일시"}  # 회색 칸
    wc = next(f for f in sh["cand"]["columns"] if f["name"] == "wc_seq")
    assert wc["required"] is True and wc["key_edit"] is True and wc["help"] == "crew_wc"
    assert d["layout"]["left"] == ["proc"]


def test_left_sheet(admin, db):  # 02 5.7 왼쪽 시트: 공정(회색)과 후보 워크센터 수. 시연 3.3절 표
    ids = _ids(db)
    left = _left(admin, ids["plant"])
    assert list(left) == [f"P{n}0" for n in range(1, 10)]
    assert left["P50"]["cand_count"] == 2 and left["P10"]["cand_count"] == 1 and left["P90"]["cand_count"] == 1
    assert left["P50"]["proc_name"] == "용접" and left["P90"]["is_proc_insp"] is True
    assert list(_left(admin, ids["plant"], proc_seq=ids["p50"])) == ["P50"]  # 조회조건 공정
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422  # 공장★
    head = admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}}).json()["head"]
    assert head is None  # 왼쪽 목록 배치: key 없는 조회는 head null


def test_right_sheet(admin, db):  # 02 5.7 오른쪽 시트
    ids = _ids(db)
    head, rows = _right(admin, ids["plant"], ids["p50"])
    assert head == {"plant_seq": ids["plant"], "proc_seq": ids["p50"]}
    assert [r["wc_cd"] for r in rows] == ["WC150", "WC151"]  # 순서
    a, b = rows
    assert a["is_erp"] is True and b["is_erp"] is False and "오세훈" in b["reason"] and a["reason"] is None
    assert a["wc_nm"] == "용접 1작업장" and a["wc_kind_nm"] == "사내생산" and a["prod_dept_nm"] == "용접팀" and a["crew_count"] == 1
    assert a["use_yn"] is True and a["created_at"] is not None and a["proc_wc_seq"]
    assert admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}, "key": {"proc_seq": 999999, "plant_seq": ids["plant"]},
                                          "from": "proc"}).status_code == 409


def test_include_unused(admin, db):  # 02 5.7 조회조건 ☐사용 안 함 포함
    ids = _ids(db)
    with db() as s:
        s.scalars(select(WoProcWc).where(WoProcWc.proc_seq == ids["p50"], WoProcWc.wc_seq == ids["wc151"])).one().use_yn = False
    assert [r["wc_cd"] for r in _right(admin, ids["plant"], ids["p50"])[1]] == ["WC150"]
    assert [r["wc_cd"] for r in _right(admin, ids["plant"], ids["p50"], include_unused=True)[1]] == ["WC150", "WC151"]
    assert _left(admin, ids["plant"])["P50"]["cand_count"] == 1 and _left(admin, ids["plant"], include_unused=True)["P50"]["cand_count"] == 2


def test_save_add_row(admin, db):  # 02 5.7 저장: 새 후보. 순서를 비우면 끝(+10), ERP 등록 아님
    ids = _ids(db)
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"], reason="절단기 여유 시 용접 보조")])
    assert r.status_code == 200, r.text
    assert r.json()["key"] == {"plant_seq": ids["plant"], "proc_seq": ids["p50"]} and "저장했습니다" in r.json()["message"]
    rows = _db_rows(db, ids["plant"], ids["p50"])
    assert rows[ids["wc110"]] == (False, rows[ids["wc151"]][1] + 10, True, "절단기 여유 시 용접 보조")
    got = _right(admin, ids["plant"], ids["p50"])[1]
    assert [x["wc_cd"] for x in got] == ["WC150", "WC151", "WC110"] and got[2]["is_erp"] is False
    # 머리의 공정·공장으로도 저장된다(행에 값이 없을 때)
    r = admin.post(f"{P}/save", json={"head": {"plant_seq": ids["plant"], "proc_seq": ids["p10"]},
                                      "sheets": {"cand": [{"_state": "A", "wc_seq": ids["wc140"], "use_yn": True, "reason": "머리 값 사용",
                                                           "sort_no": 5}]}})
    assert r.status_code == 200, r.text
    assert _db_rows(db, ids["plant"], ids["p10"])[ids["wc140"]] == (False, 5, True, "머리 값 사용")


def test_duplicate_422(admin, db):  # 02 7.7·6.6: 공정 × 워크센터는 공장 안에서 유일
    ids = _ids(db)
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc151"])])  # 이미 있다
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("cand", 0, "wc_seq") and "이미" in e["message"]
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"]), _new(ids["plant"], ids["p50"], ids["wc110"])])
    assert r.status_code == 422 and [(x["row"], x["field"]) for x in r.json()["errors"]] == [(1, "wc_seq")]  # 같은 요청 안의 중복
    assert ids["wc110"] not in _db_rows(db, ids["plant"], ids["p50"])  # 한 트랜잭션: 하나도 저장되지 않았다


def test_reason_required_for_non_erp(admin, db):  # 02 5.7 ② ERP 등록이 아닌 행은 사유가 있어야 저장된다
    ids = _ids(db)
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"], reason="  ")])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("cand", 0, "reason")
    # 수정에서 비워도 막는다(ERP 등록 아닌 행)
    _, rows = _right(admin, ids["plant"], ids["p50"])
    b = next(x for x in rows if x["wc_cd"] == "WC151")
    r = _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "U", "reason": ""}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "reason"
    # ERP 등록 행은 사유가 없어도 된다
    a = next(x for x in rows if x["wc_cd"] == "WC150")
    assert _save(admin, ids["plant"], ids["p50"], [{**a, "_state": "U", "sort_no": 5}]).status_code == 200


def test_wc_rules_422(admin, db, make_plant):  # 02 7.7 거르기: 같은 공장·사용 중 워크센터
    ids = _ids(db)
    tp1 = make_plant("TP1")
    other = make_wc(db, tp1, "T07WC9")
    unused = make_wc(db, ids["plant"], "T07WC8", use_yn=False)
    for wc, text in ((other, "같은 공장"), (unused, "사용하지 않는"), (999999, "없는 워크센터")):
        r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], wc)])
        assert r.status_code == 422, (wc, r.text)
        assert r.json()["errors"][0]["field"] == "wc_seq" and text in r.json()["errors"][0]["message"]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"cand": [{"_state": "A", "wc_seq": ids["wc110"], "reason": "x"}]}})
    assert r.status_code == 422 and "공정을 고른" in r.json()["errors"][0]["message"]  # 공정이 어디에도 없다


def test_warn_kind_mismatch(admin, db):  # 02 5.7 ③ 같은 공정의 ERP 등록 워크센터와 워크센터구분이 다르면 경고하고 저장
    ids = _ids(db)
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc170"], reason="외주 시험")])  # WC170 = 사내외주
    assert r.status_code == 200, r.text
    assert "경고" in r.json()["message"] and "워크센터구분" in r.json()["message"] and "사내외주" in r.json()["message"]
    assert ids["wc170"] in _db_rows(db, ids["plant"], ids["p50"])  # 경고하고 저장한다
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"], reason="같은 구분")])
    assert "워크센터구분" not in r.json()["message"]  # 같은 구분(사내생산)이면 경고 없음


def test_warn_no_crew(admin, db):  # 02 5.7 ④ 사용 중 작업반이 없는 워크센터는 경고(배분할 수 없다)
    ids = _ids(db)
    wc = make_wc(db, ids["plant"], "T07WC1")
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], wc)])
    assert r.status_code == 200 and "작업반이 없어" in r.json()["message"] and "T07WC1" in r.json()["message"]
    assert wc in _db_rows(db, ids["plant"], ids["p50"])
    crew = make_crew(db, ids["plant"], wc, "T07WC1-A")
    wc2 = make_wc(db, ids["plant"], "T07WC2")
    make_crew(db, ids["plant"], wc2, "T07WC2-A")
    r = _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], wc2)])
    assert "작업반이 없어" not in r.json()["message"] and crew
    # 사용을 끄는 저장은 경고하지 않는다
    _, rows = _right(admin, ids["plant"], ids["p50"])
    x = next(r_ for r_ in rows if r_["wc_cd"] == "T07WC1")
    r = _save(admin, ids["plant"], ids["p50"], [{**x, "_state": "U", "use_yn": False}])
    assert r.status_code == 200 and "경고" not in r.json()["message"]


def test_update_rules(admin, db):  # 02 5.7: 사용·순서·사유만 고친다. 워크센터는 바꾸지 못한다. ERP 등록 행도 사용은 끌 수 있다
    ids = _ids(db)
    _, rows = _right(admin, ids["plant"], ids["p50"])
    a = next(x for x in rows if x["wc_cd"] == "WC150")
    assert _save(admin, ids["plant"], ids["p50"], [{**a, "_state": "U", "use_yn": False}]).status_code == 200
    assert _db_rows(db, ids["plant"], ids["p50"])[ids["wc150"]][2] is False and _db_rows(db, ids["plant"], ids["p50"])[ids["wc150"]][0] is True
    _, rows = _right(admin, ids["plant"], ids["p50"], include_unused=True)
    b = next(x for x in rows if x["wc_cd"] == "WC151")
    r = _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "U", "wc_seq": ids["wc110"]}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "wc_seq"
    r = _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "U", "sort_no": 99, "reason": "사유 수정"}])
    assert r.status_code == 200 and _db_rows(db, ids["plant"], ids["p50"])[ids["wc151"]][1:] == (99, True, "사유 수정")
    stale = {**b, "_state": "U", "updated_at": "2020-01-01T00:00:00"}
    assert _save(admin, ids["plant"], ids["p50"], [stale]).status_code == 409  # 다른 사람이 먼저 고쳤다
    assert _save(admin, ids["plant"], ids["p50"], [{"_state": "U", "proc_wc_seq": 999999, "wc_seq": ids["wc110"]}]).status_code == 422


def test_delete_rules(admin, db):  # 02 5.7 ① ERP 등록 행은 지우지 못하고 사용만 끈다
    ids = _ids(db)
    _, rows = _right(admin, ids["plant"], ids["p50"])
    a = next(x for x in rows if x["wc_cd"] == "WC150")
    b = next(x for x in rows if x["wc_cd"] == "WC151")
    r = _save(admin, ids["plant"], ids["p50"], [{**a, "_state": "D"}])
    assert r.status_code == 409 and r.json()["code"] == "conflict" and "ERP에 등록된" in r.json()["message"]
    assert ids["wc150"] in _db_rows(db, ids["plant"], ids["p50"])
    r = _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "D"}])  # ERP 등록이 아닌 행은 지운다
    assert r.status_code == 200 and ids["wc151"] not in _db_rows(db, ids["plant"], ids["p50"])
    r = _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "D"}])  # 이미 지웠다
    assert r.status_code == 422


def test_change_log(admin, db):  # 02 5.7 ⑤ 바꾼 내용은 01 데이터 변경 기록에 남는다
    ids = _ids(db)
    assert _save(admin, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"], reason="기록 시험")]).status_code == 200
    _, rows = _right(admin, ids["plant"], ids["p50"])
    b = next(x for x in rows if x["wc_cd"] == "WC110")
    assert _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "U", "use_yn": False}]).status_code == 200
    assert _save(admin, ids["plant"], ids["p50"], [{**b, "_state": "D"}]).status_code == 200
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "wo_proc_wc").order_by(SyDataChangeLog.log_seq)))
    assert [lg.work_kind for lg in logs][-3:] == ["추가", "수정", "삭제"]
    assert "use_yn" in logs[-2].changes


def test_import_erp(admin, db):  # 02 5.7 ① [ERP 등록 가져오기]: 표에 없는 (공정, 워크센터) 쌍만 ERP 등록 행으로
    ids = _ids(db)  # 시연 품목의 md_item_proc_wc 쌍: (P50, WC150), (P70, WC170)

    def run(**params):
        r = admin.post(f"{P}/actions/import_erp", json={"params": {"plant_seq": ids["plant"], **params}})
        assert r.status_code == 200, r.text
        return r.json()

    assert run()["result"] == {"added": 0}  # 시연 seed에 모두 들어 있다
    with db() as s:  # P70/WC170 행을 지우고, 이미 있는 다른 행은 사용을 꺼 둔다
        s.execute(delete(WoProcWc).where(WoProcWc.proc_seq == ids["p70"], WoProcWc.wc_seq == ids["wc170"]))
        s.scalars(select(WoProcWc).where(WoProcWc.proc_seq == ids["p50"], WoProcWc.wc_seq == ids["wc150"])).one().use_yn = False
    r = run()
    assert r["result"] == {"added": 1} and "1건" in r["message"]
    row = _db_rows(db, ids["plant"], ids["p70"])[ids["wc170"]]
    assert row[0] is True and row[2] is True and row[3] is None  # ERP 등록 행
    assert _db_rows(db, ids["plant"], ids["p50"])[ids["wc150"]][2] is False  # 이미 있는 행은 건드리지 않는다
    assert run()["result"] == {"added": 0}  # 다시 해도 같다
    # 지워진 ERP 행(erp_deleted)은 가져오지 않는다
    with db() as s:
        s.execute(delete(WoProcWc).where(WoProcWc.proc_seq == ids["p70"], WoProcWc.wc_seq == ids["wc170"]))
        for m in s.scalars(select(MdItemProcWc)):
            m.erp_deleted = True
    assert run()["result"] == {"added": 0}
    assert ids["wc170"] not in _db_rows(db, ids["plant"], ids["p70"])
    assert admin.post(f"{P}/actions/import_erp", json={"params": {}}).status_code == 422  # 공장★


def test_permissions(login_as, make_user, db):  # 02 8.1·8.2: PRODCTL RW, 다른 그룹 r. 기능 WO.PROC_WC
    ids = _ids(db)
    pu = make_user("tw07", ["PRODCTL"], plant="P1")
    grant_plants(db, pu.worker_seq, rw=[ids["plant"]])
    prod = login_as("tw07")
    d = prod.get(f"{P}/def").json()
    assert d["auth"]["can_rw"] is True and d["def"]["buttons"] == ["new", "query", "save", "delete_row"]
    assert [a["id"] for a in d["def"]["actions"]] == ["import_erp"]
    assert _save(prod, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"])]).status_code == 200
    make_user("tw07f", ["FOREMAN"], plant="P1")  # 폴더는 RW지만 이 화면은 r
    fore = login_as("tw07f")
    d = fore.get(f"{P}/def").json()
    assert d["auth"]["can_rw"] is False and d["auth"]["can_read"] is True and d["def"]["buttons"] == ["query"] and d["def"]["actions"] == []
    assert fore.post(f"{P}/save", json={"head": None, "sheets": {"cand": [_new(ids["plant"], ids["p50"], ids["wc140"])]}}).status_code == 403
    assert fore.post(f"{P}/actions/import_erp", json={"params": {"plant_seq": ids["plant"]}}).status_code == 403
    assert fore.post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}}).status_code == 200  # 읽기는 된다
    make_user("tw07w", ["WORKER"])
    assert login_as("tw07w").get(f"{P}/def").status_code == 403
    # 기능 권한 WO.PROC_WC: 부여를 빼면 RW여도 저장·가져오기가 막힌다(8.2절)
    with db() as s:
        fs = s.scalars(select(SyFunc.func_seq).where(SyFunc.func_cd == "WO.PROC_WC")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == fs))
    r = _save(prod, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc140"])])
    assert r.status_code == 403 and "WO.PROC_WC" in r.json()["message"]
    assert prod.post(f"{P}/actions/import_erp", json={"params": {"plant_seq": ids["plant"]}}).status_code == 403


def test_plant_scope(login_as, make_user, db, make_plant):  # 02 8.3: 읽기 공장만 조회, 쓰기 공장만 저장
    ids = _ids(db)
    tp1 = make_plant("TP1")
    u = make_user("tw07s", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[tp1], r=[ids["plant"]])  # P1은 읽기만
    c = login_as("tw07s")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}}).status_code == 200
    r = _save(c, ids["plant"], ids["p50"], [_new(ids["plant"], ids["p50"], ids["wc110"])])
    assert r.status_code == 403 and r.json()["code"] == "forbidden"  # 쓰기 공장이 아니다
    assert c.post(f"{P}/actions/import_erp", json={"params": {"plant_seq": ids["plant"]}}).status_code == 403
    wc = make_wc(db, tp1, "T07WC7")
    make_crew(db, tp1, wc, "T07WC7-A")
    r = _save(c, tp1, ids["p50"], [_new(tp1, ids["p50"], wc)])
    assert r.status_code == 200, r.text
    assert _left(c, tp1)["P50"]["cand_count"] == 1 and _left(c, tp1)["P10"]["cand_count"] == 0  # 공장마다 따로 센다
    u2 = make_user("tw07t", ["PRODCTL"], plant="TP1")
    grant_plants(db, u2.worker_seq, rw=[tp1])
    assert login_as("tw07t").post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}}).status_code == 403  # 읽기 공장이 아니다


def test_excel(admin, db):
    ids = _ids(db)
    r = admin.get(f"{P}/excel", params={"plant_seq": ids["plant"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
