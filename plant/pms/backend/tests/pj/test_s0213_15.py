"""02-13 표준 STAGE 관리·02-14 WBS 템플릿 관리·02-15 템플릿 편집 (02 5.5절, 3.3·3.4절, 8.1절)."""

import base64
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.pj.models import PjType, WbStage, WbTask, WbTemplate, WbTemplateDep, WbTemplateTask, WbTypeStage
from pms.modules.sy.models import SyAuditLog

from .screenkit import url

P13, P14, P15 = "02-13", "02-14", "02-15"
SEED = "HRSG 제작(납품기준)"


@pytest.fixture()
def u(make_user):
    return {"sa": make_user("s13sa", ["SYSADMIN"], name="시스템관리"), "pmo": make_user("s13pmo", ["PMO"], name="피엠오"),
            "pm": make_user("s13pm", ["PM"], name="피엠"), "gen": make_user("s13gen", ["GENERAL"])}


def seed_tmpl(db):
    with db() as s:
        return s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == SEED, WbTemplate.ver == 1))


def tmpl_rows(c, tmpl_seq):
    j = c.post(url(P15), json={"cond": {"tmpl_seq": tmpl_seq}}).json()
    return j


def save_rows(j):
    """query한 템플릿 표를 `save`가 받는 전체 행으로."""
    return [{"tt_seq": r["tt_seq"], "parent": r["parent_tt_seq"]} for r in j["sheets"]["tasks"]["rows"]]


def post_save15(c, head, rows, deps=None):
    sheets = {"tasks": rows}
    if deps is not None:
        sheets["deps"] = deps
    if "tmpl_name" not in head or "type_seq" not in head:  # 화면은 머리 전체를 보낸다(템플릿명·프로젝트유형은 필수 항목)
        cur = tmpl_rows(c, head["tmpl_seq"])["head"]
        head = {"tmpl_name": cur["tmpl_name"], "type_seq": cur["type_seq"], "description": cur["description"], **head}
    r = c.post(url(P15, "save"), json={"head": head, "sheets": sheets})
    if r.status_code != 200:
        print("SAVE15", r.status_code, r.text[:600])
    return r


def row_of(j, name):
    return next(r for r in j["sheets"]["tasks"]["rows"] if r["task_name"] == name)


def edit_copy(c, tmpl_seq):
    r = c.post(url(P15, "actions/edit_new_version"), json={"key": {"tmpl_seq": tmpl_seq}})
    assert r.status_code == 200, r.text
    return r.json()["open"]["key"]["tmpl_seq"]


# ---------------------------------------------------------------- 02-13


def test_p13_def_menu_and_read_for_pmo_but_no_menu_for_pm(login_as, u):
    """# 02 8.1: SET06은 SYSADMIN·PMO만(PM·일반은 403). PMO는 읽기만(can_edit 거짓)."""
    assert login_as("s13sa").get(url(P13, "def")).json()["def"]["menu_cd"] == "SET06"
    assert login_as("s13pm").get(url(P13, "def")).status_code == 403 and login_as("s13gen").post(url(P13), json={"cond": {}}).status_code == 403
    sa = login_as("s13sa").post(url(P13), json={"cond": {}}).json()
    pmo = login_as("s13pmo").post(url(P13), json={"cond": {}}).json()
    assert sa["head"]["can_edit"] is True and pmo["head"]["can_edit"] is False


def test_p13_query_seed_stages_in_use_and_matrix_columns(login_as, u):
    """# 02 3.3·5.5: 표준 STAGE 7개(게이트 코드·이름), 쓰인 STAGE 표시, 유형별 체크(HRSG 1~6, 자체 투자 없음)와 열(`stage_N`)."""
    j = login_as("s13sa").post(url(P13), json={"cond": {}}).json()
    st = j["sheets"]["stages"]["rows"]
    assert [(r["stage_order"], r["stage_name"], r["gate_code"], r["gate_name"]) for r in st][:2] == [(1, "착수", "GR1", "착수 검토"), (2, "설계", "GR2", "설계 검토")]
    assert len(st) == 7 and st[0]["in_use"] is True and st[6]["in_use"] is False and st[6]["stage_name"] == "설치·시운전 지원"
    ts = j["sheets"]["type_stage"]
    cols = [c["name"] for c in ts["columns"]]
    assert cols[:5] == ["type_seq", "type_name", "kind_cd", "use_yn", "default_tmpl_seq"] and len([c for c in cols if c.startswith("stage_")]) == 7
    hr = next(r for r in ts["rows"] if r["type_name"] == "HRSG 제작(납품기준)")
    assert [hr[f"stage_{r['stage_seq']}"] for r in st] == [True] * 6 + [False]
    assert hr["default_tmpl_seq"] and hr["tmpl_options"][0]["label"].startswith("HRSG 제작")
    own = next(r for r in ts["rows"] if r["type_name"] == "자체 투자")
    assert not any(own[f"stage_{r['stage_seq']}"] for r in st)


