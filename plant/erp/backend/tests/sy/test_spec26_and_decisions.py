"""규격 2.6절을 묶음 화면에 맞춘 것과, 조정자가 정한 규칙(ERP 01 12절)의 테스트."""

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.integration import accounts

from erp.modules.da.models import DaBizUnit, DaItem, DaItemUnit, DaUnit
from erp.modules.ifm.models import IfAccount
from erp.modules.sy.models import SyDataChangeLog, SyLoginPolicy, SyUserGroup

from ..conftest import ADMIN_PASSWORD

B = "/api/v1"


# ---------------------------------------------------------------- 12절: Administrator는 늘 2단계 인증


def test_admin_always_mfa_even_if_policy_off(client, db):
    with db() as s:
        p = s.get(SyLoginPolicy, 1)
        p.mfa_use = False
    r = client.post(f"{B}/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "mfa"


# ---------------------------------------------------------------- password 칸은 어떤 응답에도 없다


def test_password_never_in_responses(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    pw = "Brandnew!2027x"
    d = admin.get(f"{B}/sy/FrmWSYUserPw/def").json()["def"]
    assert next(c for c in d["sheets"][0]["columns"] if c["name"] == "new_password")["type"] == "password"
    rows = admin.post(f"{B}/sy/FrmWSYUserPw/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    row = next(r for r in rows if r["user_id"] == "kim")
    r = admin.post(f"{B}/sy/FrmWSYUserPw/save", json={"head": None, "sheets": {"sheet1": [
        {**row, "_state": "U", "new_password": pw}]}})
    assert r.status_code == 200 and pw not in r.text
    again = admin.post(f"{B}/sy/FrmWSYUserPw/query", json={"cond": {}})
    assert pw not in again.text and "new_password" not in again.text
    # 연동계정등록 [인증키입력]의 인증키
    a = admin.get(f"{B}/if/FrmWIFAccount/def").json()["def"]
    inp = next(x for x in a["actions"] if x["id"] == "input_key")
    assert inp["params"][0]["type"] == "password"
    with db() as s:
        seq = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one().acct_seq
    key = "gw-issued-key-0123456789abcdefXYZ"
    r = admin.post(f"{B}/if/FrmWIFAccount/actions/input_key", json={"rows": [{"acct_seq": seq}], "params": {"auth_key": key}})
    assert r.status_code == 200 and key not in r.text
    q = admin.post(f"{B}/if/FrmWIFAccount/query", json={"cond": {}})
    assert key not in q.text


def test_issue_key_show_and_multi_allowed(admin, db):
    d = admin.get(f"{B}/if/FrmWIFAccount/def").json()["def"]
    col = next(c for c in d["sheets"][0]["columns"] if c["name"] == "allowed_if")
    assert col["type"] == "multi" and {"IF-GW-03", "IF-PMS-05"} <= {o["value"] for o in col["options"]}
    with db() as s:
        seq = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one().acct_seq
    r = admin.post(f"{B}/if/FrmWIFAccount/actions/issue_key", json={"rows": [{"acct_seq": seq}], "params": {}}).json()
    assert r["show"][0]["copy"] is True and len(r["show"][0]["value"]) >= 32
    assert "auth_key" not in r["result"]


def test_issue_key_only_for_receiving_account(db):
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        with pytest.raises(Conflict):
            accounts.issue_key(a)


def test_pms_accounts_seeded(db):
    with db() as s:
        out = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        inn = s.scalars(select(IfAccount).where(IfAccount.account_id == "pms-to-erp")).one()
    assert out.allowed_if.split(",") == ["IF-PMS-01", "IF-PMS-02", "IF-PMS-03", "IF-PMS-04", "IF-PMS-06", "IF-PMS-07",
                                         "IF-PMS-08", "IF-PMS-09", "IF-PMS-10"]
    assert out.base_url == "http://localhost:8200" and inn.allowed_if == "IF-PMS-04,IF-PMS-05"
    assert out.peer_system == inn.peer_system == code("1024", "PMS")


# ---------------------------------------------------------------- 액션 응답 rows, 탭 head_fields, @cond 기본값


def test_add_emps_returns_rows(admin, db):
    from erp.modules.hr.models import HrEmp

    with db() as s:
        s.add(HrEmp(emp_no="990001", emp_name="새사원", work_status=code("2003", "재직"),
                    emp_kind=code("2001", "내부사원"), employ_type=code("2002", "정규직")))
    r = admin.post(f"{B}/sy/FrmWSYUser/actions/add_emps", json={"params": {}}).json()
    assert "result" not in r or "rows" not in (r.get("result") or {})
    new = [x for x in r["rows"]["sheet1"] if x["emp_no"] == "990001"]
    assert new and new[0]["_state"] == "A" and new[0]["user_id"] == "990001"


def test_item_tabs_and_unit_default(admin):
    d = admin.get(f"{B}/da/FrmWDAItem/def").json()["def"]
    tabs = {t["label"]: t for t in d["tabs"]}
    assert list(tabs) == ["영업정보", "구매정보", "재고/창고정보", "설계정보", "프로젝트정보", "자료속성"]
    assert tabs["구매정보"]["head_fields"] == ["purchase_unit_seq", "buy_vat_incl", "in_insp_yn"]
    assert tabs["자료속성"]["head_fields"] == ["sec_grade", "data_origin"]
    assert admin.get(f"{B}/da/FrmWDAMaterial/def").json()["def"]["tabs"][0]["head_fields"]
    u = admin.get(f"{B}/da/FrmWDAUnit/def").json()["def"]
    iu = next(s for s in u["sheets"] if s["id"] == "item_unit")
    assert next(c for c in iu["columns"] if c["name"] == "item_seq")["default"] == "@cond.item_seq"


# ---------------------------------------------------------------- 환경설정 값 칸의 type_from


def _env_rows(admin, node):
    return admin.post(f"{B}/sy/FrmWSYEnvDev/query", json={"cond": {}, "key": {"node_path": node}, "from": "node"}) \
        .json()["sheets"]["env"]["rows"]


def test_env_type_from(admin, db):
    d = admin.get(f"{B}/sy/FrmWSYEnv/def").json()["def"]
    col = next(c for c in d["sheets"][1]["columns"] if c["name"] == "env_value")
    assert col["type_from"] == "cell_type" and col["options_from"] == "cell_options"
    rows = {r["env_key"]: r for r in _env_rows(admin, "운영공통")}
    assert rows["SY_USER_ID_BASIS"]["cell_type"] == "select"
    assert {o["label"] for o in rows["SY_USER_ID_BASIS"]["cell_options"]} == {"사원번호", "이메일"}
    assert rows["DA_CUST_BIZNO_DUP_ALLOW"]["cell_type"] == "check"
    assert rows["DA_ITEM_DUP_CHECK"]["cell_type"] == "select"
    org = {r["env_key"]: r for r in _env_rows(admin, "운영공통/조직도연결관리")}
    sync = org["SY_GW_ORG_SYNC_BIZ_UNITS"]
    assert sync["cell_type"] == "multi" and {"P1", "S1"} <= {o["value"] for o in sync["cell_options"]}
    # 값은 사업단위코드를 쉼표로 이은 것. 없는 코드는 거절
    r = admin.post(f"{B}/sy/FrmWSYEnvDev/save", json={"head": None, "sheets": {"env": [
        {**sync, "_state": "U", "env_value": "P1,S1"}]}})
    assert r.status_code == 200, r.text
    sync2 = {r["env_key"]: r for r in _env_rows(admin, "운영공통/조직도연결관리")}["SY_GW_ORG_SYNC_BIZ_UNITS"]
    assert sync2["env_value"] == "P1,S1"
    r = admin.post(f"{B}/sy/FrmWSYEnvDev/save", json={"head": None, "sheets": {"env": [
        {**sync2, "_state": "U", "env_value": "P1,ZZ"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "env_value"


# ---------------------------------------------------------------- 위 시트·아래 시트, 메뉴의 고정 조건


def test_appr_doc_cfg_select_query(admin):
    d = admin.get(f"{B}/sy/FrmWSYApprDocCfg/def").json()["def"]
    assert d["sheets"][0]["select_query"] is True
    q = admin.post(f"{B}/sy/FrmWSYApprDocCfg/query", json={"cond": {}}).json()
    seq = q["sheets"]["doc"]["rows"][1]["doc_kind_seq"]
    q2 = admin.post(f"{B}/sy/FrmWSYApprDocCfg/query", json={"cond": {}, "key": {"doc_kind_seq": seq}, "from": "doc"}).json()
    assert list(q2["sheets"]) == ["prog"]  # 아래 시트만 바뀐다


def test_menu_fixed_cond_for_minor_code_variants(admin):
    m = admin.get(f"{B}/sy/menu").json()
    opr2 = next(pm for n in m["menu"] for pm in n["children"] if pm["id"] == "OPR-002")
    nodes = [x for x in opr2["children"] if x["program_id"] == "FrmWSYMinorCode"]
    assert [x["name"] for x in nodes][:3] == ["사용자정의코드등록(전체)", "사용자정의코드등록(전사)", "사용자정의코드등록(인사)"]
    assert len({x["id"] for x in nodes}) == len(nodes) == 9  # 노드 id가 서로 다르다
    assert "cond" not in nodes[0] and nodes[2]["cond"] == {"reg_program_variant": "인사"}
    assert nodes[2]["id"] == "FrmWSYMinorCode?reg_program_variant=인사"
    hr = admin.post(f"{B}/sy/FrmWSYMinorCode/query", json={"cond": nodes[2]["cond"]}).json()
    assert {r["major_cd"][0] for r in hr["sheets"]["major"]["rows"]} == {"2"}


# ---------------------------------------------------------------- 12절: 이니셜 유일, 변경 이력


def test_code_initial_unique_within_unit(admin, db):
    kind = code("1016", "사업단위")
    with db() as s:
        bus = [b.biz_unit_seq for b in s.scalars(select(DaBizUnit).order_by(DaBizUnit.biz_unit_seq))][:2]
    rows = admin.post(f"{B}/sy/FrmWSYCodeInitial/query", json={"cond": {}, "key": {"initial_kind": kind}}).json()
    rows = {r["ref_seq"]: r for r in rows["sheets"]["initial"]["rows"]}
    r = admin.post(f"{B}/sy/FrmWSYCodeInitial/save", json={"head": {"initial_kind": kind}, "sheets": {"initial": [
        {**rows[bus[0]], "_state": "U", "initial": "QQ"}, {**rows[bus[1]], "_state": "U", "initial": "QQ"}]}})
    assert r.status_code == 422 and "QQ" in r.json()["errors"][0]["message"]


def test_change_log_on_group_and_item_unit(db):
    with db() as s:
        g = SyUserGroup(group_name="시험그룹")
        s.add(g)
        item = s.scalars(select(DaItem).limit(1)).first()
        unit = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "SET")).one()
        s.add(DaItemUnit(item_seq=item.item_seq, unit_seq=unit.unit_seq, conv_num=1, conv_den=1))
    with db() as s:
        tables = {lg.table_name for lg in s.scalars(select(SyDataChangeLog))}
    assert {"sy_user_group", "da_item_unit"} <= tables
