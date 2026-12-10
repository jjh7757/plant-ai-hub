"""01 6절(데이터 모델) 뼈대 시험: 테이블 69개, 만들기, health, 주요 키·고유."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from plant_common.db import Database

from mes.db import Base, load_models

# 6.10절 목록 그대로
TABLES = {
    "sy": [
        "sy_user", "sy_pw_history", "sy_login_policy", "sy_session", "sy_user_group", "sy_user_group_member",
        "sy_proc_menu", "sy_proc_menu_item", "sy_program", "sy_group_menu_auth", "sy_prog_except", "sy_func",
        "sy_group_func_auth",  # 사용자·권한 13
        "sy_data_auth",  # 데이터 권한 1
        "sy_pop_terminal", "sy_worker_pin", "sy_pop_session",  # POP 3
        "sy_code_major", "sy_code", "sy_ext_key_rule", "sy_ext_key_seq", "sy_env",  # 코드·채번·설정 5
        "sy_job", "sy_job_run",  # 예약 2
        "sy_attach_group", "sy_attach_file",  # 첨부 2
        "sy_login_log", "sy_pop_login_log", "sy_prog_use_log", "sy_account_change_log", "sy_auth_change_log",
        "sy_data_change_log", "sy_doc_view_log",  # 기록 7
    ],
    "nt": ["nt_rule", "nt_item", "nt_mail", "nt_user_pref"],
    "if": ["if_account", "if_outbox", "if_log", "if_key_state"],
    "md": [
        "md_plant", "md_dept", "md_worker", "md_cust", "md_item", "md_wh", "md_proc", "md_routing", "md_routing_step",
        "md_item_routing", "md_workcenter", "md_item_proc_wc", "md_bom", "md_insp_item", "md_proc_insp_item",
        "md_defect_type", "md_defect_cause",  # 수신본 17
        "md_crew", "md_crew_member", "md_shift", "md_crew_shift", "md_plant_calendar", "md_std_doc", "md_std_doc_rev",
        "md_std_doc_scope", "md_drawing", "md_drawing_rev", "md_drawing_item",  # MES 고유 11
    ],
}
ALL_TABLES = [t for names in TABLES.values() for t in names]


def _table(name: str):
    load_models()
    return Base.metadata.tables[name]


def _pk(name: str) -> list[str]:
    return [c.name for c in _table(name).primary_key.columns]


def _unique_sets(name: str) -> list[set[str]]:
    t = _table(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if con.__class__.__name__ == "UniqueConstraint"]
    sets += [{col.name} for col in t.columns if col.unique]  # 칸 하나짜리 unique=True
    return sets


def test_table_counts_match_design():  # 01 6.10
    assert [len(TABLES[k]) for k in ("sy", "nt", "if", "md")] == [33, 4, 4, 28]
    assert len(ALL_TABLES) == len(set(ALL_TABLES)) == 69


def _ours(names) -> set[str]:
    """01 소유 접두어(sy_, nt_, if_, md_)의 테이블만. 02~06 테이블은 각 문서 테스트가 본다."""
    return {n for n in names if n.split("_", 1)[0] in ("sy", "nt", "if", "md")}


def test_all_69_tables_registered_by_name():  # 01 6.10
    load_models()
    assert _ours(Base.metadata.tables) == set(ALL_TABLES)


def test_create_all_on_memory_sqlite():  # 01 6
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert _ours(inspect(db.engine).get_table_names()) == set(ALL_TABLES)
    db.dispose()


def test_health(client):  # 개요 5.7
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_common_columns_on_every_table():  # 01 6.0
    for name in ALL_TABLES:
        cols = set(_table(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name  # MES는 법인 하나(개요 5.3)


def test_received_tables_have_erp_columns():  # 01 6.0
    for name in TABLES["md"][:17]:
        assert {"erp_changed_at", "if_request_id", "erp_deleted"} <= set(_table(name).columns.keys()), name


def test_primary_keys():  # 01 6.2~6.9
    assert _pk("sy_user") == ["user_seq"]
    assert _pk("sy_session") == ["session_hash"]
    assert _pk("sy_user_group_member") == ["group_seq", "worker_seq"]
    assert _pk("sy_group_menu_auth") == ["group_seq", "proc_menu_seq"]
    assert _pk("sy_worker_pin") == ["worker_seq"]
    assert _pk("sy_ext_key_seq") == ["rule_seq", "stem", "unit_key"]
    assert _pk("sy_attach_file") == ["attach_group_seq", "serl"]
    assert _pk("md_proc_insp_item") == ["proc_seq", "insp_item_seq", "insp_party"]  # 6.6: 검사주체가 키에 든다
    assert _pk("md_crew_member") == ["crew_seq", "worker_seq", "from_date"]
    assert _pk("md_plant_calendar") == ["plant_seq", "cal_date"]
    assert _pk("if_key_state") == ["if_no", "if_key"]
    assert _pk("nt_user_pref") == ["user_seq", "rule_seq"]


def test_unique_constraints():  # 01 6.2~6.7
    assert {"user_id"} in _unique_sets("sy_user")
    assert {"group_cd"} in _unique_sets("sy_user_group")
    assert {"func_cd"} in _unique_sets("sy_func")
    assert {"program_id"} in _unique_sets("sy_program")
    assert {"rule_cd"} in _unique_sets("sy_ext_key_rule")
    assert {"env_key"} in _unique_sets("sy_env")
    assert {"task_name"} in _unique_sets("sy_job")
    assert {"account_id"} in _unique_sets("if_account")
    assert {"emp_no"} in _unique_sets("md_worker")
    assert {"plant_seq", "crew_cd"} in _unique_sets("md_crew")
    assert {"routing_cd", "routing_rev"} in _unique_sets("md_routing")
    assert {"plant_seq", "shift_kind", "valid_from"} in _unique_sets("md_shift")
    assert {"doc_seq", "rev_no"} in _unique_sets("md_std_doc_rev")
    assert {"program_seq", "group_seq", "worker_seq"} in _unique_sets("sy_prog_except")


def test_user_id_is_unique_in_db(app, db):  # 01 6.2
    from plant_common import clock
    from mes.modules.sy.models import SyUser

    def make(uid: str) -> SyUser:
        return SyUser(user_id=uid, user_status="1501001", pw_hash="x", pw_type="1535002", pw_changed_at=clock.now())

    with db() as s:
        s.add(make("dup-test"))
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(make("dup-test"))


def test_if_key_state_composite_key_in_db(app, db):  # 01 6.9
    from plant_common import clock
    from mes.modules.ifm.models import IfKeyState

    with db() as s:
        s.add(IfKeyState(if_no="IF-MES-03", if_key="K1", last_sent_seq=1, updated_at=clock.now()))
        s.add(IfKeyState(if_no="IF-MES-03", if_key="K2", last_sent_seq=1, updated_at=clock.now()))  # 다른 키는 된다
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(IfKeyState(if_no="IF-MES-03", if_key="K1", last_sent_seq=2, updated_at=clock.now()))


def test_proc_insp_item_allows_two_parties_on_same_item(app, db):  # 01 6.6
    from mes.modules.md.models import MdProcInspItem

    with db() as s:
        for party in ("6032001", "6032002"):
            s.add(MdProcInspItem(proc_seq=1, insp_item_seq=1, insp_party=party, sort_no=1, is_required=False))
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(MdProcInspItem(proc_seq=1, insp_item_seq=1, insp_party="6032001", sort_no=2, is_required=False))


def test_change_log_marked_tables():  # 01 7.15
    load_models()
    from mes.modules.md import models as md
    from mes.modules.nt import models as nt
    from mes.modules.sy import models as sy

    for cls in (sy.SyEnv, sy.SyExtKeyRule, sy.SyCodeMajor, sy.SyCode, sy.SyJob, md.MdCrew, md.MdCrewMember, md.MdShift,
                md.MdCrewShift, md.MdPlantCalendar, md.MdStdDoc, md.MdStdDocRev, md.MdDrawing, md.MdDrawingRev,
                nt.NtRule):
        assert getattr(cls, "__change_log__", False), cls.__name__
