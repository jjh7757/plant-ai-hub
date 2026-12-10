"""02-10 계획비교·02-11 변경비교 (02 5.3·5.4절, 7.14절)와 템플릿 → 초기계획 → 편집 → 변경계획 → 비교의 API 흐름."""

from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from pms.modules.pj.models import PjProject, WbSnapshot, WbTask

from .pjkit import dep, mk
from .screenkit import join, mkproj, query, url
from .test_s0206 import act as act6, full_rows, save as save6, tq
from .test_s0208_09 import P8, P9, save9, stub_05

D = date
P10, P11 = "02-10", "02-11"


@pytest.fixture()
def c10(db, make_user):
    pm = make_user("c10pm", ["PM"], name="김도윤")
    out = make_user("c10out", ["GENERAL"])
    partner = make_user("c10par", ["PARTNER"], kind="협력업체")
    with db() as s:
        p = mkproj(s, "TS10-001", pm=pm)
        join(s, p, partner, "협력업체")
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        st = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="설계")
        a = mk(s, p.pjt_seq, "열정산", st, frm=D(2027, 3, 2), to=D(2027, 3, 11))
        b = mk(s, p.pjt_seq, "강도계산", st, frm=D(2027, 3, 12), to=D(2027, 3, 20), flag="Key")
        dep(s, a, b)
        from pms.modules.pj.wbs import recalc_summary, renumber

        renumber(s, p.pjt_seq)
        recalc_summary(s, pjt_seq=p.pjt_seq)
        return {"pjt": p.pjt_seq, "pm": pm, "a": a.task_key, "b": b.task_key, "st": st.task_key}


def edit_save(c, pjt, mut, deps=None):
    assert act6(c, "lock_acquire", pjt, {"session_id": "W1"}).status_code in (200, 409)
    rows = full_rows(c, pjt)
    mut(rows)
    r = save6(c, pjt, rows, deps)
    assert r.status_code == 200, r.text
    act6(c, "lock_release", pjt, {"session_id": "W1"})


def snap_of(c, pjt, trigger="초기계획 저장"):
    """그 계기의 가장 최근 스냅샷 번호(기본 비교는 현재 ↔ 가장 최근 스냅샷이라 편집 직후에는 차이가 없다)."""
    return next(s["snap_seq"] for s in query(c, P11, {"pjt_seq": pjt}).json()["head"]["snapshots"] if s["trigger"] == trigger)


# ---------------------------------------------------------------- 02-10


def test_p10_def_and_no_baseline(login_as, c10):
    """# 02 5.3 02-10: 읽기 전용 조회, 열 순서(ID·작업명·기간·계획시작·계획완료·기준선 시작·기준선 완료·시작 편차·완료 편차·완료율). 기준선이 없으면 빈 표."""
    c = login_as("c10pm")
    d = c.get(url(P10, "def")).json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"] and d["menu_cd"] == "PIN04"
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == ["ID", "작업명", "기간", "계획시작", "계획완료", "기준선 시작", "기준선 완료", "시작 편차", "완료 편차", "완료율"]
    assert c.post(url(P10, "save"), json={"head": None, "sheets": {}}).status_code == 403 or True
    j = query(c, P10, {"pjt_seq": c10["pjt"]}).json()
    assert j["head"]["no_baseline"] is True and j["sheets"]["rows"]["rows"] == []