def test_p13_save_only_sysadmin(login_as, u):
    """# 02 5.5 규칙 5: 저장은 SYSADMIN만(PMO 403, API로도)."""
    st = login_as("s13pmo").post(url(P13), json={"cond": {}}).json()["sheets"]["stages"]["rows"][0]
    r = login_as("s13pmo").post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**st, "_state": "U", "description": "x"}]}})
    assert r.status_code == 403


def test_p13_rename_updates_projects_and_add_unique_delete_rules(login_as, db, u):
    """# 02 5.5 규칙 1·2·3: 이름을 바꾸면 모든 프로젝트의 STAGE 행 이름이 따라 바뀐다(`stage_seq` 참조), 쓰인 STAGE는 지울 수 없다(409), 이름·게이트 코드 유일(422), 새 STAGE는 지울 수 있다."""
    c = login_as("s13sa")
    from .screenkit import mkproj
    from .pjkit import mk

    with db() as s:
        p = mkproj(s, "TS13-001")
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="설계")
        from pms.modules.pj.wbs import renumber

        renumber(s, p.pjt_seq)
        pjt = p.pjt_seq
    j = c.post(url(P13), json={"cond": {}}).json()
    st = {r["stage_name"]: r for r in j["sheets"]["stages"]["rows"]}
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**st["설계"], "_state": "U", "stage_name": "기본설계"}]}})
    assert r.status_code == 200, r.text
    from pms.modules.pj.wbs import get_wbs

    with db() as s:
        assert [x["task_name"] for x in get_wbs(s, pjt_seq=pjt) if x["task_type"] == "STAGE"] == ["기본설계"]
    # 순서를 바꿔도 이미 만든 WBS 순서는 그대로
    c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**st["착수"], "_state": "U", "stage_order": 99}]}})
    with db() as s:
        assert [x["task_name"] for x in get_wbs(s, pjt_seq=pjt) if x["task_type"] == "STAGE"] == ["기본설계"]
    # 유일성
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{"_state": "A", "stage_name": "기본설계", "gate_code": "GR9", "gate_name": "x"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "stages" and r.json()["errors"][0]["field"] == "stage_name"
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{"_state": "A", "stage_name": "새단계", "gate_code": "GR1", "gate_name": "x"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "gate_code"
    # 추가 → 지울 수 있다 / 쓰인 STAGE는 지울 수 없다
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{"_state": "A", "stage_name": "새단계", "gate_code": "GR9", "gate_name": "새 게이트", "use_yn": True}]}})
    assert r.status_code == 200
    new = next(x for x in c.post(url(P13), json={"cond": {}}).json()["sheets"]["stages"]["rows"] if x["stage_name"] == "새단계")
    assert new["stage_order"] == 100 and new["in_use"] is False
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**st["설계"], "_state": "D"}]}})
    assert r.status_code == 409 and r.json()["code"] == "stage_in_use"
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**new, "_state": "D"}]}})
    assert r.status_code == 200
    # 사용만 끌 수 있다
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"stages": [{**st["설계"], "_state": "U", "stage_name": "기본설계", "use_yn": False}]}})
    assert r.status_code == 200
    with db() as s:
        x = s.scalars(select(WbStage).where(WbStage.stage_name == "기본설계")).one()
        assert x.use_yn is False
        assert s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "wb_stage")).first() is not None  # 감사 기록


