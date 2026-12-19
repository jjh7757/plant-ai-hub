"""02-02 작업지시배분 화면(02 5.2절, 7.6~7.8절, 8.2절)과 7.13절 시연 사례 재현(접수 → 배분 → 완료 → 재작업지시 → 보수 용접사 배정)."""

from __future__ import annotations

import json
import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.md.models import MdPlant
from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD
from mes.modules.nc import services as nc_s
from mes.modules.wo.models import WoAssign, WoAssignCheck, WoDispatchLog, WoPlan, WoWorkorder

from .helpers import crew_of, joints_fake, nt_items, recv, status_of, wc_of, welder_fake, wo_by_no, worker_of

P = "/api/v1/mes/wo/02-02"
H = "/api/v1/mes/sy/codehelp/"
HPHD = "HRS-260202-001-02-HPHD"


def _p1(db) -> int:
    with db() as s:
        return s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()


PLANT = {"seq": None}


@pytest.fixture(autouse=True)
def _plant(db):
    PLANT["seq"] = _p1(db)


def _head(c, wo_seq):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": PLANT["seq"]}, "key": {"wo_seq": wo_seq}, "from": "wo"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, head: dict, *, wo_rows=(), assign=(), status=200):
    r = c.post(f"{P}/save", json={"head": head, "sheets": {"wo": list(wo_rows), "assign": list(assign)}})
    assert r.status_code == status, r.text
    return r.json()


def test_def_and_foreman_buttons(admin, login_as):  # 02 5.2 버튼, 8.2 기능 권한(반장은 배분취소가 없다)
    d = admin.get(f"{P}/def").json()["def"]
    assert {a["id"] for a in d["actions"]} == {"cancel", "recheck", "roster", "other_crew", "assign_check", "release"}
    assert d["layout"]["left"] == ["wo"] and {t["id"] for t in d["tabs"]} == {"assign", "sib", "load", "checks"}
    fm = login_as("190027", DEMO_PASSWORD).get(f"{P}/def").json()["def"]
    assert "cancel" not in {a["id"] for a in fm["actions"]} and "assign_check" in {a["id"] for a in fm["actions"]}


def test_query_left_and_head_defaults(admin, erp_call, db):  # 02 5.2 머리: 배분 워크센터 기본 ERP, 작업반 하나면 자동, 조업 주간
    recv(erp_call, "T00000005", item_no=HPHD, routing_cd="HWELD", is_last_proc=True, plan_no="T-PLN-0003")
    recv(erp_call, "T00000001")
    with db() as s:
        a, b = wo_by_no(s, "T00000005"), wo_by_no(s, "T00000001")
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db), "wo_seqs": f"{a.wo_seq},{b.wo_seq}"}}).json()
    assert {x["erp_wo_no"] for x in r["sheets"]["wo"]["rows"]} == {"T00000005", "T00000001"} and r["head"] is None
    h = _head(admin, a.wo_seq)
    assert h["head"]["disp_wc_cd"] == "WC150" and h["head"]["crew_cd"] == "WC150-A" and h["head"]["plan_shift_nm"] == "주간"
    assert h["head"]["routing_text"] == "HWELD 01" and h["head"]["erp_plan_no"] == "T-PLN-0003"
    assert [x["erp_wo_no"] for x in h["sheets"]["sib"]["rows"]] == ["T00000005"]
    hp = admin.get(H + "wo_disp_wc", params={"q": "", "program_id": "02-02", "ctx": json.dumps({"wo_seq": a.wo_seq})}).json()
    assert [x["wo_disp_wc_cd"] for x in hp["rows"]] == ["WC150", "WC151"]
    cw = admin.get(H + "wo_crew", params={"q": "", "program_id": "02-02", "ctx": json.dumps({"disp_wc_seq": h["head"]["disp_wc_seq"]})})
    assert [x["wo_crew_cd"] for x in cw.json()["rows"]] == ["WC150-A"]


