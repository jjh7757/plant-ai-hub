"""환경설정(원가) (ERP 06 5.1절, 3.1절)."""

from sqlalchemy import select

from erp.modules.co.models import CoCloseRun, CoEnv
from plant_common.codes import code

P = "/api/v1/co/FrmWCOEnv"


def _rows(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return {x["env_key"]: x for x in r.json()["sheets"]["env"]["rows"]}


def _save(c, row):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**row, "_state": "U"}]}})


def test_def_and_rows(admin):  # 5.1 시트: 환경설정명, 환경설정값, 설명 / 3.1절 14개
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == ["환경설정명", "환경설정값", "설명"]
    rows = _rows(admin)
    assert len(rows) == 14 and "MAT_EVAL_METHOD" not in rows  # 원가계산체계 값은 다른 화면
    assert rows["MFG_USE"]["cell_type"] == "check" and rows["MFG_USE"]["env_value"] == "1"
    assert rows["AUTO_BASIS"]["env_value"] == "프로젝트 공수"
    assert {o["value"] for o in rows["AUTO_BASIS"]["cell_options"]} >= {"프로젝트 공수", "프로젝트 직접비"}
    assert rows["WIP_TRANSFER_ACCT"]["cell_type"] == "select" and rows["WIP_TRANSFER_ACCT"]["env_value"] == "잡손실"


def test_resave_same_values_changes_nothing(admin, db):  # seed 값을 화면으로 다시 저장해도 같다
    rows = _rows(admin)
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**v, "_state": "U"} for v in rows.values()]}})
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]
    with db() as s:
        assert {e.env_key: e.env_value for e in s.scalars(select(CoEnv))}["ALLOC_DECIMAL"] == "5"


def test_change_value_and_format_checks(admin, db):  # 6.1 value_type별 형식 검사
    rows = _rows(admin)
    assert _save(admin, {**rows["MFG_USE"], "env_value": "0"}).status_code == 200
    assert _rows(admin)["MFG_USE"]["env_value"] == "0"
    bad = _save(admin, {**rows["ALLOC_DECIMAL"], "env_value": "9"})
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "env_value"
    assert _save(admin, {**rows["COST_RESTART_YM"], "env_value": "202613"}).status_code == 422
    assert _save(admin, {**rows["CC_NAME_BASIS"], "env_value": "없는값"}).status_code == 422
    assert _save(admin, {**rows["CC_NAME_BASIS"], "env_value": "프로젝트명"}).status_code == 200
    assert _save(admin, {**rows["WIP_TRANSFER_ACCT"], "env_value": "없는 계정"}).status_code == 422
    with db() as s:
        assert s.scalars(select(CoEnv).where(CoEnv.env_key == "CC_NAME_BASIS")).one().env_value == "프로젝트명"


def test_cannot_add_or_delete(admin):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{"_state": "A", "env_key": "X", "env_value": "1"}]}})
    assert r.status_code == 403


def test_restart_month_moves_only_past_last_run(admin, db):  # 5.2 규칙(재시작월로 평가법 잠금을 푼다)와 같은 근거
    with db() as s:
        s.add(CoCloseRun(acc_unit_seq=1, yyyymm="202612", close_kind=code("8004", "PJT", session=s),
                         status=code("8005", "진행중", session=s)))
    row = _rows(admin)["COST_RESTART_YM"]
    r = _save(admin, {**row, "env_value": "202612"})
    assert r.status_code == 409 and "202612" in r.json()["message"]
    assert _save(admin, {**row, "env_value": "202701"}).status_code == 200


def test_read_only_user_cannot_save(make_user, login_as):  # 8 권한: 회계는 읽기
    make_user("co_acc1", ["회계"])
    c = login_as("co_acc1")
    d = c.get(f"{P}/def")
    assert d.status_code == 200 and not d.json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"env": []}}).status_code == 403


def test_change_log_is_recorded(admin):  # 변경 이력: co_env는 `법인,키`가 행 키라 법인으로 찾는다
    rows = _rows(admin)
    assert _save(admin, {**rows["MFG_USE"], "env_value": "0"}).status_code == 200
    key = rows["MFG_USE"]["company_seq"]
    r = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWCOEnv", "table": "co_env", "key": key})
    assert r.status_code == 200 and any(x["field"] == "env_value" and x["after"] == "0" for x in r.json()["rows"])


def test_basic_setup_menu_screens_are_implemented(admin):  # [원가/수익성] 원가기본설정의 8개 화면은 더 이상 "준비 중"이 아니다
    def walk(nodes):
        for n in nodes:
            yield n
            yield from walk(n.get("children", []))

    nodes = {n["program_id"]: n for n in walk(admin.get("/api/v1/sy/menu").json()["menu"]) if n.get("program_id")}
    ids = ["FrmWCOEnv", "FrmWCOCostSystem", "FrmWCOCostCenter", "FrmWCOAcctScope", "FrmWCOCostAcct", "FrmWCOSlipAcct",
           "FrmWCOAllocBasis", "FrmWCOPjtAllocBasis"]
    assert all(nodes[i].get("implemented") is not False for i in ids)
    assert nodes["FrmWCOPjtClose"].get("implemented") is not False  # 결산 첫째 묶음에서 구현됨