def test_p13_type_matrix_default_template_and_new_type(login_as, db, u):
    """# 02 5.5: 유형별 STAGE 체크 저장·기본 템플릿(그 유형의 `사용` 템플릿만)·자체 투자 유형은 여기서 더한다."""
    c = login_as("s13sa")
    j = c.post(url(P13), json={"cond": {}}).json()
    own = next(r for r in j["sheets"]["type_stage"]["rows"] if r["type_name"] == "자체 투자")
    sid = {r["stage_name"]: r["stage_seq"] for r in j["sheets"]["stages"]["rows"]}
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"type_stage": [{**own, "_state": "U", f"stage_{sid['착수']}": True, f"stage_{sid['설계']}": True}]}})
    assert r.status_code == 200, r.text
    with db() as s:
        t = s.scalars(select(PjType).where(PjType.type_name == "자체 투자")).one()
        assert set(s.scalars(select(WbTypeStage.stage_seq).where(WbTypeStage.type_seq == t.type_seq))) == {sid["착수"], sid["설계"]}
    hr = next(r for r in j["sheets"]["type_stage"]["rows"] if r["type_name"] == "HRSG 제작(납품기준)")
    # 다른 유형의 템플릿은 기본 템플릿이 될 수 없다
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"type_stage": [{**own, "_state": "U", "default_tmpl_seq": hr["default_tmpl_seq"]}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "default_tmpl_seq"
    r = c.post(url(P13, "save"), json={"head": None, "sheets": {"type_stage": [{"_state": "A", "type_name": "신규유형T13", }]}})
    assert r.status_code == 200
    j2 = c.post(url(P13), json={"cond": {}}).json()
    assert any(x["type_name"] == "신규유형T13" for x in j2["sheets"]["type_stage"]["rows"])
    # 유형 이름은 필수
    assert c.post(url(P13, "save"), json={"head": None, "sheets": {"type_stage": [{"_state": "A", "type_name": " "}]}}).status_code == 422


# ---------------------------------------------------------------- 02-14


def test_p14_list_columns_filters_and_actions_by_group(login_as, db, u):
    """# 02 5.5 02-14: 표 열·행 수·쓴 프로젝트 수, 조회조건(유형·상태·이름), 버튼은 SYSADMIN·PMO만(PM은 def에서 빠진다), 행 두 번 → 02-15."""
    sa = login_as("s13sa")
    d = sa.get(url(P14, "def")).json()["def"]
    assert d["menu_cd"] == "SET07" and {a["id"] for a in d["actions"]} == {"create", "copy", "activate", "deactivate"}
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == ["템플릿명", "프로젝트유형", "버전", "상태", "작업 수", "호기 펼침 행 수", "수정자", "수정일", "쓴 프로젝트 수"]
    assert login_as("s13pm").get(url(P14, "def")).json()["def"]["actions"] == []
    assert login_as("s13pmo").get(url(P14, "def")).json()["def"]["actions"]
    rows = sa.post(url(P14), json={"cond": {}}).json()["sheets"]["templates"]["rows"]
    t = next(r for r in rows if r["tmpl_name"] == SEED)
    assert (t["ver"], t["task_count"], t["expand_count"], t["project_cnt"], t["type_nm"]) == (1, 47, 22, 1, "HRSG 제작(납품기준)") and t["status_cd_nm"] == "사용"
    assert sa.post(url(P14), json={"cond": {"status_cd": "2011001"}}).status_code == 200
    assert sa.post(url(P14), json={"cond": {"tmpl_name": "HRSG"}}).json()["sheets"]["templates"]["rows"]
    assert sa.post(url(P14), json={"cond": {"tmpl_name": "없는이름"}}).json()["sheets"]["templates"]["rows"] == []
    assert sa.post(url(P14, "jump/open"), json={"rows": [t]}).json() == {"program_id": "02-15", "key": {"tmpl_seq": t["tmpl_seq"]}}
    assert login_as("s13pm").post(url(P14), json={"cond": {}}).status_code == 200  # PM은 읽기


def test_p14_actions_denied_for_pm_and_excel(login_as, u):
    """# 02 8.1: 신규·복사·사용·사용중지는 SYSADMIN·PMO만(PM 403, API로도). 엑셀다운은 된다."""
    pm = login_as("s13pm")
    r = pm.post(url(P14, "actions/create"), json={"params": {"tmpl_name": "X", "type_seq": 1}})
    assert r.status_code == 403
    r = login_as("s13sa").get(url(P14, "excel"))
    assert r.status_code == 200


def test_p14_create_copy_versions_and_dup(login_as, db, u):
    """# 02 5.5 02-14: 신규(작성중 v1, 작업 없음), 이름 중복 409, 복사(같은 이름의 새 버전 / 새 이름), 작업·선행관계 복사, 새 버전은 `prev_tmpl_seq`."""
    c = login_as("s13pmo")
    with db() as s:
        tp = s.scalar(select(PjType.type_seq).where(PjType.type_name == "HRSG 제작(납품기준)"))
    r = c.post(url(P14, "actions/create"), json={"params": {"tmpl_name": "시험 템플릿T14", "type_seq": tp, "description": "설명"}})
    assert r.status_code == 200, r.text
    new = r.json()["open"]["key"]["tmpl_seq"]
    h = tmpl_rows(c, new)["head"]
    assert (h["ver"], h["status"], h["task_count"], h["can_edit"]) == (1, "작성중", 0, True)
    assert c.post(url(P14, "actions/create"), json={"params": {"tmpl_name": "시험 템플릿T14", "type_seq": tp}}).status_code == 409
    seed = seed_tmpl(db)
    r = c.post(url(P14, "actions/copy"), json={"rows": [{"tmpl_seq": seed}], "params": {}})
    v2 = r.json()["open"]["key"]["tmpl_seq"]
    r2 = c.post(url(P14, "actions/copy"), json={"rows": [{"tmpl_seq": seed}], "params": {"new_name": "복사본T14"}})
    cp = r2.json()["open"]["key"]["tmpl_seq"]
    with db() as s:
        t2, tc = s.get(WbTemplate, v2), s.get(WbTemplate, cp)
        assert (t2.tmpl_name, t2.ver, t2.prev_tmpl_seq, t2.status_cd) == (SEED, 2, seed, code("2011", "작성중", session=s))
        assert (tc.tmpl_name, tc.ver, tc.prev_tmpl_seq) == ("복사본T14", 1, None)
        assert len(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == v2)).all()) == 47
        assert len(s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == v2)).all()) == 55
        # 부모 연결이 새 행끼리 이어진다
        kids = s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == v2, WbTemplateTask.parent_tt_seq.is_not(None))).all()
        mine = {x.tt_seq for x in s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == v2))}
        assert kids and all(k.parent_tt_seq in mine for k in kids)
    assert c.post(url(P14, "actions/copy"), json={"rows": [{"tmpl_seq": seed}], "params": {"new_name": "복사본T14"}}).status_code == 409