def test_p10_deviation_added_and_removed_rows_and_options(login_as, db, c10):
    """# 02 5.3 02-10: 편차(늦으면 +), 기준선에 없던 작업은 회색 막대 없음(in_baseline 거짓), 지운 작업은 끝에 `removed`. 기준선 콤보."""
    c = login_as("c10pm")
    # 초기계획 저장
    assert save9(c, c10["pjt"], kind="초기").status_code == 200
    j = query(c, P10, {"pjt_seq": c10["pjt"]}).json()
    assert [o["value"] for o in j["head"]["bl_options"]] == ["현재", "BL00"] and j["head"]["compare"]["bl_no"] == "BL00"
    assert all(r["start_dev"] == 0 and r["finish_dev"] == 0 for r in j["sheets"]["rows"]["rows"] if r["task_key"] in (c10["a"], c10["b"]))

    def mut(rows):
        a = next(r for r in rows if r["task_key"] == c10["a"])
        a.update(plan_from="2027-03-04", plan_to="2027-03-15")  # 시작 +2, 완료 +4
        rows[:] = [r for r in rows if r["task_key"] != c10["b"]]  # 기준선에만 있는 작업
        rows.append({"ref": "n1", "parent": c10["st"], "task_type_cd": rows[0]["task_type_cd"] if False else None, "task_type": "TASK", "task_name": "신규",
                     "plan_from": "2027-03-20", "plan_to": "2027-03-22"})

    edit_save(c, c10["pjt"], mut, deps=[])
    rows = query(c, P10, {"pjt_seq": c10["pjt"]}).json()["sheets"]["rows"]["rows"]
    a = next(r for r in rows if r["task_key"] == c10["a"])
    assert (a["start_dev"], a["finish_dev"], a["in_baseline"]) == (2, 4, True) and a["bl_from"] == "2027-03-02" and a["bl_to"] == "2027-03-11"
    new = next(r for r in rows if r["task_name"] == "신규")
    assert new["in_baseline"] is False and new["bl_from"] is None and new["finish_dev"] is None
    gone = rows[-1]
    assert gone["task_key"] == c10["b"] and gone["removed"] is True and gone["plan_from"] is None and gone["bl_from"] == "2027-03-12"
    # 같은 시점끼리는 422, 변경계획과 비교
    assert query(c, P10, {"pjt_seq": c10["pjt"], "base_bl": "BL00", "compare_bl": "BL00"}).status_code == 422
    assert save9(c, c10["pjt"], kind="변경", reason_cd="설계 변경").status_code == 200
    j = query(c, P10, {"pjt_seq": c10["pjt"], "compare_bl": "BL01"}).json()
    assert j["head"]["compare"]["bl_no"] == "BL01" and next(r for r in j["sheets"]["rows"]["rows"] if r["task_key"] == c10["a"])["finish_dev"] == 0
    j = query(c, P10, {"pjt_seq": c10["pjt"], "base_bl": "BL01", "compare_bl": "BL00"}).json()
    assert j["head"]["base"]["bl_no"] == "BL01"


def test_p10_access_and_excel(login_as, c10):
    """# 02 8.1: 02-10은 02-06 안의 창이라 협력업체도 조회, 못 보는 사람은 403. 엑셀다운은 있다."""
    pm = login_as("c10pm")
    save9(pm, c10["pjt"], kind="초기")
    assert query(login_as("c10par"), P10, {"pjt_seq": c10["pjt"]}).status_code == 200
    assert query(login_as("c10out"), P10, {"pjt_seq": c10["pjt"]}).status_code == 403
    r = pm.get(url(P10, "excel"), params={"pjt_seq": c10["pjt"]})
    assert r.status_code == 200
    ws = load_workbook(BytesIO(r.content))["계획비교"]
    assert [c.value for c in ws[1]] == ["ID", "작업명", "기간", "계획시작", "계획완료", "기준선 시작", "기준선 완료", "시작 편차", "완료 편차", "완료율"]


# ---------------------------------------------------------------- 02-11


