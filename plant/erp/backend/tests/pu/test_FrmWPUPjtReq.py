"""프로젝트구매요청입력 (ERP 03 5.3절, 7.1·7.2·7.4·7.10절, 1.6절)."""

import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjAuth, PjBom
from erp.modules.pu.models import PuAppro, PuApproRow, PuReq, PuReqRow
from erp.modules.sy.models import SyConfirmUse, SyUser

from .pu_helpers import (
    bom, budget_acct, cust, ctx, dept, emp, item, pj_unit, project, req_row, unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtReq"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1, u2 = pj_unit(s, p.pjt_seq, 1), pj_unit(s, p.pjt_seq, 2)
        it = item(s)
        acct = budget_acct(s)
        b = bom(s, p.pjt_seq, it.item_seq, serl=1, total="100", budget_acct_seq=acct.budget_acct_seq)
        return {"pjt": p.pjt_seq, "u1": u1.unit_seq, "u2": u2.unit_seq, "item": it.item_seq, "acct": acct.budget_acct_seq,
                "unit": unit_ea(s).unit_seq, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq, "wh": wh(s).wh_seq,
                "cust": cust(s).cust_seq}


def head(env, **kw):
    return {"biz_unit_seq": 1, "req_date": "2026-12-09", "dept_seq": env["dept"], "emp_seq": env["emp"], **kw}


def bom_row(env, qty="40", serl=1, **kw):
    base = {"pjt_seq": env["pjt"], "item_seq": env["item"], "unit_code": env["unit"], "req_qty": qty, "from_kind": "PJBOM",
            "from_seq": env["pjt"], "from_serl": serl}
    return req_row(**{**base, **kw})


def save(c, env, rows, h=None, **hkw):
    return c.post(f"{P}/save", json={"head": h or head(env, **hkw), "sheets": {"items": rows}})


def query(c, key):
    return c.post(f"{P}/query", json={"cond": {}, "key": key}).json()


def bom_progress(db, env, serl=1):
    with ctx(), db() as s:
        b = s.get(PjBom, (env["pjt"], serl))
        return b.progress_qty, code_name(b.progress_cd)


def code_name(cd):
    from plant_common.codes import code_name as cn

    return cn(cd)


def test_definition_matches_design(admin):  # 5.3 머리·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "요청일", "요청번호", "요청부서", "요청담당자", "구매요청구분", "구매요청유형", "확정", "확정일", "특이사항", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "호기품명", "호기품번", "WBS명", "품명", "품번", "규격", "단위", "요청수량", "납기요청일",
        "내외자구분", "창고", "구매거래처", "제조사", "예산과목", "품의진행수량", "진행상태", "비고"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtAppro"]
    assert d["cond"][0]["label"] == "요청번호"


def test_save_from_bom_fills_origin_and_updates_progress(admin, db, env):  # 5.3 규칙 1, 7.1 진행수량 갱신
    r = save(admin, env, [bom_row(env, "40", unit_seq=env["u1"], wh_seq=env["wh"])])
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = query(admin, key)
    h, rows = q["head"], q["sheets"]["items"]["rows"]
    assert re.fullmatch(r"PUPOReq\d{8}\d{4}", h["req_no"]) and h["req_no"].startswith("PUPOReq20261209")
    assert h["req_kind"] == code("5001", "프로젝트재료자원") and h["req_kind_nm"] == "프로젝트재료자원"
    assert h["is_confirmed"] is True  # 확정기능사용여부 `구매요청`이 꺼져 있으면 저장 즉시 확정(3.3절)
    row = rows[0]
    assert row["from_kind"] == "PJBOM" and row["from_seq"] == env["pjt"] and row["from_serl"] == 1
    assert row["budget_acct_seq"] == env["acct"] and row["in_out_kind_nm"] == "내수" and row["progress_nm"] == "작성"
    assert row["unit_cd"].endswith("-01") and row["item_no"].startswith("TPU-") and row["spec"] == "규격X"
    assert row["pjt_cd"].startswith("TPU-P") and row["appro_qty"] == "0"
    assert bom_progress(db, env) == (Decimal(40), "진행중")
    # 요청수량을 바꾸면 02 진행수량도 바뀐다
    row.update({"_state": "U", "req_qty": "100"})
    assert save(admin, env, [row], h={**h, "_state": "U"}).status_code == 200
    assert bom_progress(db, env) == (Decimal(100), "완료")


def test_origin_overrides_client_values(admin, db, env):  # 7.2 원천 행에서 승계, 서버가 다시 가져온다
    other = None
    with ctx(), db() as s:
        other = item(s, "다른 품목").item_seq
        p2 = project(s)
    row = bom_row(env, "10", budget_acct_seq=999999)  # 예산과목은 readonly라 무시되고 재료자원 값이 들어간다
    r = save(admin, env, [row])
    assert r.status_code == 200, r.text
    rows = query(admin, r.json()["key"])["sheets"]["items"]["rows"]
    assert rows[0]["budget_acct_seq"] == env["acct"]
    bad = save(admin, env, [bom_row(env, "10", item_seq=other)])  # 재료자원 행의 품목과 다르면 거절
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "item_seq"
    bad = save(admin, env, [bom_row(env, "10", pjt_seq=p2.pjt_seq)])
    assert bad.status_code == 422


def test_quantity_over_bom_remaining_rejected(admin, db, env):  # 7.2 수량은 원천 잔량을 넘을 수 없다
    assert save(admin, env, [bom_row(env, "70")]).status_code == 200
    r = save(admin, env, [bom_row(env, "40")])  # 잔량 30
    assert r.status_code == 422 and "소요량" in r.json()["errors"][0]["message"]
    assert bom_progress(db, env)[0] == Decimal(70)  # 실패한 저장은 롤백
    assert save(admin, env, [bom_row(env, "30")]).status_code == 200
    assert bom_progress(db, env) == (Decimal(100), "완료")


def test_check_needed_bom_row_not_accepted(admin, db, env):  # 5.3 확인필요가 켜진 행은 02가 넘기지 않는다
    with ctx(), db() as s:
        s.get(PjBom, (env["pjt"], 1)).check_yn = True
    r = save(admin, env, [bom_row(env, "10")])
    assert r.status_code == 422 and "확인필요" in r.json()["errors"][0]["message"]


def test_project_checks(admin, db, env):  # 1.6 확정 프로젝트만, 호기는 그 프로젝트의 것, 권한
    with ctx(), db() as s:
        draft = project(s, status="작성")
        done = project(s, status="완료")
        other_unit = pj_unit(s, project(s).pjt_seq)
    r = save(admin, env, [req_row(pjt_seq=draft.pjt_seq, item_seq=env["item"], unit_code=env["unit"])], req_kind=code("5001", "기타요청"))
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]
    r = save(admin, env, [req_row(pjt_seq=done.pjt_seq, item_seq=env["item"], unit_code=env["unit"])], req_kind=code("5001", "기타요청"))
    assert r.status_code == 409 and "완료" in r.json()["message"]
    r = save(admin, env, [req_row(pjt_seq=env["pjt"], unit_seq=other_unit.unit_seq, item_seq=env["item"], unit_code=env["unit"])],
             req_kind=code("5001", "기타요청"))
    assert r.status_code == 422 and "호기" in r.json()["message"]
    r = save(admin, env, [req_row(pjt_seq=env["pjt"], unit_seq=env["u2"], item_seq=env["item"], unit_code=env["unit"])],
             req_kind=code("5001", "기타요청"))
    assert r.status_code == 200, r.text  # 호기만 고르는 직접 입력 행도 기타요청으로 된다