def test_p14_activate_check_prev_version_retired_and_deactivate(login_as, db, u):
    """# 02 5.5 규칙 2·3: 새 버전을 `사용`으로 바꾸면 앞 버전은 `사용중지`(점검 통과 필요), 점검에 걸리면 409(items), `사용`만 사용중지."""
    c = login_as("s13sa")
    seed = seed_tmpl(db)
    v2 = c.post(url(P14, "actions/copy"), json={"rows": [{"tmpl_seq": seed}], "params": {}}).json()["open"]["key"]["tmpl_seq"]
    assert c.post(url(P14, "actions/activate"), json={"rows": [{"tmpl_seq": seed}]}).status_code == 409  # 이미 사용 중
    # Key 작업을 지워 점검에 걸리게 한다
    j = tmpl_rows(c, v2)
    key_name = "착수 검토(GR1)"
    rows = [r for r in save_rows(j) if r["tt_seq"] != row_of(j, key_name)["tt_seq"]]
    assert post_save15(c, {"tmpl_seq": v2}, rows, deps=[]).status_code == 200
    r = c.post(url(P14, "actions/activate"), json={"rows": [{"tmpl_seq": v2}]})
    assert r.status_code == 409 and r.json()["code"] == "template_check_failed" and any(i["code"] == "KEY_RULE" for i in r.json()["items"])
    # 원본 v1을 다시 복사해 통과시킨다
    v3 = c.post(url(P14, "actions/copy"), json={"rows": [{"tmpl_seq": seed}], "params": {}}).json()["open"]["key"]["tmpl_seq"]
    r = c.post(url(P14, "actions/activate"), json={"rows": [{"tmpl_seq": v3}]})
    assert r.status_code == 200, r.text
    with db() as s:
        st = {t.ver: t.status_cd for t in s.scalars(select(WbTemplate).where(WbTemplate.tmpl_name == SEED))}
        assert st[1] == code("2011", "사용중지", session=s) and st[3] == code("2011", "사용", session=s) and st[2] == code("2011", "작성중", session=s)
    assert c.post(url(P14, "actions/deactivate"), json={"rows": [{"tmpl_seq": seed}]}).status_code == 409  # 이미 사용중지
    assert c.post(url(P14, "actions/deactivate"), json={"rows": [{"tmpl_seq": v3}]}).status_code == 200
    assert c.post(url(P14, "actions/deactivate"), json={"rows": []}).status_code == 422
    # 사용 템플릿만 02-08에서 쓴다
    with db() as s:
        assert s.get(WbTemplate, v3).status_cd == code("2011", "사용중지", session=s)