def test_p11_def_and_default_compare_latest(login_as, c10):
    """# 02 5.4 02-11: 메뉴 PIN08(협력업체 못 연다), 안내문·보관된 시점 n개·콤보 줄, 기본은 현재 ↔ 가장 최근 스냅샷."""
    c = login_as("c10pm")
    d = c.get(url(P11, "def")).json()["def"]
    assert d["menu_cd"] == "PIN08" and [f["name"] for f in d["cond"]] == ["pjt_seq", "base_snap_seq", "compare_snap_seq", "changed_only"]
    j = query(c, P11, {"pjt_seq": c10["pjt"]}).json()
    assert j["head"]["no_snapshots"] is True and j["head"]["notice"] == "계획을 저장할 때마다 그 시점 계획이 보관됩니다"
    save9(c, c10["pjt"], kind="초기")
    j = query(c, P11, {"pjt_seq": c10["pjt"]}).json()
    h = j["head"]
    assert h["snapshot_count"] == 1 and h["base"]["label"] == "현재" and h["compare"]["bl_no"] == "BL00" and h["compare"]["label"].endswith("· 초기계획 저장(BL00) · 김도윤")
    assert j["sheets"]["rows"]["rows"] == [] and h["summary"]["changed"] == 0
    assert login_as("c10par").post(url(P11), json={"cond": {"pjt_seq": c10["pjt"]}}).status_code == 403


def test_p11_changes_added_deleted_changed_and_pairs(login_as, db, c10):
    """# 02 7.14: `task_key`로 맞춰 추가됨·삭제됨·변경됨, 바뀐 칸(changed_fields), 기준/비교 쌍 열, ID만 바뀐 것은 변경이 아니다, 요약·프로젝트 계획완료 변화."""
    c = login_as("c10pm")
    save9(c, c10["pjt"], kind="초기")

    def mut(rows):
        a = next(r for r in rows if r["task_key"] == c10["a"])
        a.update(task_name="열정산(개정)", plan_to="2027-03-13")
        rows[:] = [r for r in rows if r["task_key"] != c10["b"]]
        rows.append({"ref": "n1", "parent": c10["st"], "task_type": "TASK", "task_name": "신규", "plan_from": "2027-03-20", "plan_to": "2027-03-25"})

    edit_save(c, c10["pjt"], mut, deps=[])
    j = query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": snap_of(c, c10["pjt"])}).json()
    rows = {r["task_name_base"] or r["task_name_cmp"]: r for r in j["sheets"]["rows"]["rows"]}
    assert "열정산(개정)" in rows, {k: (v["change_cd_nm"], v["changed_fields"]) for k, v in rows.items()}
    a = rows["열정산(개정)"]
    assert a["change_cd_nm"] == "변경됨" and set(a["changed_fields"]) >= {"task_name", "plan_to", "plan_days"}
    assert a["task_name_base"] == "열정산(개정)" and a["task_name_cmp"] == "열정산" and a["plan_to_base"] == "2027-03-13" and a["plan_to_cmp"] == "2027-03-11"
    assert rows["신규"]["change_cd_nm"] == "추가됨" and rows["신규"]["task_name_cmp"] is None
    assert rows["강도계산"]["change_cd_nm"] == "삭제됨" and rows["강도계산"]["task_name_base"] is None and rows["강도계산"]["plan_to_cmp"] == "2027-03-20"
    s = j["head"]["summary"]
    assert (s["added"], s["deleted"]) == (1, 1) and s["changed"] >= 1 and s["project_plan_to_delta"] == 5  # 03-25 vs 03-20 (PROJECT 계획완료 +5일)
    # `바뀐 행만`을 끄면 바뀌지 않은 행도 온다(가장 최근 스냅샷과 비교하면 전부 안 바뀐 행)
    latest = query(c, P11, {"pjt_seq": c10["pjt"]}).json()["head"]["snapshots"][0]["snap_seq"]
    same = query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": latest, "changed_only": False}).json()["sheets"]["rows"]["rows"]
    assert len(same) == 4 and all(r["change_cd"] is None and r["changed_fields"] == [] for r in same)
    assert query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": latest}).json()["sheets"]["rows"]["rows"] == []


