"""환경설정(개발자) (ERP 01 5.36절) — 개발자 항목과 그룹웨어·연동 노드가 더 보이는 화면. Administrator만 연다(8.1절)."""

from plant_common.settings import env_int, env_value

P = "/api/v1/sy/FrmWSYEnvDev"
DEV_PROGRAMS = ["FrmWSYEnvDev", "FrmWSYCodeMgrDev", "FrmWSYProcMenu", "FrmWSYApprDocCfg"]


def _nodes(c):
    return c.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["node"]["rows"]


def _open(c, path):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": path}, "from": "node"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["env"]["rows"]


def test_dev_nodes_and_items_visible(admin):
    # 5.29·5.36: 개발자 항목과 그룹웨어·연동 노드가 더 보인다
    paths = [n["node_path"] for n in _nodes(admin)]
    assert "그룹웨어" in paths and "연동" in paths and "그룹웨어/전자결재문서설정" in paths
    assert "운영공통/확정기능사용여부" in paths  # 환경설정의 노드는 그대로 보인다(더 보이는 것)
    names = {r["env_name"] for r in _open(admin, "연동")}
    assert {"재시도 최대 횟수", "IP 제한 사용", "대외비 이상 본문 기록 방식"} <= names
    assert all(r["is_developer"] for r in _open(admin, "그룹웨어"))


def test_dev_screens_only_administrator_8_1(make_user, login_as, admin):
    # 8.1절: [운영] 운영환경설정(개발자)는 어느 그룹에도 주지 않는다 → 관리자 그룹도 열 수 없다
    make_user("mgr", ["관리자"])
    c = login_as("mgr")
    for pid in DEV_PROGRAMS:
        mod = "sy"
        assert c.get(f"/api/v1/{mod}/{pid}/def").status_code == 403, pid
        assert admin.get(f"/api/v1/{mod}/{pid}/def").status_code == 200, pid
    # 같은 사람이 일반 환경설정은 연다
    assert c.get("/api/v1/sy/FrmWSYEnv/def").status_code == 200


def test_save_developer_item_takes_effect(admin, db):
    row = next(r for r in _open(admin, "연동") if r["env_name"] == "재시도 최대 횟수")
    bad = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**row, "_state": "U", "env_value": "여섯"}]}})
    assert bad.status_code == 422
    ok = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**row, "_state": "U", "env_value": "3"}]}})
    assert ok.status_code == 200, ok.text
    with db() as s:
        assert env_int("IF_RETRY_MAX", 0, session=s) == 3
    mode = next(r for r in _open(admin, "연동") if r["env_name"] == "대외비 이상 본문 기록 방식")
    admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**mode, "_state": "U", "env_value": "요약"}]}})
    with db() as s:
        assert env_value("IF_SECRET_BODY_MODE", session=s) == "요약"


def test_time_and_multi_formats(admin, db):
    # 6.5절 value_type: time(HH:MM)·multi(쉼표 목록)
    from erp.modules.sy.models import SyEnv

    with db() as s:
        s.add(SyEnv(env_node="연동", env_key="T_TIME", env_name="시험 시각", value_type="time", env_value="02:00",
                    is_developer=True, sort_order=90))
        s.add(SyEnv(env_node="연동", env_key="T_MULTI", env_name="시험 목록", value_type="multi", env_value="",
                    is_developer=True, sort_order=91))
    rows = {r["env_name"]: r for r in _open(admin, "연동")}

    def save(name, value):
        return admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**rows[name], "_state": "U", "env_value": value}]}})

    assert save("시험 시각", "25:00").status_code == 422
    assert save("시험 시각", "03:30").status_code == 200
    assert save("시험 목록", " P1, P2 ,,S1 ").status_code == 200
    with db() as s:
        assert env_value("T_TIME", session=s) == "03:30" and env_value("T_MULTI", session=s) == "P1,P2,S1"


def test_jump_to_appr_doc_cfg(admin):
    node = next(n for n in _nodes(admin) if n["node_path"] == "그룹웨어/전자결재문서설정")
    r = admin.post(f"{P}/jump/to_appr_doc_cfg", json={"rows": [node]})
    assert r.status_code == 200 and r.json()["program_id"] == "FrmWSYApprDocCfg"


def test_if_max_body_bytes_is_registered_and_range_checked(admin, db):
    # 연동 수신 본문 상한(공용 수신이 읽는 `if_max_body_bytes`): 환경설정(개발자)에서 보이고 고치며, 1KB~50MB 밖은 거절한다
    from plant_common.settings import logical_env_int

    row = next(r for r in _open(admin, "연동") if r["env_name"] == "연동 수신 본문 상한(바이트)")
    assert row["env_value"] == "1048576" and row["is_developer"]
    with db() as s:
        assert logical_env_int("if_max_body_bytes", -1, session=s) == 1_048_576
    for bad in ("100", "1023", "52428801", "1.5", "큰값"):
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**row, "_state": "U", "env_value": bad}]}})
        assert r.status_code == 422, bad
    ok = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**row, "_state": "U", "env_value": "2048"}]}})
    assert ok.status_code == 200, ok.text
    with db() as s:
        assert logical_env_int("if_max_body_bytes", -1, session=s) == 2048