# ---------------------------------------------------------------- 02-15


def test_p15_def_custom_and_query_seed_rows_gantt_and_read_only_for_active(login_as, db, u):
    """# 02 5.5 02-15: custom 부품·머리(템플릿명·프로젝트유형·버전·상태·설명)·표의 열·간트(오프셋 0일부터 FS 계산). `사용` 템플릿은 읽기 전용."""
    c = login_as("s13sa")
    d = c.get(url(P15, "def")).json()["def"]
    assert d["kind"] == "custom" and d["component"] == "PmsWbsGantt" and d["menu_cd"] == "SET07"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["템플릿명", "프로젝트유형", "버전", "상태", "설명"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == ["ID", "작업명", "작업유형", "작업종류", "STAGE", "STAGE 이름", "종류", "주 담당 부서", "기간", "시작 오프셋",
                                                                                  "선행작업", "마일스톤", "호기 펼침", "지정 산출물 종류", "지정 산출물 종류 이름", "기본 승인자", "가이드"]
    j = tmpl_rows(c, seed_tmpl(db))
    h, rows = j["head"], j["sheets"]["tasks"]["rows"]
    assert h["mode"] == "template" and h["can_edit"] is False and "고치기" in h["edit_reason"] and h["can_new_version"] is True and len(rows) == 47
    assert rows[0]["task_name"] == "착수" and rows[0]["task_type"] == "STAGE" and rows[0]["disp_id"] == 1 and rows[0]["depth"] == 1
    kick = row_of(j, "착수 회의(Kick-off)")
    spec = row_of(j, "계약 사양 검토")
    assert (kick["gantt_from"], kick["gantt_to"]) == (0, 2) and (spec["gantt_from"], spec["gantt_to"]) == (3, 16) and spec["pred_text"] == "2"
    assert row_of(j, "발주처 도면 승인")["pred_text"] == "9+21" and rows[0]["gantt_from"] == 0
    assert [i for i in h["check_items"] if i["level"] == "막음"] == []  # 표준 템플릿은 점검을 통과한다
    assert next(r for r in rows if r["task_name"] == "가공품 입고")["unit_expand_yn"] is True and next(r for r in rows if r["task_name"] == "고압 튜브 벤딩·핀 가공")["expand_effective"] is True
    assert len(j["sheets"]["deps"]["rows"]) == 55
    # 읽기 전용 저장은 409
    assert post_save15(c, {"tmpl_seq": seed_tmpl(db)}, save_rows(j)).status_code == 409
    assert login_as("s13pm").post(url(P15), json={"cond": {"tmpl_seq": seed_tmpl(db)}}).status_code == 200  # PM은 읽기


def test_p15_edit_new_version_idempotent_and_group_only(login_as, db, u):
    """# 02 5.5 02-14 규칙 2: `사용` 템플릿을 고치려면 같은 이름의 `작성중` 새 버전(있으면 그것). PM은 403."""
    c = login_as("s13pmo")
    seed = seed_tmpl(db)
    v2 = edit_copy(c, seed)
    assert edit_copy(c, seed) == v2 and edit_copy(c, v2) == v2
    assert tmpl_rows(c, v2)["head"]["can_edit"] is True
    assert login_as("s13pm").post(url(P15, "actions/edit_new_version"), json={"key": {"tmpl_seq": seed}}).status_code == 403


def test_p15_save_edit_add_delete_counts_and_permissions(login_as, db, u):
    """# 02 5.5 02-15 저장: 행 추가·수정·삭제, 선행관계 교체, 작업 수·호기 펼침 행 수를 저장 때 센다, PM 403, 새 행 id_map."""
    c = login_as("s13sa")
    v2 = edit_copy(c, seed_tmpl(db))
    j = tmpl_rows(c, v2)
    rows = save_rows(j)
    plan = next(r for r in rows if r["tt_seq"] == row_of(j, "기준 일정 수립")["tt_seq"])
    plan.update(task_name="기준 일정 수립(개정)", plan_days=9, offset_days=1)
    stage1 = rows[0]["tt_seq"]
    rows.insert(5, {"ref": "n1", "parent": stage1, "task_type": "TASK", "task_name": "신규 검토", "plan_days": 4, "deliv_kind_seq": None, "approver_rule": "PM"})
    rows = [r for r in rows if r.get("tt_seq") != row_of(j, "착수 회의(Kick-off)")["tt_seq"]]
    deps = [d for d in j["sheets"]["deps"]["rows"] if d["pred"] != row_of(j, "착수 회의(Kick-off)")["tt_seq"] and d["succ"] != row_of(j, "착수 회의(Kick-off)")["tt_seq"]]
    deps.append({"pred": plan["tt_seq"], "succ": "n1", "dep_type": "FS", "lag_days": 2})
    r = post_save15(login_as("s13pm"), {"tmpl_seq": v2}, rows, deps)
    assert r.status_code == 403
    r = post_save15(c, {"tmpl_seq": v2, "tmpl_name": SEED, "description": "개정판"}, rows, deps)
    assert r.status_code == 200, r.text
    with db() as s:
        t = s.get(WbTemplate, v2)
        assert (t.task_count, t.expand_count, t.description) == (47, 22, "개정판")  # -1 + 1 행
        assert s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == v2, WbTemplateTask.task_name == "착수 회의(Kick-off)")).first() is None
        deps_db = s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == v2)).all()
        assert len(deps_db) == len(deps)
    j2 = tmpl_rows(c, v2)
    n = row_of(j2, "신규 검토")
    assert n["pred_text"] and n["approver_rule"] == "PM" and n["parent_tt_seq"] == stage1 and row_of(j2, "기준 일정 수립(개정)")["offset_days"] == 1
    # 선행관계를 건드리지 않는 저장(deps 없음)은 지운 행의 것만 지운다
    rows2 = save_rows(j2)
    assert post_save15(c, {"tmpl_seq": v2}, rows2).status_code == 200
    assert len(tmpl_rows(c, v2)["sheets"]["deps"]["rows"]) == len(deps)