def test_save_multi_dispatch_and_permissions(admin, erp_call, db, login_as):  # 02 5.2 규칙 ①③, 8.2 WO.DISPATCH
    recv(erp_call, "T00000003", plan_no="T-PLN-0002")
    recv(erp_call, "T00000001")
    with db() as s:
        a, b = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000003")
    head = _head(admin, a.wo_seq)["head"]
    head.update(plan_start="2027-01-20", plan_end="2027-01-25")
    fm = login_as("190027", DEMO_PASSWORD)  # 반장은 배분하지 못한다
    _save(fm, head, wo_rows=[{"wo_seq": a.wo_seq, "sel": True, "_state": "U"}], status=403)
    out = _save(login_as("170031", DEMO_PASSWORD), head,
                wo_rows=[{"wo_seq": a.wo_seq, "sel": True, "_state": "U"}, {"wo_seq": b.wo_seq, "sel": True, "_state": "U"}])
    assert "배분 2건" in out["message"] and "용접사 미배정" in out["message"]
    with db() as s:
        a, b = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000003")
        assert code_name(a.status) == code_name(b.status) == "배분" and b.sort_no - a.sort_no == 10
    head2 = _head(admin, a.wo_seq)["head"]
    head2["plan_end"] = "2027-01-27"
    _save(admin, head2, status=422)  # 바꾼 사유 없음
    head2["change_reason"] = "납기 변경"
    assert "배분변경 1건" in _save(admin, head2)["message"]


def test_assign_tab_check_block_and_save(admin, erp_call, db, login_as, monkeypatch):  # 02 5.2 규칙 ②, 7.8: 저장 전 검사, 차단은 넣지 않음
    joints_fake(monkeypatch)
    with db() as s:
        song, park = worker_of(s, "X250031"), worker_of(s, "190027")
    welder_fake(monkeypatch, {(song, "GTAW"): "만료"})
    recv(erp_call, "T00000001")
    with db() as s:
        w = wo_by_no(s, "T00000001")
    head = _head(admin, w.wo_seq)["head"]
    head.update(plan_start="2027-01-21", plan_end="2027-01-22")
    _save(admin, head)
    welder = code("2506", "용접사")
    fm = login_as("190027", DEMO_PASSWORD)  # 반장: 자기 작업반(WC150-A)의 배정은 된다
    ck = fm.post(f"{P}/actions/assign_check", json={"key": {"wo_seq": w.wo_seq}, "rows": [{"worker_seq": song, "role": welder}]})
    assert ck.status_code == 200, ck.text
    assert "차단" in ck.json()["message"] and ck.json()["result"]["checks"][0]["result"] == "차단"
    rows = [{"_state": "A", "worker_seq": song, "role": welder, "is_lead": True},
            {"_state": "A", "worker_seq": park, "role": welder, "is_lead": False}]
    out = _save(fm, _head(fm, w.wo_seq)["head"], assign=rows)
    assert "배정 1명" in out["message"] and "차단 1명" in out["message"]
    with db() as s:
        live = list(s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq)))
        assert [a.worker_seq for a in live] == [park] and live[0].is_lead
        assert len(list(s.scalars(select(WoAssignCheck).where(WoAssignCheck.wo_seq == w.wo_seq)))) == 3
        assert len(nt_items(s, "WO-ASSIGN-BLOCKED")) >= 2
    tabs = _head(admin, w.wo_seq)["sheets"]
    assert tabs["assign"]["rows"][0]["worker_no"] == "190027" and tabs["assign"]["rows"][0]["check_result_nm"] == "허용"
    assert len(tabs["checks"]["rows"]) == 3
    rc = fm.post(f"{P}/actions/recheck", json={"key": {"wo_seq": w.wo_seq}})
    assert rc.status_code == 200 and "용접사 1명 확인" in rc.json()["message"]
    rel = fm.post(f"{P}/actions/release", json={"key": {"wo_seq": w.wo_seq}, "rows": [{"assign_seq": live[0].assign_seq}],
                                                "params": {"reason": "교체"}})
    assert rel.status_code == 200