def test_project_data_permission(make_user, login_as, db, env):  # 1.6·8.1 프로젝트권한 없는 사원은 그 프로젝트를 못 고른다
    make_user("pu_pm", ["프로젝트"])
    c = login_as("pu_pm")
    row = req_row(pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"])
    r = save(c, env, [row], req_kind=code("5001", "기타요청"))
    assert r.status_code == 403, r.text
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_pm")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert save(c, env, [row], req_kind=code("5001", "기타요청")).status_code == 200  # 설계·PM은 요청입력 쓰기(8.1)


def test_blank_project_only_for_etc_request(admin, db, env):  # 5.3 프로젝트를 비운 행은 기타요청만
    row = req_row(item_seq=env["item"], unit_code=env["unit"])
    r = save(admin, env, [row])  # 구매요청구분을 비우면 원천이 없으니 기타요청
    assert r.status_code == 200, r.text
    assert query(admin, r.json()["key"])["head"]["req_kind_nm"] == "기타요청"
    r = save(admin, env, [row], req_kind=code("5001", "프로젝트재료자원"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pjt_seq"
    r = save(admin, env, [{**row, "unit_seq": env["u1"]}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_seq"


def test_row_validation_and_defaults(admin, env):
    r = save(admin, env, [bom_row(env, "0")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "req_qty"
    r = save(admin, env, [bom_row(env, "5", due_req_date=None)])  # 납기요청일 필수
    assert r.status_code == 422
    r = save(admin, env, [req_row(item_seq=env["item"], unit_code=env["unit"], from_kind="PUREQ", from_seq=1, from_serl=1)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "from_kind"  # 1차는 재료자원 원천만
    r = save(admin, env, [bom_row(env, "5")], dept_seq=None)  # 요청부서 필수
    assert r.status_code == 422


def _approve(db, env, qty, req_key):
    """품의를 DB에 직접 만들어 요청 행의 품의진행수량을 올린다(품의 화면은 따로 시험한다)."""
    from erp.modules.pu import req_services

    with ctx(), db() as s:
        a = PuAppro(appro_no=f"TPUA{req_key[0]}{req_key[1]}{qty}", doc_kind="PJT", appro_date=__import__("datetime").date(2026, 12, 9),
                    dept_seq=env["dept"], emp_seq=env["emp"], biz_unit_seq=1)
        s.add(a)
        s.flush()
        s.add(PuApproRow(appro_seq=a.appro_seq, serl=1, pjt_seq=env["pjt"], item_seq=env["item"], pu_unit=env["unit"],
                         in_out_kind=code("5003", "내수"), cust_seq=env["cust"], due_req_date=__import__("datetime").date(2026, 12, 31),
                         appro_qty=Decimal(qty), cur_code="KRW", progress=code("5006", "미완료"), from_kind="PUREQ",
                         from_seq=req_key[0], from_serl=req_key[1]))
        s.flush()
        req_services.sync_req_appro_qty(s, {req_key})


def test_locks_when_approved(admin, db, env):  # 7.4 뒤 단계가 진행된 행: 삭제·수량 감소·품목/프로젝트 변경 불가
    key = save(admin, env, [bom_row(env, "40")]).json()["key"]
    _approve(db, env, "25", (key["req_seq"], 1))
    q = query(admin, key)
    h, row = q["head"], q["sheets"]["items"]["rows"][0]
    assert row["appro_qty"] == "25" and row["progress_nm"] == "작성"
    r = save(admin, env, [{**row, "_state": "D"}], h={**h, "_state": "U"})
    assert r.status_code == 409 and "품의가 진행된" in r.json()["message"]
    r = save(admin, env, [{**row, "_state": "U", "req_qty": "20"}], h={**h, "_state": "U"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "req_qty"
    with ctx(), db() as s:
        other = item(s, "다른").item_seq
    r = save(admin, env, [{**row, "_state": "U", "item_seq": other}], h={**h, "_state": "U"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_seq"
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409  # 문서 삭제도 불가
    # 수량을 품의진행수량까지는 줄일 수 있고 그러면 완료
    r = save(admin, env, [{**row, "_state": "U", "req_qty": "25"}], h={**h, "_state": "U"})
    assert r.status_code == 200, r.text
    assert query(admin, key)["sheets"]["items"]["rows"][0]["progress_nm"] == "완료"


def test_delete_document_restores_bom_progress(admin, db, env):  # 7.1 삭제 때도 진행수량 갱신
    key = save(admin, env, [bom_row(env, "40"), bom_row(env, "10")]).json()["key"]
    assert bom_progress(db, env) == (Decimal(50), "진행중")
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    assert bom_progress(db, env) == (Decimal(0), "미진행")
    with ctx(), db() as s:
        assert s.get(PuReq, key["req_seq"]) is None


def test_delete_row_restores_bom_progress(admin, db, env):
    key = save(admin, env, [bom_row(env, "40"), bom_row(env, "10")]).json()["key"]
    q = query(admin, key)
    r1 = q["sheets"]["items"]["rows"][0]
    r = save(admin, env, [{**r1, "_state": "D"}], h={**q["head"], "_state": "U"})
    assert r.status_code == 200, r.text
    assert bom_progress(db, env)[0] == Decimal(10)


def test_confirm_feature_on(admin, make_user, login_as, db, env):  # 5.3·3.3 확정 체크는 확정기능사용여부가 켜졌을 때
    with ctx(), db() as s:
        s.get(SyConfirmUse, code("1020", "구매요청")).use_yn = True
    key = save(admin, env, [bom_row(env, "10")], is_confirmed=False).json()["key"]
    q = query(admin, key)
    assert q["head"]["is_confirmed"] is False
    # 확정권한 없는 사람은 확정할 수 없다
    make_user("pu_noauth", ["구매/수입"])
    with ctx(), db() as s:  # 프로젝트 권한은 있고 확정권한만 없는 사람(프로젝트 권한이 없으면 그 앞에서 403이다)
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_noauth")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    c = login_as("pu_noauth")
    r = save(c, env, [], h={**q["head"], "_state": "U", "is_confirmed": True})
    assert r.status_code == 403 and "확정" in r.json()["message"]
    # 확정권한이 있는 구매팀장은 확정한다
    from erp.modules.hr.seed.s400_people import DEMO_PASSWORD
    from erp.modules.pu.programs import ENV_WRITER_USER_ID

    with ctx(), db() as s:  # 구매팀장도 그 프로젝트의 권한이 있어야 문서를 고친다(seed에 슈퍼 권한이 없다)
        u = s.scalars(select(SyUser).where(SyUser.user_id == ENV_WRITER_USER_ID)).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    chief = login_as(ENV_WRITER_USER_ID, DEMO_PASSWORD)
    r = save(chief, env, [], h={**q["head"], "_state": "U", "is_confirmed": True})
    assert r.status_code == 200, r.text
    q2 = query(admin, key)
    assert q2["head"]["is_confirmed"] is True and q2["head"]["confirmed_at"]
    # 확정된 요청은 고칠 수 없다
    row = q2["sheets"]["items"]["rows"][0]
    r = save(admin, env, [{**row, "_state": "U", "req_qty": "11"}], h={**q2["head"], "_state": "U", "is_confirmed": True})
    assert r.status_code == 409 and "확정" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409
    # 품의가 진행되면 확정을 풀 수 없다
    _approve(db, env, "5", (key["req_seq"], 1))
    q3 = query(admin, key)
    r = save(admin, env, [], h={**q3["head"], "_state": "U", "is_confirmed": False})
    assert r.status_code == 409 and "품의" in r.json()["message"]


def test_confirm_cancel_without_progress(admin, db, env):
    with ctx(), db() as s:
        s.get(SyConfirmUse, code("1020", "구매요청")).use_yn = True
    key = save(admin, env, [bom_row(env, "10")], is_confirmed=True).json()["key"]
    q = query(admin, key)
    assert q["head"]["is_confirmed"] is True
    r = save(admin, env, [], h={**q["head"], "_state": "U", "is_confirmed": False})
    assert r.status_code == 200, r.text
    assert query(admin, key)["head"]["is_confirmed"] is False
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200


def test_optimistic_lock(admin, env):
    key = save(admin, env, [bom_row(env, "10")]).json()["key"]
    h = query(admin, key)["head"]
    r = save(admin, env, [], h={**h, "_state": "U", "updated_at": "2020-01-01T00:00:00"})
    assert r.status_code == 409


def test_jump_to_appro_requires_confirmed_open_rows(admin, db, env):  # 5.3 Jump = 5.4와 같은 규칙
    key = save(admin, env, [bom_row(env, "40", unit_seq=env["u1"], cust_seq=env["cust"])]).json()["key"]
    rows = query(admin, key)["sheets"]["items"]["rows"]
    r = admin.post(f"{P}/jump/to_appro", json={"rows": rows})
    assert r.status_code == 200, r.text
    init = r.json()["init"]
    row = init["sheets"]["items"][0]
    assert r.json()["program_id"] == "FrmWPUPjtAppro"
    assert row["appro_qty"] == "40" and row["from_kind"] == "PUREQ" and row["from_seq"] == key["req_seq"]
    assert row["pjt_seq"] == env["pjt"] and row["unit_seq"] == env["u1"] and row["budget_acct_seq"] == env["acct"]
    with ctx(), db() as s:
        s.get(PuReqRow, (key["req_seq"], 1)).is_stopped = True
    r = admin.post(f"{P}/jump/to_appro", json={"rows": rows})
    assert r.status_code == 409 and "중단" in r.json()["message"]


def test_query_denies_doc_with_rows_of_projects_without_permission(login_as, make_user, admin, db, env):  # 8.1 머리(번호)도 숨긴다
    key = save(admin, env, [bom_row(env, "10")]).json()["key"]
    make_user("pu_pm2", ["프로젝트"])
    c = login_as("pu_pm2")
    assert c.post(f"{P}/query", json={"cond": {}, "key": key}).status_code == 403


def test_query_without_key_returns_latest(admin, env):  # 규격 2.0 키 없는 조회는 첫 한 건
    key = save(admin, env, [bom_row(env, "10")]).json()["key"]
    q = admin.post(f"{P}/query", json={"cond": {}}).json()
    assert q["head"]["req_seq"] == key["req_seq"]
    q = admin.post(f"{P}/query", json={"cond": {"req_seq": 99999999}}).json()
    assert q["head"] is None


def test_read_only_group_cannot_save(make_user, login_as, env):  # 8.1 그 밖은 읽기
    make_user("pu_acct2", ["회계"])
    c = login_as("pu_acct2")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert save(c, env, [bom_row(env, "1")]).status_code == 403


def test_init_from_bom_is_the_receiving_side_of_02_jump(admin, db, env):  # 5.3 규칙 1·2: 재료자원 행 → 새 요청 init, 잔량 = 총소요량 − 진행수량
    from plant_common.web import Principal

    from erp.modules.pu import req_services

    assert save(admin, env, [bom_row(env, "30")]).status_code == 200  # 진행수량 30
    with ctx(), db() as s:
        b2 = bom(s, env["pjt"], env["item"], serl=2, total="12.5", unit_seq=env["u1"], in_req_date=__import__("datetime").date(2027, 2, 15),
                 budget_acct_seq=env["acct"])
        user = Principal(user_seq=1, user_id="admin", is_admin=True, dept_seq=env["dept"], emp_seq=env["emp"], biz_unit_seq=1)
        init = req_services.init_from_bom(s, user, env["pjt"], [1, 2])
        rows = init["sheets"]["items"]
        assert init["head"]["req_kind"] == code("5001", "프로젝트재료자원")
        assert [(r["from_kind"], r["from_seq"], r["from_serl"]) for r in rows] == [("PJBOM", env["pjt"], 1), ("PJBOM", env["pjt"], 2)]
        assert rows[0]["req_qty"] == Decimal(70) and rows[1]["req_qty"] == Decimal("12.5") and rows[1]["unit_seq"] == env["u1"]
        assert rows[1]["due_req_date"].isoformat() == "2027-02-15" and rows[0]["budget_acct_seq"] == env["acct"]
        assert rows[0]["item_no"].startswith("TPU-") and rows[0]["unit_code"] == env["unit"]
        b2.check_yn = True  # 확인필요가 켜진 행은 넘기지 않는다
        from plant_common.errors import Conflict

        with pytest.raises(Conflict):
            req_services.init_from_bom(s, user, env["pjt"], [2])
        s.rollback()
    # init을 그대로 저장하면 된다(저장은 입력 화면이 한다)
    with ctx(), db() as s:
        user = Principal(user_seq=1, user_id="admin", is_admin=True, dept_seq=env["dept"], emp_seq=env["emp"], biz_unit_seq=1)
        init = req_services.init_from_bom(s, user, env["pjt"], [1])
        rows = [{k: (str(v) if isinstance(v, Decimal) else (v.isoformat() if hasattr(v, "isoformat") else v)) for k, v in r.items()}
                for r in init["sheets"]["items"]]
    assert rows[0]["due_req_date"] is None  # 재료자원에 입고요청일이 없으면 납기요청일은 사람이 넣는다(필수)
    assert save(admin, env, rows).status_code == 422
    rows[0]["due_req_date"] = "2026-12-31"
    r = save(admin, env, rows)
    assert r.status_code == 200, r.text
    assert bom_progress(db, env) == (Decimal(100), "완료")


def _hist(c, key_val):
    return c.get("/api/v1/sy/change-log", params={"program_id": "FrmWPUPjtReq", "table": "pu_req,pu_req_row", "key": str(key_val)}).json()["rows"]


def test_change_log_records_save_update_delete(admin, db, env):  # 5.3 변경내역 버튼(7.8): 요청 머리·명세의 저장·수정·삭제가 남는다
    key = save(admin, env, [bom_row(env, "40", unit_seq=env["u1"], wh_seq=env["wh"])]).json()["key"]
    h = _hist(admin, key["req_seq"])
    assert {(r["table"], r["action"]) for r in h} >= {("pu_req", "추가"), ("pu_req_row", "추가")}
    q = query(admin, key)
    row = {**q["sheets"]["items"]["rows"][0], "_state": "U", "req_qty": "60"}
    assert save(admin, env, [row], h={**q["head"], "_state": "U"}).status_code == 200
    assert any(r["table"] == "pu_req_row" and r["action"] == "수정" and r["field"] == "req_qty" and r["changed_by"] for r in _hist(admin, key["req_seq"]))
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    assert any(r["table"] == "pu_req" and r["action"] == "삭제" for r in _hist(admin, key["req_seq"]))


def test_change_log_needs_project_access(login_as, make_user, admin, env):  # 변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1)
    key = save(admin, env, [bom_row(env, "10")]).json()["key"]
    make_user("pu_pm_cl", ["프로젝트"])
    prm = {"program_id": "FrmWPUPjtReq", "table": "pu_req,pu_req_row", "key": str(key["req_seq"])}
    assert admin.get("/api/v1/sy/change-log", params=prm).status_code == 200
    assert login_as("pu_pm_cl").get("/api/v1/sy/change-log", params=prm).status_code == 403