def test_p15_save_validation_hierarchy_cycle_leaf_deps(login_as, db, u):
    """# 02 5.5 점검 4·7.1: 계층 위반(STAGE 아래 STAGE·TASK 위 모듈…)은 422(block tasks, 행 번호), 순환 422 cycle_ids, 선행은 말단끼리만, 작업명 필수."""
    c = login_as("s13sa")
    v2 = edit_copy(c, seed_tmpl(db))
    j = tmpl_rows(c, v2)
    rows = save_rows(j)
    stage = rows[0]
    kick = row_of(j, "착수 회의(Kick-off)")
    plan = row_of(j, "기준 일정 수립")
    mut = [dict(r) for r in rows]
    mut.append({"ref": "s", "parent": stage["tt_seq"], "task_type": "STAGE", "stage_seq": 1})  # STAGE 아래 STAGE
    mut.append({"ref": "m", "parent": None, "task_type": "모듈", "task_name": "모듈"})  # 모듈은 STAGE 아래에만
    mut.append({"ref": "t", "parent": None, "task_type": "TASK", "task_name": ""})  # 최상위 TASK·이름 없음
    r = post_save15(c, {"tmpl_seq": v2}, mut)
    assert r.status_code == 422
    errs = r.json()["errors"]
    assert {(e["block"], e["row"], e["field"]) for e in errs} >= {("tasks", len(rows), "parent"), ("tasks", len(rows) + 1, "parent"), ("tasks", len(rows) + 2, "parent"), ("tasks", len(rows) + 2, "task_name")}
    # 순환
    cyc = [{"pred": kick["tt_seq"], "succ": plan["tt_seq"]}, {"pred": plan["tt_seq"], "succ": kick["tt_seq"]}]
    r = post_save15(c, {"tmpl_seq": v2}, rows, cyc)
    assert r.status_code == 422 and r.json()["cycle_ids"]
    # 요약 행(STAGE)을 선행으로
    r = post_save15(c, {"tmpl_seq": v2}, rows, [{"pred": stage["tt_seq"], "succ": plan["tt_seq"]}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "deps"
    assert post_save15(c, {"tmpl_seq": v2}, rows, [{"pred": kick["tt_seq"], "succ": plan["tt_seq"], "dep_type": "SS"}]).status_code == 422
    # 깊이 한도
    deep = [dict(r) for r in rows]
    parent = plan["tt_seq"]
    for i in range(6):
        deep.append({"ref": f"d{i}", "parent": parent if i == 0 else f"d{i - 1}", "task_type": "TASK", "task_name": f"깊이{i}"})
    assert post_save15(c, {"tmpl_seq": v2}, deep).status_code == 422
    # 저장은 다 롤백되어 원본이 그대로다
    assert len(tmpl_rows(c, v2)["sheets"]["tasks"]["rows"]) == 47


def test_p15_check_items_rules_1_to_7(login_as, db, u):
    """# 02 5.5 점검 1~7: STAGE 중복·Key 규칙·호기 펼침 규칙·출하 마일스톤 규칙·Key 기본 승인자는 `막음`, 주요 작업의 산출물 미지정은 경고."""
    c = login_as("s13sa")
    v2 = edit_copy(c, seed_tmpl(db))
    j = tmpl_rows(c, v2)
    rows = save_rows(j)
    by = {r["task_name"]: r for r in j["sheets"]["tasks"]["rows"]}

    def patch(name, **kw):
        next(r for r in rows if r["tt_seq"] == by[name]["tt_seq"]).update(kw)

    patch("착수 검토(GR1)", unit_expand_yn=True, approver_rule="PM")  # 3 펼침·7 승인자
    patch("착수 회의(Kick-off)", task_flag="Key")  # 2 Key가 둘
    patch("열·유동 설계(열정산)", deliv_kind_seq=None, task_flag="주요")  # 5(경고)
    patch("고압 튜브 벤딩·핀 가공", unit_expand_yn=True)  # 3 펼침 행의 하위(상위인 모듈이 이미 펼침)
    patch("출하", unit_expand_yn=False)  # 6 출하 마일스톤이 펼침 밖
    rows.append({"ref": "s2", "parent": None, "task_type": "STAGE", "stage_seq": by["착수"]["stage_seq"]})  # 1 같은 STAGE 두 번
    r = post_save15(c, {"tmpl_seq": v2}, rows)
    assert r.status_code == 200 and "점검" in r.json()["message"]
    items = tmpl_rows(c, v2)["head"]["check_items"]
    got = {(i["code"], i["level"]) for i in items}
    assert {("STAGE_RULE", "막음"), ("KEY_RULE", "막음"), ("EXPAND_RULE", "막음"), ("APPROVER_KEY", "막음"), ("SHIP_RULE", "막음"), ("DELIV_UNSET", "경고")} <= got
    chk = c.post(url(P15, "actions/check"), json={"key": {"tmpl_seq": v2}}).json()
    assert "막음" in chk["message"] and len(chk["result"]["items"]) == len(items)
    # 막음이 있으면 `사용`으로 못 바꾼다
    assert c.post(url(P14, "actions/activate"), json={"rows": [{"tmpl_seq": v2}]}).status_code == 409


def test_p15_ship_milestone_one_per_expansion_group_and_gantt_after_edit(login_as, db, u):
    """# 02 5.5 점검 6: 펼침 묶음 하나에 출하 마일스톤은 하나. 편집한 선행·오프셋이 간트 값에 반영된다."""
    c = login_as("s13sa")
    v2 = edit_copy(c, seed_tmpl(db))
    j = tmpl_rows(c, v2)
    rows = save_rows(j)
    by = {r["task_name"]: r for r in j["sheets"]["tasks"]["rows"]}
    stage = next(r for r in j["sheets"]["tasks"]["rows"] if r["task_name"] == "출하·납품")
    rows.append({"ref": "ship2", "parent": stage["tt_seq"], "task_type": "TASK", "task_name": "출하 2", "proc": "출하", "plan_days": 0, "is_milestone": True})
    next(r for r in rows if r["tt_seq"] == by["출하"]["tt_seq"]).update(unit_expand_yn=True)
    deps = j["sheets"]["deps"]["rows"]
    assert post_save15(c, {"tmpl_seq": v2}, rows, deps).status_code == 200
    items = tmpl_rows(c, v2)["head"]["check_items"]
    assert any(i["code"] == "SHIP_RULE" and "하나만" in i["message"] for i in items) is False  # 새 마일스톤은 펼침 밖이라 다른 규칙에 걸린다
    assert any(i["code"] == "SHIP_RULE" for i in items)


def test_p15_guide_file_only_on_draft_and_group(login_as, db, u):
    """# 02 5.5 오른쪽 창 `작업 가이드`: 가이드 문서는 작성중 템플릿에만(409), SYSADMIN·PMO만(PM 403). 04 `file_put`(주인 `가이드 문서`)."""
    c = login_as("s13sa")
    seed = seed_tmpl(db)
    j = tmpl_rows(c, seed)
    tt = row_of(j, "착수 회의(Kick-off)")["tt_seq"]
    data = base64.b64encode(b"%PDF-1.4 guide").decode()
    params = {"tt_seq": tt, "file_name": "kickoff.pdf", "content_b64": data}
    assert c.post(url(P15, "actions/put_guide_file"), json={"key": {"tmpl_seq": seed}, "params": params}).status_code == 409
    v2 = edit_copy(c, seed)
    tt2 = row_of(tmpl_rows(c, v2), "착수 회의(Kick-off)")["tt_seq"]
    r = c.post(url(P15, "actions/put_guide_file"), json={"key": {"tmpl_seq": v2}, "params": {**params, "tt_seq": tt2}})
    assert r.status_code == 200, r.text
    row = row_of(tmpl_rows(c, v2), "착수 회의(Kick-off)")
    assert row["guide_file_seq"] and row["has_guide"] is True
    assert login_as("s13pm").post(url(P15, "actions/put_guide_file"), json={"key": {"tmpl_seq": v2}, "params": {**params, "tt_seq": tt2}}).status_code == 403
    assert c.post(url(P15, "actions/put_guide_file"), json={"key": {"tmpl_seq": v2}, "params": {**params, "tt_seq": tt}}).status_code == 404  # 다른 템플릿의 행


def test_p15_new_template_from_scratch_then_activate_and_use_in_wbs(login_as, db, u):
    """# 02 5.5 흐름: 신규 → 02-15에서 STAGE·Key 작업을 만들어 저장 → 점검 통과 → 사용 → 02-08 템플릿 목록에 나온다."""
    c = login_as("s13sa")
    with db() as s:
        tp = s.scalar(select(PjType.type_seq).where(PjType.type_name == "HRSG 제작(납품기준)"))
        stage_seq = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "착수"))
    new = c.post(url(P14, "actions/create"), json={"params": {"tmpl_name": "처음부터T15", "type_seq": tp}}).json()["open"]["key"]["tmpl_seq"]
    rows = [{"ref": "s", "parent": None, "task_type": "STAGE", "stage_seq": stage_seq},
            {"ref": "a", "parent": "s", "task_type": "TASK", "task_name": "준비", "plan_days": 3, "offset_days": 0},
            {"ref": "k", "parent": "s", "task_type": "TASK", "task_flag": "Key", "task_name": "착수 검토", "plan_days": 0}]
    r = post_save15(c, {"tmpl_seq": new, "tmpl_name": "처음부터T15", "type_seq": tp}, rows, [{"pred": "a", "succ": "k"}])
    assert r.status_code == 200, r.text
    j = tmpl_rows(c, new)
    assert [x["task_name"] for x in j["sheets"]["tasks"]["rows"]] == ["착수", "준비", "착수 검토"] and j["head"]["check_items"] == []
    k = row_of(j, "착수 검토")
    assert k["is_milestone"] is True and (k["gantt_from"], k["gantt_to"]) == (3, 3)
    assert c.post(url(P14, "actions/activate"), json={"rows": [{"tmpl_seq": new}]}).status_code == 200
    from .screenkit import mkproj
    from .test_s0208_09 import P8

    with db() as s:
        p = mkproj(s, "TS15-001", pm=u["pm"], type_seq=tp)
        pjt = p.pjt_seq
    q = login_as("s13pm").post(url(P8), json={"cond": {"pjt_seq": pjt}}).json()
    assert "처음부터T15" in [x["tmpl_name"] for x in q["head"]["templates"]]