def test_roster_other_crew_and_cancel(admin, erp_call, db):  # 02 5.2 탭 버튼, 규칙 ④ 배분취소
    recv(erp_call, "T00000001")
    with db() as s:
        w = wo_by_no(s, "T00000001")
        lim = worker_of(s, "160022")
    head = _head(admin, w.wo_seq)["head"]
    head.update(plan_start="2027-01-21", plan_end="2027-01-22")
    _save(admin, head)
    ro = admin.post(f"{P}/actions/roster", json={"key": {"wo_seq": w.wo_seq}}).json()
    assert {x["worker_no"] for x in ro["rows"]["assign"]} >= {"190027", "X250031"}
    oc = admin.post(f"{P}/actions/other_crew", json={"key": {"wo_seq": w.wo_seq},
                                                     "params": {"worker_seq": lim, "role": code("2506", "보조")}}).json()
    assert oc["rows"]["assign"][0]["from_other_crew"] is True
    assert admin.post(f"{P}/actions/cancel", json={"key": {"wo_seq": w.wo_seq}, "params": {}}).status_code == 422
    r = admin.post(f"{P}/actions/cancel", json={"key": {"wo_seq": w.wo_seq}, "params": {"reason": "계획 변경"}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert status_of(s, "T00000001") == "접수"


# ---------------------------------------------------------------- 7.13절 시연 사례 재현 (번호는 T를 붙인다)


@pytest.fixture()
def ncr(monkeypatch):
    calls = []
    monkeypatch.setattr(nc_s, "ncr_rework_linked", lambda ncr_no, wo_seq, *, session=None: calls.append(ncr_no) or {"ncr_seq": 31})
    return calls


def test_demo_case_713(admin, erp_call, db, login_as, monkeypatch, ncr, no_hold):  # 시연에서는 ITP가 12-17에 확정돼 있어 H 대기가 없다  # 02 7.13: 5건 접수 → 배분 → 완료 → 재작업 → 배정
    # 2026-12-16 13:42 IF-MES-02 다섯 건(생산계획 셋)
    plans = {"HPSH": "T202612150001", "HPEV": "T202612150002", "HPHD": "T202612150003"}
    item = {k: f"HRS-260202-001-02-{k}" for k in plans}
    recv(erp_call, "T202612160001", plan_no=plans["HPSH"], item_no=item["HPSH"], work_date="2026-12-18", due_date="2027-01-08")
    recv(erp_call, "T202612160002", plan_no=plans["HPSH"], item_no=item["HPSH"], proc_cd="P70", step_no=20, is_last_proc=True,
         wc_cd="WC170", work_date="2027-01-08", due_date="2027-01-08")
    recv(erp_call, "T202612160003", plan_no=plans["HPEV"], item_no=item["HPEV"], work_date="2026-12-28", due_date="2027-01-20")
    recv(erp_call, "T202612160004", plan_no=plans["HPEV"], item_no=item["HPEV"], proc_cd="P70", step_no=20, is_last_proc=True,
         wc_cd="WC170", work_date="2027-01-20", due_date="2027-01-20")
    recv(erp_call, "T202612160005", plan_no=plans["HPHD"], item_no=item["HPHD"], routing_cd="HWELD", is_last_proc=True,
         work_date="2027-01-04", due_date="2027-01-08", drawing_no="D-HRS260202-HPHD-001")
    with db() as s:
        nos = [f"T20261216000{i}" for i in range(1, 6)]
        assert all(status_of(s, n) == "접수" for n in nos)
        assert len(list(s.scalars(select(WoPlan).where(WoPlan.erp_plan_no.in_(list(plans.values())))))) == 3
        w = {n: wo_by_no(s, n) for n in nos}
    sehun = login_as("170031", DEMO_PASSWORD)
    # 2026-12-17 09:20 0001·0003을 함께 WC150-A로(순서 10, 20) — 실제 견본은 예정이 서로 달라 두 번 저장한다(같은 머리 값만 한 번에)
    h1 = _head(sehun, w["T202612160001"].wo_seq)["head"]
    h1.update(plan_start="2026-12-18", plan_end="2026-12-30")
    _save(sehun, h1)
    h3 = _head(sehun, w["T202612160003"].wo_seq)["head"]
    h3.update(plan_start="2026-12-31", plan_end="2027-01-15")
    _save(sehun, h3)
    for no, a, b in (("T202612160002", "2026-12-28", "2027-01-08"), ("T202612160004", "2027-01-11", "2027-01-20")):
        h = _head(sehun, w[no].wo_seq)["head"]
        assert h["disp_wc_cd"] == "WC170" and h["crew_cd"] == "WC170-A"
        h.update(plan_start=a, plan_end=b)
        _save(sehun, h)
    with db() as s:
        h5 = _head(sehun, w["T202612160005"].wo_seq)["head"]
        h5.update(disp_wc_seq=wc_of(s, "WC151").wc_seq, crew_seq=crew_of(s, "WC151-A").crew_seq, plan_start="2027-01-04",
                  plan_end="2027-01-08", dispatch_note="헤더 용접 자격자 배치. 1작업장은 코일 용접으로 참")
    _save(sehun, h5)
    with db() as s:
        sorts = {n: (crew_of(s, "WC150-A").crew_seq == wo_by_no(s, n).crew_seq, wo_by_no(s, n).sort_no) for n in nos}
        assert sorts["T202612160003"][1] - sorts["T202612160001"][1] == 10
        assert all(status_of(s, n) == "배분" for n in nos)
        assert wo_by_no(s, "T202612160005").disp_wc_seq == wc_of(s, "WC151").wc_seq
    # 2027-01-07 0005 예정 변경(사유) — 납기일 넘김 경고
    h5 = _head(sehun, w["T202612160005"].wo_seq)["head"]
    h5.update(plan_start="2027-01-25", plan_end="2027-01-29", change_reason="헤더 가공품 납품예정일 01-22로 변경")
    assert "납기일(2027-01-08)보다 늦음" in _save(sehun, h5)["message"]
    # 0001 공정완료 → ERP 완료 수신, 0003 진행(03이 wo_set_status로)
    from mes.modules.wo.services import wo_set_status

    with db() as s:
        for n in ("T202612160001", "T202612160003"):
            wo_set_status(wo_by_no(s, n).wo_seq, "진행", None, {"src_kind": "POP", "result_no": "WR-T-1"}, session=s)
        wo_set_status(wo_by_no(s, "T202612160001").wo_seq, "공정완료", None, {"src_kind": "POP"}, session=s)
    recv(erp_call, "T202612160001", 2, plan_no=plans["HPSH"], item_no=item["HPSH"], work_date="2026-12-18",
         due_date="2027-01-08", status="완료")
    # 2027-01-12 15:02 IF-MES-08 재작업지시(원작업지시 0003, 원부적합 NCR-2027-0031)
    recv(erp_call, "T202701120001", rework=True, orig_wo_no="T202612160003", ncr_no="NCR-T-2027-0031", plan_no=plans["HPEV"],
         item_no=item["HPEV"], work_date="2027-01-21", due_date="2027-01-22")
    with db() as s:
        rw = wo_by_no(s, "T202701120001")
        assert status_of(s, "T202701120001") == "접수" and rw.ncr_seq == 31 and ncr == ["NCR-T-2027-0031"]
        assert rw.plan_seq == wo_by_no(s, "T202612160003").plan_seq
        song, park = worker_of(s, "X250031"), worker_of(s, "190027")
    # 15:31 송지호(GTAW 만료) 차단 → 15:33 박서준 허용 → 15:35 배분(WC150 A반, 01-21 ~ 01-22, 주간)
    joints_fake(monkeypatch)
    welder_fake(monkeypatch, {(song, "GTAW"): "만료", (park, "GTAW"): "유효"})
    welder = code("2506", "용접사")
    h = _head(sehun, rw.wo_seq)["head"]
    h.update(plan_start="2027-01-21", plan_end="2027-01-22")
    out = _save(sehun, h, assign=[{"_state": "A", "worker_seq": song, "role": welder}])
    assert "차단 1명" in out["message"]
    out = _save(sehun, _head(sehun, rw.wo_seq)["head"], assign=[{"_state": "A", "worker_seq": park, "role": welder}])
    with db() as s:
        rw = wo_by_no(s, "T202701120001")
        assert status_of(s, "T202701120001") == "배분" and crew_of(s, "WC150-A").crew_seq == rw.crew_seq
        a = s.scalars(select(WoAssign).where(WoAssign.wo_seq == rw.wo_seq)).one()
        assert a.worker_seq == park and a.is_lead
        res = {(c.worker_seq, code_name(c.result)) for c in s.scalars(select(WoAssignCheck).where(WoAssignCheck.wo_seq == rw.wo_seq))}
        assert (song, "차단") in res and (park, "허용") in res
        assert rw.sort_no > wo_by_no(s, "T202612160003").sort_no  # 그 작업반의 끝(시연: 30)
        assert len(list(s.scalars(select(WoDispatchLog).where(WoDispatchLog.wo_seq.in_(
            [wo_by_no(s, n).wo_seq for n in nos]))))) == 6  # 배분 5 + 0005 변경 1
        ws = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no.like("T2026121600%"))).all()
        assert {code_name(x.status) for x in ws} == {"완료", "진행", "배분"}


