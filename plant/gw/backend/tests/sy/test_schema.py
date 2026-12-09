"""01 6절(데이터 모델) 뼈대 시험: 테이블 46개, 만들기, health, 주요 키·고유, 공통 칸, 수신본 칸."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from plant_common.db import Database

from gw.db import Base, load_models

# 6.10절 목록 그대로
TABLES = {
    "sy": [
        "sy_user", "sy_pw_history", "sy_pw_setup_token", "sy_mfa_challenge", "sy_login_policy", "sy_session",  # 사용자·로그인 6
        "sy_user_group", "sy_user_group_member", "sy_proc_menu", "sy_program", "sy_group_menu_auth", "sy_prog_except",
        "sy_func", "sy_group_func_auth", "sy_grade_clearance",  # 권한 9
        "sy_code_major", "sy_code", "sy_ext_key_rule", "sy_ext_key_seq", "sy_env",  # 코드·채번·설정 5
        "sy_shortcut", "sy_user_shortcut",  # 바로가기 2
        "sy_job", "sy_job_run",  # 예약 2
        "sy_attach_group", "sy_attach_file", "sy_attach_view_log",  # 첨부 3
        "sy_login_log", "sy_prog_use_log", "sy_account_change_log", "sy_auth_change_log", "sy_data_change_log",
        "sy_retention",  # 기록·보관 6
    ],
    "og": ["og_biz_unit", "og_dept", "og_emp"],
    "nt": ["nt_rule", "nt_rule_role", "nt_item", "nt_mail", "nt_user_pref"],
    "if": ["if_account", "if_key_history", "if_outbox", "if_log", "if_key_state"],
}
ALL_TABLES = [t for names in TABLES.values() for t in names]


def _table(name: str):
    load_models()
    return Base.metadata.tables[name]


def _pk(name: str) -> list[str]:
    return [c.name for c in _table(name).primary_key.columns]


def _unique_sets(name: str) -> list[set[str]]:
    """유일 제약, 칸 하나짜리 `unique=True`, 유일 색인(필터 색인 포함)을 모두 칸 집합으로."""
    t = _table(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if con.__class__.__name__ == "UniqueConstraint"]
    sets += [{col.name} for col in t.columns if col.unique]
    sets += [{c.name for c in ix.columns} for ix in t.indexes if ix.unique]
    return sets


def _col(name: str, col: str):
    return _table(name).columns[col]


def test_table_counts_match_design():  # 01 6.10
    assert [len(TABLES[k]) for k in ("sy", "og", "nt", "if")] == [33, 3, 5, 5]
    assert len(ALL_TABLES) == len(set(ALL_TABLES)) == 46


def test_all_46_tables_registered_by_name():  # 01 6.10
    load_models()
    ours = {n for n in Base.metadata.tables if n.split("_", 1)[0] in ("sy", "og", "nt", "if")}
    assert ours == set(ALL_TABLES)
    assert "sy_user_widget" not in Base.metadata.tables  # 01-27 위젯설정은 2차


def test_create_all_on_memory_sqlite():  # 01 6
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert set(inspect(db.engine).get_table_names()) >= set(ALL_TABLES)
    db.dispose()


def test_health(client):  # 개요 5.7
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_common_columns_on_every_table():  # 01 6.0
    for name in ALL_TABLES:
        cols = set(_table(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name  # 그룹웨어는 법인 하나(개요 5.3)


def test_received_tables_have_erp_columns():  # 01 6.0
    for name in TABLES["og"]:
        cols = _table(name).columns
        assert {"erp_changed_at", "if_request_id", "erp_deleted"} <= set(cols.keys()), name
        assert cols["if_request_id"].type.length == 36
    assert "erp_changed_at" not in _table("sy_user").columns  # 수신본(og_*)만


def test_primary_keys():  # 01 6.2~6.9
    assert _pk("sy_user") == ["user_seq"]
    assert _pk("sy_pw_history") == ["user_seq", "serl"]
    assert _pk("sy_pw_setup_token") == ["token_hash"]
    assert _pk("sy_session") == ["session_hash"]
    assert _pk("sy_user_group_member") == ["group_seq", "user_seq"]
    assert _pk("sy_group_menu_auth") == ["group_seq", "proc_menu_seq"]
    assert _pk("sy_group_func_auth") == ["group_seq", "func_seq"]
    assert _pk("sy_user_shortcut") == ["user_seq", "shortcut_seq"]
    assert _pk("sy_code_major") == ["major_cd"]
    assert _pk("sy_code") == ["code_cd"]
    assert _pk("sy_ext_key_seq") == ["rule_seq", "stem"]  # MES와 달리 unit_key가 없다
    assert _pk("sy_attach_file") == ["attach_group_seq", "serl"]
    assert _pk("nt_rule_role") == ["rule_seq", "role_cd"]
    assert _pk("nt_user_pref") == ["user_seq", "rule_seq"]
    assert _pk("if_key_state") == ["if_no", "if_key"]
    assert _pk("og_emp") == ["emp_seq"]
    assert _pk("if_outbox") == ["outbox_seq"]


def test_unique_constraints():  # 01 6.2~6.9
    assert {"user_id"} in _unique_sets("sy_user")
    assert {"emp_seq"} in _unique_sets("sy_user")
    assert {"group_cd"} in _unique_sets("sy_user_group")
    assert {"proc_menu_cd"} in _unique_sets("sy_proc_menu")
    assert {"program_id"} in _unique_sets("sy_program")
    assert {"func_cd"} in _unique_sets("sy_func")
    assert {"program_seq", "group_seq", "user_seq"} in _unique_sets("sy_prog_except")
    assert {"rule_cd"} in _unique_sets("sy_ext_key_rule")
    assert {"env_key"} in _unique_sets("sy_env")
    assert {"task_name"} in _unique_sets("sy_job")
    assert {"target_cd"} in _unique_sets("sy_retention")
    assert {"rule_cd"} in _unique_sets("nt_rule")
    assert {"rule_seq", "recipient_user_seq", "dedup_key", "base_date", "remind_round"} in _unique_sets("nt_item")
    assert {"account_id"} in _unique_sets("if_account")
    assert {"biz_unit_cd"} in _unique_sets("og_biz_unit")
    assert {"dept_cd"} in _unique_sets("og_dept")
    assert {"emp_no"} in _unique_sets("og_emp")


def test_key_columns_and_types():  # 01 6.2~6.9 형식
    assert _col("sy_code", "code_cd").type.length == 7  # char(7)
    assert _col("sy_code_major", "major_cd").type.length == 4
    assert _col("sy_user", "user_status").type.length == 7
    assert _col("sy_user", "pw_hash").nullable and _col("sy_user", "emp_seq").nullable
    assert not _col("sy_user", "created_kind").nullable
    assert _col("sy_pw_setup_token", "token_hash").type.length == 64
    assert _col("sy_ext_key_rule", "max_len").nullable  # MES 01에 없는 칸
    assert "unit_c" not in _table("sy_ext_key_rule").columns
    assert "sig_key_enc" in _table("if_account").columns and "key_enc" in _table("if_account").columns
    assert {"prev_key_hash", "prev_sig_key_enc", "prev_valid_until", "key_status"} <= set(_table("if_account").columns.keys())
    assert {"gw_result", "gw_detail", "call_kind", "resp_summary"} <= set(_table("if_log").columns.keys())
    assert "mes_result" not in _table("if_log").columns
    assert {"wait_prev_yn", "seq_no", "held_rows"} <= set(_table("if_outbox").columns.keys())
    assert "last_sent_ok_seq" in _table("if_key_state").columns
    assert {"gw_result", "gw_detail"} <= set(_table("sy_job_run").columns.keys())
    assert "skip_weekend" in _table("sy_job").columns
    assert {"all_staff", "route", "api_prefix"} <= set(_table("sy_program").columns.keys())
    assert "gw_hide_yn" in _table("og_dept").columns and "head_emp_no" in _table("og_dept").columns
    assert {"auth_review_yn", "mfa_enrolled_at", "is_super", "can_login"} <= set(_table("sy_user").columns.keys())
    assert {"mfa_at", "user_agent"} <= set(_table("sy_session").columns.keys())
    assert {"purpose", "method", "code_hash"} <= set(_table("sy_mfa_challenge").columns.keys())
    assert {"target_emp_seq", "sec_grade"} <= set(_table("sy_auth_change_log").columns.keys())
    assert {"card_title_tpl", "card_head_tpl", "card_lines", "button_label", "remind_yn"} <= set(_table("nt_rule").columns.keys())
    assert "pop_yn" not in _table("nt_rule").columns
    assert {"role_cd", "card_json", "remind_round", "closed_at"} <= set(_table("nt_item").columns.keys())


def test_user_id_is_unique_in_db(app, db):  # 01 6.2
    def make(uid: str, emp_seq=None):
        from gw.modules.sy.models import SyUser

        return SyUser(user_id=uid, emp_seq=emp_seq, user_status="1501001", pw_type="1502001", created_kind="수동")

    with db() as s:
        s.add(make("dup-test"))
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(make("dup-test"))


def test_emp_seq_unique_but_system_accounts_may_be_null(app, db):  # 01 6.2: 시스템 계정만 emp_seq를 비운다
    from gw.modules.sy.models import SyUser

    def make(uid: str, emp_seq):
        return SyUser(user_id=uid, emp_seq=emp_seq, user_status="1501001", pw_type="1502001", created_kind="시스템")

    with db() as s:
        s.add_all([make("sys-a", None), make("sys-b", None), make("emp-a", 90007)])  # NULL은 여럿이어도 된다
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(make("emp-b", 90007))


def test_if_key_state_composite_key_in_db(app, db):  # 01 6.9
    from plant_common import clock
    from gw.modules.ifm.models import IfKeyState

    with db() as s:
        s.add(IfKeyState(if_no="IF-GW-03", if_key="GW20261118-000007", last_sent_seq=1, updated_at=clock.now()))
        s.add(IfKeyState(if_no="IF-GW-03", if_key="GW20261118-000008", last_sent_seq=1, updated_at=clock.now()))
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(IfKeyState(if_no="IF-GW-03", if_key="GW20261118-000007", last_sent_seq=2, updated_at=clock.now()))


def test_nt_item_dedup_unique_in_db(app, db):  # 01 6.8: (규칙, 수신자, dedup_key, 기준일, 회차) 유일
    from datetime import date

    from gw.modules.nt.models import NtItem

    def make(round_: int):
        return NtItem(rule_seq=1, recipient_user_seq=2, role_cd="1525003", base_date=date(2026, 12, 9), dedup_key="DOC:1",
                      sec_grade="1508001", importance="1522003", card_json="{}", link_url="/x", mail_status="1524001",
                      remind_round=round_, created_src="t")

    with db() as s:
        s.add_all([make(0), make(1)])  # 회차가 다르면 된다
    with pytest.raises(IntegrityError):
        with db() as s:
            s.add(make(1))


def test_change_log_marked_tables():  # 01 7.16: 데이터 변경 기록 대상
    load_models()
    from gw.modules.nt import models as nt
    from gw.modules.sy import models as sy

    marked = (sy.SyEnv, sy.SyExtKeyRule, sy.SyCodeMajor, sy.SyCode, sy.SyShortcut, sy.SyRetention, sy.SyLoginPolicy,
              sy.SyJob, nt.NtRule, nt.NtRuleRole)
    for cls in marked:
        assert getattr(cls, "__change_log__", False), cls.__name__
    # 설계서가 말하지 않은 테이블에는 붙이지 않는다(기록·세션·알림 건·연동 테이블)
    for cls in (sy.SyUser, sy.SySession, sy.SyDataChangeLog, sy.SyLoginLog, nt.NtItem, nt.NtMail):
        assert not getattr(cls, "__change_log__", False), cls.__name__