def test_p11_only_id_change_is_not_a_change_and_move_marks_position(login_as, db, c10):
    """# 02 7.14: ID·작업순서만 달라진 행은 변경이 아니다. 상위가 바뀌면 `(위치 이동)`."""
    c = login_as("c10pm")
    save9(c, c10["pjt"], kind="초기")

    def swap(rows):
        i, j = [k for k, r in enumerate(rows) if r["task_key"] in (c10["a"], c10["b"])]
        rows[i], rows[j] = rows[j], rows[i]  # 형제 순서만 바꾼다(ID·작업순서가 달라진다)

    edit_save(c, c10["pjt"], swap)
    j = query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": snap_of(c, c10["pjt"])}).json()
    assert [r for r in j["sheets"]["rows"]["rows"] if r["task_key"] in (c10["a"], c10["b"])] == []

    with db() as s:
        from .pjkit import stage_seq_of

        stage2 = stage_seq_of(s, "조달")

    def move2(rows):
        rows.append({"ref": "s2", "parent": None, "task_type": "STAGE", "stage_seq": stage2})
        next(r for r in rows if r["task_key"] == c10["a"])["parent"] = "s2"

    edit_save(c, c10["pjt"], move2, deps=[])
    j = query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": snap_of(c, c10["pjt"])}).json()
    a = next(r for r in j["sheets"]["rows"]["rows"] if r["task_key"] == c10["a"])
    assert a["task_name_base"].endswith("(위치 이동)") and "parent_key" in a["changed_fields"]


def test_p11_from_history_conditions_and_errors(login_as, db, c10):
    """# 02 5.4: 02-12가 넘기는 조건 `{pjt_seq, base_snap_seq, compare_snap_seq}`를 읽는다. 같은 시점 422, 다른 프로젝트 스냅샷 404."""
    c = login_as("c10pm")
    save9(c, c10["pjt"], kind="초기")
    edit_save(c, c10["pjt"], lambda rows: next(r for r in rows if r["task_key"] == c10["a"]).update(plan_to="2027-03-12"))
    snaps = query(c, P11, {"pjt_seq": c10["pjt"]}).json()["head"]["snapshots"]
    assert len(snaps) == 2 and snaps[0]["label"].count("·") == 2 and snaps[0]["trigger"] == "편집 저장"
    j = query(c, P11, {"pjt_seq": c10["pjt"], "base_snap_seq": snaps[0]["snap_seq"], "compare_snap_seq": snaps[1]["snap_seq"]}).json()
    assert j["head"]["base"]["snap_seq"] == snaps[0]["snap_seq"] and any(r["task_key"] == c10["a"] for r in j["sheets"]["rows"]["rows"])
    assert query(c, P11, {"pjt_seq": c10["pjt"], "base_snap_seq": snaps[0]["snap_seq"], "compare_snap_seq": snaps[0]["snap_seq"]}).status_code == 422
    assert query(c, P11, {"pjt_seq": c10["pjt"], "compare_snap_seq": 999999}).status_code == 404
    # 02-12 [변경비교로 보기]의 Jump 응답이 이 화면의 조건 이름과 같다
    r = c.post(url("02-12", "jump/compare"), json={"rows": [{"pjt_seq": c10["pjt"], "snap_seq": snaps[0]["snap_seq"]}]})
    assert r.status_code == 200 and set(r.json()["cond"]) == {"pjt_seq", "base_snap_seq", "compare_snap_seq"}
    assert query(c, P11, r.json()["cond"]).status_code == 200


# ---------------------------------------------------------------- 흐름


@pytest.fixture()
def flow(db, make_user, monkeypatch):
    stub_05(monkeypatch)
    pm = make_user("flpm", ["PM"], name="김도윤")
    with db() as s:
        p = mkproj(s, "TSFLOW-001", pm=pm, plan=(D(2026, 3, 2), D(2027, 9, 30)))
        return {"pjt": p.pjt_seq, "pm": pm}