def test_grade_ceiling_blocks_writes(admin, erp_call, db, login_as):  # 02 8.3: 열람 상한보다 높은 등급의 작업지시는 쓰기도 막는다
    recv(erp_call, "T00000071")
    with db() as s:
        w = wo_by_no(s, "T00000071")
        head_ok = _head(admin, w.wo_seq)["head"]
        w.sec_grade = code("1511", "통제기술", session=s)  # 생산관리(170031)의 상한(대외비) 위
        seq = w.wo_seq
    head_ok.update(plan_start="2027-01-20", plan_end="2027-01-25")
    sehun = login_as("170031", DEMO_PASSWORD)
    r = sehun.post(f"{P}/query", json={"cond": {"plant_seq": PLANT["seq"]}, "key": {"wo_seq": seq}, "from": "wo"})
    assert r.status_code == 422  # 조회도 막힌다(같은 판정)
    _save(sehun, head_ok, wo_rows=[{"wo_seq": seq, "sel": True, "_state": "U"}], status=422)  # 배분 저장
    for act, body in (("cancel", {"key": {"wo_seq": seq}, "params": {"reason": "시험"}}),
                      ("recheck", {"key": {"wo_seq": seq}}), ("roster", {"key": {"wo_seq": seq}}),
                      ("release", {"key": {"wo_seq": seq}, "rows": [{"assign_seq": 1}], "params": {"reason": "시험"}})):
        assert sehun.post(f"{P}/actions/{act}", json=body).status_code == 422, act
    with db() as s:
        assert code_name(wo_by_no(s, "T00000071").status) == "접수"  # 아무것도 바뀌지 않았다
    # 배정 쓰기 경로
    with db() as s:
        wk = worker_of(s, "190027")
    _save(sehun, head_ok, assign=[{"_state": "A", "worker_seq": wk, "role": "작업자"}], status=422)
    assert _save(admin, head_ok, wo_rows=[{"wo_seq": seq, "sel": True, "_state": "U"}])["message"]  # 상한이 높은 관리자는 된다


