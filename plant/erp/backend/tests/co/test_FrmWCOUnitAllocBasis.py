"""프로젝트별호기배부기준등록 (ERP 06 5.12절, 7.6·7.11절)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.co import alloc_services as al
from erp.modules.co.master_services import month_end
from erp.modules.co.models import CoClose, CoCloseRun, CoPjtCost, CoUnitAllocBasis
from erp.modules.da.models import DaBizUnit
from erp.modules.pd.models import PdWorkLabor, PdWorkResult
from erp.modules.pj.models import PjContractItem, PjUnit

from tests.pj.projectkit import create_project, make_confirmed_project

P = "/api/v1/co/FrmWCOUnitAllocBasis"


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=3, price="1000000")
    with db() as s:
        acc = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().acc_unit_seq
        kinds = {k: code("8012", k, session=s) for k in ("균등", "계약금액비율", "직접원가비율", "공수비율", "지정비율")}
        elems = {k: code("8011", k, session=s) for k in ("전체", "재료비", "노무비", "경비")}
    return {"acc": acc, "pjt": pjt, "kinds": kinds, "elems": elems}


def _q(c, env, key=None, cond=None):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"], **(cond or {})}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()


def _projects(c, env, **cond):
    return {x["pjt_seq"]: x for x in _q(c, env, cond=cond)["sheets"]["projects"]["rows"]}


def _head(env, kind="균등", elem="전체", from_="202612", pjt=None):
    return {"pjt_seq": (pjt or env["pjt"]).pjt_seq, "apply_from": from_, "basis_kind": env["kinds"][kind], "cost_elem": env["elems"][elem]}


def _save(c, head, units=None):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"units": units} if units is not None else {}})


def _urows(pjt, rates):
    return [{"_state": "U", "unit_seq": u, "rate": r} for u, r in zip(pjt.unit_seqs, rates)]


def _doc(c, env, key):
    return _q(c, env, key=key)


def test_def(admin):  # 5.12 조회조건·머리·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "프로젝트유형", "프로젝트", "프로젝트번호", "완료 프로젝트 포함"]
    assert [c["label"] for c in d["head"]["fields"]] == ["프로젝트", "적용시작연월", "배부기준", "적용 원가요소"]
    sheets = {x["id"]: x for x in d["sheets"]}
    assert [c["label"] for c in sheets["projects"]["columns"] if not c.get("hidden")] == ["프로젝트번호", "프로젝트명", "호기 수", "적용 기준"]
    assert [c["label"] for c in sheets["units"]["columns"] if not c.get("hidden")] == [
        "호기품명", "호기품번", "계약금액", "당월 직접원가", "당월 공수", "지정비율", "납품일"]
    assert d["layout"]["left"] == ["projects"] and sheets["projects"]["select_query"]
    assert [x["id"] for x in d["actions"]] == []


def test_project_list_and_default_basis(admin, env):  # 5.12 규칙 ①: 등록이 없으면 환경설정의 기준
    pjt = env["pjt"]
    rows = _projects(admin, env)
    r = rows[pjt.pjt_seq]
    assert r["pjt_no"] == pjt.pjt_no and r["unit_count"] == 3 and r["basis_text"] == "기본(계약금액비율)"
    assert pjt.pjt_seq in _projects(admin, env, pjt_no=pjt.pjt_no[-6:]) and pjt.pjt_seq not in _projects(admin, env, pjt_no="없는번호")
    assert pjt.pjt_seq in _projects(admin, env, pjt_seq=pjt.pjt_seq)


def test_unconfirmed_project_is_not_listed_and_rejected(admin, db, env):  # 02 4.2
    draft = create_project(admin, db, units=1)
    assert draft.pjt_seq not in _projects(admin, env)
    r = _save(admin, _head(env, pjt=draft))
    assert r.status_code == 409 and "확정" in r.json()["message"]


def test_other_accounting_unit_has_no_projects(admin, env):
    assert _projects(admin, env, type_seq=99999999) == {}


def test_save_whole_basis_and_open(admin, db, env):  # 5.12 머리·시트: 균등 → 호기 0 한 행
    pjt = env["pjt"]
    r = _save(admin, _head(env, "균등"))
    assert r.status_code == 200, r.text
    assert r.json()["key"] == {"pjt_seq": pjt.pjt_seq, "apply_from": "202612", "cost_elem": env["elems"]["전체"]}
    with db() as s:
        rows = list(s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt.pjt_seq)))
    assert [(x.unit_seq, x.rate, x.basis_kind) for x in rows] == [(0, None, env["kinds"]["균등"])]
    d = _doc(admin, env, {"pjt_seq": pjt.pjt_seq})
    assert d["head"]["basis_kind"] == env["kinds"]["균등"] and d["head"]["apply_from"] == "202612" and d["head"]["pjt_cd"] == pjt.pjt_no
    assert [(h["apply_from"], h["cost_elem_nm"], h["basis_kind_nm"]) for h in d["sheets"]["hist"]["rows"]] == [("202612", "전체", "균등")]
    u = d["sheets"]["units"]["rows"]
    assert [x["unit_seq"] for x in u] == pjt.unit_seqs and all(x["rate"] is None for x in u) and u[0]["unit_name"]
    assert _projects(admin, env)[pjt.pjt_seq]["basis_text"] == "전체: 균등"
    # 기준을 바꿔 다시 저장
    assert _save(admin, _head(env, "계약금액비율")).status_code == 200
    with db() as s:
        assert [x.basis_kind for x in s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt.pjt_seq))] == [env["kinds"]["계약금액비율"]]


def test_specified_rates_sum_to_100(admin, db, env):  # 5.12 규칙 ④·6.16: 지정비율은 호기마다 한 행
    pjt = env["pjt"]
    r = _save(admin, _head(env, "지정비율"), _urows(pjt, ["50", "30", "19.99999"]))
    assert r.status_code == 422 and "100" in r.json()["message"]
    r = _save(admin, _head(env, "지정비율"), _urows(pjt, ["50", "30", "-1"]))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "rate"
    r = _save(admin, _head(env, "지정비율"), _urows(pjt, ["50", "30", "101"]))
    assert r.status_code == 422
    with db() as s:
        assert s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt.pjt_seq)).first() is None  # 거절되면 저장되지 않는다
    assert _save(admin, _head(env, "지정비율"), _urows(pjt, ["50", "30", "20"])).status_code == 200
    d = _doc(admin, env, {"pjt_seq": pjt.pjt_seq})
    assert [x["rate"] for x in d["sheets"]["units"]["rows"]] == ["50", "30", "20"]
    # 바뀐 행만 보내도 저장된 나머지 비율과 합쳐서 검사한다
    assert _save(admin, _head(env, "지정비율"), [{"_state": "U", "unit_seq": pjt.unit_seqs[0], "rate": "60"}]).status_code == 422
    assert _save(admin, _head(env, "지정비율"), [{"_state": "U", "unit_seq": pjt.unit_seqs[0], "rate": "60"},
                                                {"_state": "U", "unit_seq": pjt.unit_seqs[2], "rate": "10"}]).status_code == 200
    assert [x["rate"] for x in _doc(admin, env, {"pjt_seq": pjt.pjt_seq})["sheets"]["units"]["rows"]] == ["60", "30", "10"]
    # 시트에 없는 호기의 비율은 0으로 본다(처음 저장하는 지정비율)
    p2 = _head(env, "지정비율", elem="노무비")
    assert _save(admin, p2, [{"_state": "U", "unit_seq": pjt.unit_seqs[1], "rate": "100"}]).status_code == 200
    got = _doc(admin, env, {"pjt_seq": pjt.pjt_seq, "apply_from": "202612", "cost_elem": env["elems"]["노무비"]})
    assert [x["rate"] for x in got["sheets"]["units"]["rows"]] == ["0", "100", "0"]
    # 다른 프로젝트의 호기는 안 된다
    other = make_confirmed_project(admin, db, units=1)
    r = _save(admin, _head(env, "지정비율", elem="경비"), [{"_state": "U", "unit_seq": other.unit_seqs[0], "rate": "100"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_seq"
    # 지정비율에서 다른 기준으로 바꾸면 호기 행이 한 행(0)으로 돌아온다
    assert _save(admin, _head(env, "공수비율")).status_code == 200
    with db() as s:
        rows = list(s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt.pjt_seq,
                                                               CoUnitAllocBasis.cost_elem == env["elems"]["전체"])))
    assert [(x.unit_seq, x.rate) for x in rows] == [(0, None)]


def test_rate_only_for_specified_basis(admin, env):
    r = _save(admin, _head(env, "균등"), _urows(env["pjt"], ["50", None, None]))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "rate"
    r = _save(admin, _head(env, "지정비율"), [])
    assert r.status_code == 422  # 지정비율인데 시트가 없으면 합이 0


def test_specified_basis_needs_units(admin, db, env):
    solo = make_confirmed_project(admin, db, units=1)
    with db() as s:  # 호기를 만들 수 없는 유형이라 호기 행만 지워 호기 없는 프로젝트를 만든다
        for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == solo.pjt_seq)):
            s.delete(u)
    r = _save(admin, _head(env, "지정비율", pjt=solo))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "basis_kind"
    assert _save(admin, _head(env, "균등", pjt=solo)).status_code == 200  # 호기가 없어도 다른 기준은 등록된다


def test_effective_basis_rules(admin, db, env):  # 5.12 규칙 ①②③
    pjt = env["pjt"]
    assert _save(admin, _head(env, "계약금액비율", "전체", "202612")).status_code == 200
    assert _save(admin, _head(env, "균등", "재료비", "202701")).status_code == 200
    assert _save(admin, _head(env, "직접원가비율", "전체", "202703")).status_code == 200
    with db() as s:
        def eff(ym, elem):
            r = al.effective_unit_basis(s, 1, pjt.pjt_seq, ym, elem)
            return r["basis_kind"], r["apply_from"], r["source"]

        assert eff("202611", "재료비") == ("계약금액비율", None, "기본")  # 첫 등록 전에는 환경설정 기본(계약금액비율)
        assert eff("202612", "노무비") == ("계약금액비율", "202612", "전체")
        assert eff("202701", "재료비") == ("균등", "202701", "개별")  # 개별이 앞선다
        assert eff("202701", "노무비") == ("계약금액비율", "202612", "전체")  # 적용시작연월부터 다음 등록 전까지(③)
        assert eff("202702", "경비") == ("계약금액비율", "202612", "전체")
        assert eff("202703", "노무비") == ("직접원가비율", "202703", "전체")
        assert eff("202705", "재료비") == ("균등", "202701", "개별")  # 전체가 새로 생겼어도 개별 등록이 앞선다(규칙 ②)
        assert al.basis_text(s, 1, pjt.pjt_seq, "202612") == "전체: 계약금액비율"
        assert al.basis_text(s, 1, pjt.pjt_seq, "202705") == "전체: 직접원가비율, 재료비: 균등"
        assert al.basis_text(s, 1, pjt.pjt_seq, "202611").startswith("기본(")


def test_effective_basis_specified_rates(admin, db, env):
    pjt = env["pjt"]
    assert _save(admin, _head(env, "지정비율"), _urows(pjt, ["10", "20", "70"])).status_code == 200
    with db() as s:
        r = al.effective_unit_basis(s, 1, pjt.pjt_seq, "202612", "경비")
        assert r["basis_kind"] == "지정비율" and r["rates"] == {u: Decimal(x) for u, x in zip(pjt.unit_seqs, ("10", "20", "70"))}


def test_hist_sheet_opens_each_registration(admin, env):  # 5.12 규칙 ②③: 등록 내역에서 고른 등록이 열린다
    pjt = env["pjt"]
    assert _save(admin, _head(env, "균등", "전체", "202612")).status_code == 200
    assert _save(admin, _head(env, "공수비율", "경비", "202701")).status_code == 200
    d = _doc(admin, env, {"pjt_seq": pjt.pjt_seq})
    assert d["head"]["apply_from"] == "202701" and d["head"]["basis_kind_nm"] == "공수비율"  # 가장 늦은 적용시작연월이 먼저 열린다
    assert [(h["apply_from"], h["cost_elem_nm"]) for h in d["sheets"]["hist"]["rows"]] == [("202701", "경비"), ("202612", "전체")]
    old = _doc(admin, env, {"pjt_seq": pjt.pjt_seq, "apply_from": "202612", "cost_elem": env["elems"]["전체"]})
    assert old["head"]["basis_kind_nm"] == "균등"
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"]}, "key": {"pjt_seq": pjt.pjt_seq, "apply_from": "209901",
                                                                                      "cost_elem": env["elems"]["전체"]}})
    assert r.status_code == 404


def test_empty_registration_opens_blank_head(admin, db, env):
    other = make_confirmed_project(admin, db, units=1)
    d = _doc(admin, env, {"pjt_seq": other.pjt_seq})
    assert d["head"]["pjt_seq"] == other.pjt_seq and d["head"]["apply_from"] is None and d["sheets"]["hist"]["rows"] == []
    assert len(d["sheets"]["units"]["rows"]) == 1


def test_unit_columns_show_contract_direct_cost_and_labor(admin, db, env):  # 5.12 오른쪽 시트의 회색 열
    pjt = env["pjt"]
    u0, u1, u2 = pjt.unit_seqs
    today = clock.today()  # 당월 = 오늘이 속한 달
    cur = today.strftime("%Y%m")
    prev_d = date(today.year - (today.month == 1), 12 if today.month == 1 else today.month - 1, 1)
    prev = prev_d.strftime("%Y%m")
    with db() as s:
        ci = list(s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == pjt.pjt_seq)))
        assert ci  # 프로젝트 계약품목(호기 연결은 호기생성이 한다)
        elem = code("8003", "재료비", session=s)
        biz = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().biz_unit_seq  # 결산과 같이 회계단위의 사업단위 실적만 센다
        for u, amt, src in ((u0, 700, "자재출고"), (u0, 300, "직접전표"), (u1, 50, "직접전표")):
            s.add(CoPjtCost(yyyymm=cur, pjt_seq=pjt.pjt_seq, unit_seq=u, cost_elem=elem, src_kind=code("8013", src, session=s), amt=amt))
        s.add(CoPjtCost(yyyymm=cur, pjt_seq=pjt.pjt_seq, unit_seq=u0, cost_elem=elem, src_kind=code("8013", "호기배부", session=s), amt=9999))  # 제외
        s.add(CoPjtCost(yyyymm=cur, pjt_seq=pjt.pjt_seq, unit_seq=u0, cost_elem=elem, src_kind=code("8013", "직접전표", session=s),
                        is_provisional=True, amt=8888))  # 잠정 제외
        s.add(CoPjtCost(yyyymm=prev, pjt_seq=pjt.pjt_seq, unit_seq=u0, cost_elem=elem, src_kind=code("8013", "직접전표", session=s), amt=7777))  # 전월
        s.add(CoPjtCost(yyyymm=cur, pjt_seq=pjt.pjt_seq, unit_seq=None, cost_elem=elem, src_kind=code("8013", "직접전표", session=s), amt=6666))  # 공통
        for i, (u, hr, d) in enumerate(((u0, "8.5", date(today.year, today.month, 3)), (u0, "1.5", month_end(cur)), (u1, "4", date(today.year, today.month, 4)),
                                         (u1, "99", date(prev_d.year, prev_d.month, 28)))):
            res = PdWorkResult(result_no=f"TWR-CO-{i}", source=code("6013", "MES", session=s), work_date=d, wo_seq=1, item_seq=1,
                               pjt_seq=pjt.pjt_seq, unit_seq=u, biz_unit_seq=biz)
            s.add(res)
            s.flush()
            s.add(PdWorkLabor(result_seq=res.result_seq, emp_seq=1, labor_hr=hr, work_date=d, pjt_seq=pjt.pjt_seq, unit_seq=u))
    rows = _doc(admin, env, {"pjt_seq": pjt.pjt_seq})["sheets"]["units"]["rows"]
    by = {x["unit_seq"]: x for x in rows}
    assert by[u0]["direct_amt"] == 1000 and by[u1]["direct_amt"] == 50 and by[u2]["direct_amt"] == 0
    assert by[u0]["labor_hr"] == "10" and by[u1]["labor_hr"] == "4" and by[u2]["labor_hr"] == "0"
    assert by[u0]["unit_name"] and by[u0]["unit_no"].startswith(pjt.pjt_no)
    with db() as s:  # 계약금액은 계약품목 행의 호기 연결(없으면 빈칸)
        for c in s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == pjt.pjt_seq)):
            c.unit_seq, c.krw_amt = u2, 1234
    assert {x["unit_seq"]: x["contract_amt"] for x in _doc(admin, env, {"pjt_seq": pjt.pjt_seq})["sheets"]["units"]["rows"]}[u2] >= 1234


def test_closed_month_blocks_earlier_apply_from(admin, db, env):  # 5.12 규칙 ⑤·7.11
    pjt = env["pjt"]
    assert _save(admin, _head(env, "균등", "전체", "202610")).status_code == 200
    with db() as s:
        s.add(CoClose(acc_unit_seq=env["acc"], yyyymm="202611", close_kind=code("8004", "PJT", session=s), is_closed=True, closed_at=clock.now()))
    for r in (_save(admin, _head(env, "계약금액비율", "경비", "202611")),  # 마감된 달 자체
              _save(admin, _head(env, "계약금액비율", "경비", "202601")),  # 마감된 달 이전
              _save(admin, _head(env, "계약금액비율", "전체", "202610")),  # 이미 있는 등록의 수정
              admin.post(f"{P}/delete", json={"key": {"pjt_seq": pjt.pjt_seq, "apply_from": "202610", "cost_elem": env["elems"]["전체"]}})):
        assert r.status_code == 409 and "마감" in r.json()["message"], r.text
    assert _save(admin, _head(env, "계약금액비율", "경비", "202612")).status_code == 200  # 마감 다음 달부터는 된다
    assert _doc(admin, env, {"pjt_seq": pjt.pjt_seq, "apply_from": "202610", "cost_elem": env["elems"]["전체"]})["head"]["basis_kind_nm"] == "균등"


def test_delete_registration(admin, db, env):
    pjt = env["pjt"]
    assert _save(admin, _head(env, "지정비율"), _urows(pjt, ["40", "30", "30"])).status_code == 200
    assert _save(admin, _head(env, "균등", "경비", "202701")).status_code == 200
    key = {"pjt_seq": pjt.pjt_seq, "apply_from": "202612", "cost_elem": env["elems"]["전체"]}
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    with db() as s:
        rest = list(s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt.pjt_seq)))
    assert [(x.apply_from, x.unit_seq) for x in rest] == [("202701", 0)]  # 다른 등록은 그대로
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 404
    assert admin.post(f"{P}/delete", json={"key": {"pjt_seq": pjt.pjt_seq}}).status_code == 422


def test_run_note_when_close_already_ran(admin, db, env):  # 7.11: 결산이 이미 실행된 달 이후는 막지 않고 알린다
    with db() as s:
        s.add(CoCloseRun(acc_unit_seq=env["acc"], yyyymm="202612", close_kind=code("8004", "PJT", session=s), status=code("8005", "진행중", session=s)))
    assert "결산이 이미 진행중" in _save(admin, _head(env, "균등", "전체", "202612")).json()["message"]
    assert "결산" not in _save(admin, _head(env, "균등", "경비", "202701")).json()["message"]


def test_project_data_authority(admin, db, make_user, login_as, env):  # 02 8.3: 프로젝트권한이 없는 사람은 보지도 쓰지도 못한다
    make_user("co_cost2", ["원가"])
    c = login_as("co_cost2")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert env["pjt"].pjt_seq not in _projects(c, env)
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"]}, "key": {"pjt_seq": env["pjt"].pjt_seq}})
    assert r.status_code == 403
    assert _save(c, _head(env)).status_code == 403
    assert c.post(f"{P}/delete", json={"key": {"pjt_seq": env["pjt"].pjt_seq, "apply_from": "202612", "cost_elem": env["elems"]["전체"]}}).status_code == 403
    assert env["pjt"].pjt_seq in _projects(admin, env)


def test_read_only_group(make_user, login_as, env):  # 8절: 회계는 읽기만
    make_user("co_acc8", ["회계"])
    c = login_as("co_acc8")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c, _head(env)).status_code == 403
    assert c.post(f"{P}/delete", json={"key": {}}).status_code == 403


def test_head_required_fields(admin, env):
    r = _save(admin, {**_head(env), "apply_from": None})
    assert r.status_code == 422
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {}})
    assert r.status_code == 422 and "프로젝트" in r.json()["message"]


def test_change_log_button(admin, env):  # 변경내역 버튼: 프로젝트(키의 앞 칸)로 그 프로젝트의 등록 이력을 본다
    pjt = env["pjt"]
    assert _save(admin, _head(env, "지정비율"), _urows(pjt, ["50", "30", "20"])).status_code == 200
    r = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWCOUnitAllocBasis", "table": "co_unit_alloc_basis", "key": str(pjt.pjt_seq)})
    assert r.status_code == 200 and len(r.json()["rows"]) >= 3, r.text
    assert admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWCOUnitAllocBasis", "table": "co_alloc_method", "key": "1"}).status_code == 403


def test_labor_hours_column_follows_the_close_rule(admin, db, env):  # 5.12 당월 공수 = 결산이 쓰는 공수(취소된 실적 제외, 공수가 비면 작업시간으로 대체)
    from erp.modules.co import close_data

    pjt = env["pjt"]
    u0, u1, _ = pjt.unit_seqs
    today = clock.today()
    cur = today.strftime("%Y%m")
    d = date(today.year, today.month, 3)
    with db() as s:
        biz = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().biz_unit_seq
        for i, (u, kw, canceled) in enumerate(((u0, {"labor_hr": "5"}, False), (u0, {"labor_hr": "7"}, True), (u1, {"work_min": 90}, False))):
            res = PdWorkResult(result_no=f"TWR-CO-L{i}", source=code("6013", "MES", session=s), work_date=d, wo_seq=1, item_seq=1,
                               pjt_seq=pjt.pjt_seq, unit_seq=u, biz_unit_seq=biz, is_canceled=canceled)
            s.add(res)
            s.flush()
            s.add(PdWorkLabor(result_seq=res.result_seq, emp_seq=1, work_date=d, pjt_seq=pjt.pjt_seq, unit_seq=u, **kw))
        want: dict[int, Decimal] = {}
        for r in close_data.labor_hours(s, env["acc"], cur, date(today.year, today.month, 1), month_end(cur)):
            if r.pjt_seq == pjt.pjt_seq and r.unit_seq:
                want[r.unit_seq] = want.get(r.unit_seq, Decimal(0)) + r.hours
    assert want[u0] == Decimal(5) and want[u1] == Decimal("1.5")  # 결산 쪽 계산이 기준이다
    by = {x["unit_seq"]: x for x in _doc(admin, env, {"pjt_seq": pjt.pjt_seq})["sheets"]["units"]["rows"]}
    assert Decimal(by[u0]["labor_hr"]) == want[u0] and Decimal(by[u1]["labor_hr"]) == want[u1]