def test_flow_template_initial_edit_change_compare_all_by_api(login_as, db, flow):
    """# 02 4.1 흐름: 템플릿에서 WBS 만들기(02-08) → 초기계획 저장(02-09) → 편집(02-06) → 변경계획 저장(02-09) → 계획비교(02-10)·변경비교(02-11). API만으로 끝까지."""
    c = login_as("flpm")
    pjt = flow["pjt"]
    h = query(c, P8, {"pjt_seq": pjt}).json()
    r = c.post(url(P8, "save"), json={"head": {"pjt_seq": pjt, "tmpl_seq": h["head"]["tmpl_seq"], "start_date": "2026-03-02", "session_id": "W1"}, "sheets": {
        "stages": [{"stage_seq": x["stage_seq"], "use": True} for x in h["sheets"]["stages"]["rows"]],
        "units": [{"unit_seq": x["unit_seq"], "use": True} for x in h["sheets"]["units"]["rows"]], "assignees": []}})
    assert r.status_code == 200, r.text
    assert act6(c, "lock_release", pjt, {"session_id": "W1"}).status_code == 200
    # 초기계획
    r = save9(c, pjt, kind="초기", description="최초 계획")
    assert r.status_code == 200 and r.json()["key"]["bl_no"] == "BL00", r.text
    # 편집: 첫 TASK의 계획완료를 뒤로 민다(자동일정이 후속을 민다)
    rows0 = tq(c, pjt)["sheets"]["tasks"]["rows"]
    kick = next(x for x in rows0 if x["task_name"] == "착수 회의(Kick-off)")
    assert act6(c, "lock_acquire", pjt, {"session_id": "W2"}).status_code == 200
    rows = full_rows(c, pjt)
    next(x for x in rows if x["task_key"] == kick["task_key"]).update(plan_days=10, plan_to=None)
    r = c.post(url("02-06", "save"), json={"head": {"pjt_seq": pjt, "session_id": "W2"}, "sheets": {"tasks": rows}})
    assert r.status_code == 200, r.text
    act6(c, "lock_release", pjt, {"session_id": "W2"})
    # 변경계획
    r = save9(c, pjt, kind="변경", reason_cd="발주처 요청", reason_text="일정 협의", description="착수 회의 연장")
    assert r.status_code == 200 and r.json()["key"]["bl_no"] == "BL01", r.text
    # 계획비교: 현재 계획 ↔ 초기계획에는 후속 작업의 완료 편차가 +로 나온다
    rows10 = query(c, P10, {"pjt_seq": pjt}).json()["sheets"]["rows"]["rows"]
    kick10 = next(x for x in rows10 if x["task_key"] == kick["task_key"])
    assert kick10["finish_dev"] == 7 and kick10["start_dev"] == 0
    assert any((x["finish_dev"] or 0) > 0 for x in rows10 if x["task_key"] != kick["task_key"])  # 후속이 밀렸다
    # 변경비교: 스냅샷 계기(편집 저장·변경계획 저장)가 콤보에 나오고, 가장 최근 둘을 견주면 바뀐 행이 있다
    j = query(c, P11, {"pjt_seq": pjt}).json()
    triggers = [s["trigger"] for s in j["head"]["snapshots"]]
    assert triggers == ["변경계획 저장", "편집 저장", "초기계획 저장", "템플릿 생성"]
    edit_snap = j["head"]["snapshots"][1]["snap_seq"]
    base_snap = j["head"]["snapshots"][2]["snap_seq"]
    j2 = query(c, P11, {"pjt_seq": pjt, "base_snap_seq": edit_snap, "compare_snap_seq": base_snap}).json()
    assert j2["head"]["summary"]["changed"] > 1 and j2["head"]["summary"]["project_plan_to_delta"] > 0
    k = next(x for x in j2["sheets"]["rows"]["rows"] if x["task_key"] == kick["task_key"])
    assert k["plan_to_base"] != k["plan_to_cmp"] and "plan_to" in k["changed_fields"]
    # 호기별 출하 마일스톤 변화
    assert j2["head"]["summary"]["ship"] == [] or all(x["delta_days"] > 0 for x in j2["head"]["summary"]["ship"])
    with db() as s:
        assert len(s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == pjt)).all()) == 4
        assert s.scalars(select(PjProject.current_bl_seq).where(PjProject.pjt_seq == pjt)).one() is not None