def test_save_assign_delete_must_belong_to_head_wo(admin, erp_call, db, monkeypatch):  # 저장의 배정 D 행: 지울 배정이 머리 작업지시의 것이어야 한다([해제] 버튼과 같게)
    joints_fake(monkeypatch)
    welder_fake(monkeypatch)
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000002")
    with db() as s:
        w1, w2 = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000002")
        park = worker_of(s, "190027")
        s1, s2 = w1.wo_seq, w2.wo_seq
    welder = code("2506", "용접사")
    for seq in (s1, s2):
        h = _head(admin, seq)["head"]
        h.update(plan_start="2027-01-21", plan_end="2027-01-22")
        _save(admin, h, assign=[{"_state": "A", "worker_seq": park, "role": welder}])
    with db() as s:
        a1 = s.scalars(select(WoAssign).where(WoAssign.wo_seq == s1)).one().assign_seq
        a2 = s.scalars(select(WoAssign).where(WoAssign.wo_seq == s2)).one().assign_seq
    # 작업지시 1을 머리로 두고 작업지시 2의 배정을 지우려 하면 거절(이전에는 200으로 해제됐다)
    _save(admin, _head(admin, s1)["head"], assign=[{"_state": "D", "assign_seq": a2}], status=422)
    with db() as s:
        assert code_name(s.get(WoAssign, a2).assign_status, session=s) == "배정"
    # 정상: 자기 작업지시의 배정은 지워진다
    _save(admin, _head(admin, s1)["head"], assign=[{"_state": "D", "assign_seq": a1}])
    with db() as s:
        assert code_name(s.get(WoAssign, a1).assign_status, session=s) == "해제"
