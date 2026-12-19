"""md 기준정보·사람 seed 검증: 공장·작업반·단말(3.6절), 시연 인물(개요 10.1절, 7.16절), 2호기 품목 셋의 공정흐름(7.8절), 검사 견본(ERP 04 3.6절)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.security import verify_password

from mes import core
from mes.modules.md import services as md
from mes.modules.md.models import (
    MdBom, MdCrew, MdCrewMember, MdCrewShift, MdCust, MdDefectCause, MdDefectType, MdDept, MdInspItem, MdItem,
    MdItemProcWc, MdItemRouting, MdPlant, MdProc, MdProcInspItem, MdRouting, MdRoutingStep, MdShift, MdWh, MdWorkcenter,
    MdWorker,
)
from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD, DEMO_PIN
from mes.modules.sy.models import SyDataAuth, SyPopTerminal, SyUser, SyUserGroup, SyUserGroupMember, SyWorkerPin
from mes.modules.sy.services import effective_groups, system_user


def _n(s, model, *where):
    return s.scalar(select(func.count()).select_from(model).where(*where))


def _worker(s, emp_no):
    return s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).one()


def _groups(s, emp_no) -> set[str]:
    w = _worker(s, emp_no)
    return {g.group_cd for g in s.scalars(select(SyUserGroup).join(
        SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq).where(SyUserGroupMember.worker_seq == w.worker_seq))}


# ---------------------------------------------------------------- 3.6 공장·작업반·조업시간·단말


def test_36_plants(db):  # 01 3.6: 생산 사업단위 P1·P2·P3만, POP 사용은 P1
    with db() as s:
        rows = {p.biz_unit_cd: p for p in s.scalars(select(MdPlant))}
        assert set(rows) >= {"P1", "P2", "P3"} and "S1" not in rows
        assert (rows["P1"].plant_name, rows["P1"].plant_abbr, rows["P1"].pop_use_yn) == ("본사·1공장", "P1", True)
        assert (rows["P2"].plant_name, rows["P2"].pop_use_yn) == ("2공장", False)
        assert (rows["P3"].plant_name, rows["P3"].pop_use_yn) == ("3공장", False)
        assert _n(s, MdPlant) == 3


def test_36_received_rows_are_marked_seed(db):  # 01 7.8: 수신본 견본은 if_request_id = SEED, 작성자 SYSTEM-ERP
    with db() as s:
        erp = system_user("SYSTEM-ERP", session=s)
        for model in (MdPlant, MdDept, MdCust, MdWh, MdItem, MdProc, MdRouting, MdRoutingStep, MdItemRouting, MdWorkcenter,
                      MdItemProcWc, MdInspItem, MdProcInspItem, MdDefectType, MdDefectCause, MdWorker):
            rows = list(s.scalars(select(model)))
            assert rows, model.__tablename__
            assert all(r.if_request_id == "SEED" and r.created_by == erp and not r.erp_deleted for r in rows), model.__tablename__


def test_36_shifts_p1(db):  # 01 3.6 조업구분: 주간 08~17(12~13), 야간 20~05(00~01)
    with db() as s:
        p1 = md.md_plant_of("P1", session=s)
        rows = {code_name: r for r in s.scalars(select(MdShift).where(MdShift.plant_seq == p1.plant_seq))
                for code_name in [core.code_name(r.shift_kind, session=s)]}
        assert set(rows) == {"주간", "야간"}
        d, n = rows["주간"], rows["야간"]
        assert (d.start_time.hour, d.end_time.hour, d.break1_from.hour, d.break1_to.hour, d.crosses_midnight) == (8, 17, 12, 13, False)
        assert (n.start_time.hour, n.end_time.hour, n.break1_from.hour, n.break1_to.hour, n.crosses_midnight) == (20, 5, 0, 1, True)
        assert d.valid_from == n.valid_from == date(2025, 12, 1)


def test_36_ten_crews_and_eleven_terminals(db):  # 01 3.6 작업반·단말 표
    with db() as s:
        crews = list(s.scalars(select(MdCrew).order_by(MdCrew.sort_order)))
        assert [c.crew_cd for c in crews] == [f"WC{n}-A" for n in (110, 120, 130, 140, 150, 151, 160, 170, 180, 190)]
        p1 = md.md_plant_of("P1", session=s)
        assert all(c.plant_seq == p1.plant_seq and c.use_yn for c in crews)
        assert all(core.code_name(c.input_kind, session=s) == "작업지시" and core.code_name(c.output_kind, session=s) == "단품"
                   for c in crews)
        for c in crews:  # 작업반코드의 앞이 워크센터코드
            assert md.md_wc(c.wc_seq, session=s).wc_cd == c.crew_cd[:-2]
        assert [c.crew_name for c in crews][:2] == ["절단 작업장 A반", "벤딩·성형 작업장 A반"]
        terms = list(s.scalars(select(SyPopTerminal).order_by(SyPopTerminal.term_no)))
        assert [t.term_no for t in terms] == [f"POP-P1-{n:03d}" for n in range(1, 12)]
        by_crew = {}
        for t in terms:
            by_crew.setdefault(s.get(MdCrew, t.crew_seq).crew_cd, []).append(t.term_no)
        assert by_crew["WC150-A"] == ["POP-P1-005", "POP-P1-006"]  # 용접 1작업장은 두 대
        assert by_crew["WC151-A"] == ["POP-P1-007"] and by_crew["WC170-A"] == ["POP-P1-009"]
        assert sum(len(v) for v in by_crew.values()) == 11 and len(by_crew) == 10
        assert all(core.code_name(t.status, session=s) == "사용" and t.plant_seq == p1.plant_seq for t in terms)
        assert all(len(t.term_key_hash) == 64 and t.enroll_code_hash is None for t in terms)  # 키 원문은 없다
        loc = {t.term_no: t.location for t in terms}
        assert loc["POP-P1-005"] == "용접 1작업장 동쪽 기둥" and loc["POP-P1-006"] == "용접 1작업장 서쪽 기둥"
        assert loc["POP-P1-009"] == "판독실"


def test_36_wc150_two_shift_pattern(db):  # 01 3.6·7.16: WC150-A는 2026-12-18 ~ 02-28 2교대(CU-001, 등록 오세훈 2026-12-15)
    with db() as s:
        c = core.crew_get("WC150-A", session=s)
        rows = list(s.scalars(select(MdCrewShift)))
        assert len(rows) == 1  # 다른 작업반은 패턴 행이 없다(기본 1교대)
        r = rows[0]
        assert r.crew_seq == c.crew_seq and (r.from_date, r.to_date) == (date(2026, 12, 18), date(2027, 1, 31))
        assert core.code_name(r.pattern, session=s) == "2교대(주간·야간)"
        assert r.reason == "Catch-Up 용접 2교대 편성" and r.ref_text == "CU-001"
        sehun = s.scalars(select(SyUser).where(SyUser.user_id == "170031")).one()
        assert r.created_by == sehun.user_seq and r.created_at == datetime(2026, 12, 15, 9, 0)


def test_36_foreman_and_members(db):  # 01 7.16: 박서준이 WC150-A 반장, 명단
    with db() as s:
        c = core.crew_get("WC150-A", session=s)
        leader = core.crew_leader(c.crew_seq, session=s)
        seojun = _worker(s, "190027")
        assert leader["worker_seq"] == seojun.worker_seq and leader["user_seq"] is not None
        names = {m["worker_seq"]: m["is_primary"] for m in core.crew_members(c.crew_seq, date(2026, 12, 18), session=s)}
        assert names == {seojun.worker_seq: True, _worker(s, "X250031").worker_seq: True}
        c151 = core.crew_get("WC151-A", session=s)
        assert {m["worker_seq"] for m in core.crew_members(c151.crew_seq, date(2026, 12, 18), session=s)} == {
            _worker(s, "160022").worker_seq, _worker(s, "180041").worker_seq}
        c170 = core.crew_get("WC170-A", session=s)
        assert _worker(s, "210044").worker_seq in {m["worker_seq"] for m in core.crew_members(c170.crew_seq, date(2026, 12, 18), session=s)}
        assert [core.crew_leader(core.crew_get(f"WC{n}-A", session=s).crew_seq, session=s)
                for n in (110, 120, 130, 140, 151, 160, 170, 180, 190)] == [None] * 9  # 문서가 반장을 정하지 않았다


# ---------------------------------------------------------------- 개요 10.1 · 7.16 사람


PEOPLE = {  # 사번: (이름, 부서코드, 그룹, 관리 화면 계정, POP 사용)
    "170031": ("오세훈", "D610", {"PRODCTL"}, True, False),
    "190027": ("박서준", "D630", {"FOREMAN", "WORKER"}, True, True),
    "X250031": ("송지호", "D630", {"WORKER"}, False, True),
    "160022": ("임도현", "D630", {"WORKER"}, False, True),
    "180041": ("장하준", "D630", {"WORKER"}, False, True),
    "210044": ("최유진", "D720", {"INSPECTOR"}, True, True),
    "090014": ("강태민", "D710", {"QAMGR"}, True, False),
    "130027": ("윤가람", "D710", {"WELDENG"}, True, False),
    "150012": ("김도윤", "D310", {"VIEWER"}, True, False),
    "120015": ("서동민", "D130", {"SYSADMIN"}, True, False),
    "110008": ("윤가영", "D130", {"AUDIT"}, True, False),
}


def test_101_people_groups_accounts(db):  # 개요 10.1, 01 7.16 작업자와 계정
    with db() as s:
        for no, (name, dept, groups, account, pop) in PEOPLE.items():
            w = _worker(s, no)
            assert (w.worker_name, w.dept_cd, w.work_dept_cd, w.pop_yn) == (name, dept, dept, pop), no
            assert _groups(s, no) == groups, no
            u = s.scalars(select(SyUser).where(SyUser.user_id == no)).first()
            assert (u is not None) == account, no
            if u:
                assert u.worker_seq == w.worker_seq and core.code_name(u.user_status, session=s) == "영구사용"
            assert md.worker_active(w.worker_seq, date(2026, 12, 18), session=s), no
        assert md.md_plant_of("P1", session=s).plant_seq == _worker(s, "190027").plant_seq


def test_101_songjiho_is_external_with_company(db):  # 개요 10.1·7.16: 송지호는 외부직원, 소속업체 한울산업(주), 계약 2025-03-01 ~ 2027-02-28
    with db() as s:
        w = _worker(s, "X250031")
        assert core.code_name(w.emp_kind, session=s) == "외부사원" and core.code_name(w.employ_type, session=s) == "소속외근로자"
        cust = s.get(MdCust, w.cust_seq)
        assert cust.cust_name == "한울산업(주)" and cust.cust_cd == "C00006"
        assert (w.contract_from, w.contract_to) == (date(2025, 3, 1), date(2027, 2, 28))
        assert md.worker_active(w.worker_seq, date(2027, 2, 28), session=s)
        assert not md.worker_active(w.worker_seq, date(2027, 3, 1), session=s)
        assert [g.group_cd for g in effective_groups(w.worker_seq, session=s)] == ["WORKER"]  # 외부직원 허용 그룹
        assert _worker(s, "190027").cust_seq is None


def test_101_rt_contractor_worker(db):  # 7.16: RT 촬영 협력사 직원은 외부직원으로 WC170-A 명단과 WORKER 그룹
    with db() as s:
        w = _worker(s, "X260001")
        assert core.code_name(w.emp_kind, session=s) == "외부사원" and s.get(MdCust, w.cust_seq).cust_name == "한결비파괴검사(주)"
        assert _groups(s, "X260001") == {"WORKER"} and w.pop_yn
        c = core.crew_get("WC170-A", session=s)
        assert w.worker_seq in {m["worker_seq"] for m in core.crew_members(c.crew_seq, date(2026, 12, 18), session=s)}


def test_101_demo_login_and_pin(db, login_as):  # 7.16: 관리 화면 계정은 사번이 ID, 시연 비밀번호. PIN은 POP 사용 작업자만
    for no in ("170031", "190027", "210044", "090014"):
        login_as(no, DEMO_PASSWORD)  # do_login이 200을 확인한다
    with db() as s:
        pins = {w.emp_no: p for w in s.scalars(select(MdWorker)) for p in [s.get(SyWorkerPin, w.worker_seq)] if p}
        assert set(pins) == {"190027", "X250031", "160022", "180041", "210044", "X260001"}
        assert all(verify_password(p.pin_hash, DEMO_PIN) and core.code_name(p.pin_type, session=s) == "인증" and p.fail_count == 0
                   for p in pins.values())
        assert DEMO_PIN != "250031" and len(DEMO_PIN) == 6 and DEMO_PIN.isdigit()
        assert not any(_worker(s, no).emp_no.endswith(DEMO_PIN) for no in PEOPLE)  # PIN 규칙: 사번 끝 6자리 아님


def test_101_grade_ceilings(db):  # 7.16 등급 상한: 오세훈·박서준 대외비, 송지호 사내, 강태민·윤가람 통제기술
    with db() as s:
        for no, grade in (("170031", "대외비"), ("190027", "대외비"), ("X250031", "사내"), ("210044", "대외비"),
                          ("090014", "통제기술"), ("130027", "통제기술")):
            assert core.grade_ceiling(_worker(s, no).worker_seq, session=s) == code("1511", grade, session=s), no


def test_83_p1_plant_auth_rows(db):  # 8.3: 모든 그룹 P1 읽기·쓰기 — 공장 P1이 생긴 뒤 ORDER 299가 넣는다
    with db() as s:
        p1 = md.md_plant_of("P1", session=s)
        rows = list(s.scalars(select(SyDataAuth).where(SyDataAuth.plant_seq == p1.plant_seq)))
        assert len(rows) == 9 and all(r.can_read and r.can_write for r in rows)
        sehun = _worker(s, "170031").worker_seq
        assert core.data_scope(sehun, "공장", session=s) == {"read": [p1.plant_seq], "write": [p1.plant_seq]}


# ---------------------------------------------------------------- 7.8 공정흐름·ERP 04 3.3~3.6


def test_78_procs_and_routings(db):  # ERP 04 3.3·3.4, 01 7.8: 공정 P10~P90, 공정흐름유형 6개, CWELD·HWELD
    with db() as s:
        procs = list(s.scalars(select(MdProc).order_by(MdProc.proc_cd)))
        assert [p.proc_cd for p in procs] == [f"P{n}" for n in range(10, 100, 10)]
        assert [p.proc_name for p in procs] == ["절단", "성형·벤딩", "핀튜브", "조립", "용접", "열처리", "비파괴검사", "수압시험", "도장·포장"]
        assert all(p.is_proc_insp for p in procs) and [p.proc_cd for p in procs if p.is_last_default] == ["P90"]
        assert _n(s, MdRouting) == 6
        cw = md.md_routing_by_cd("CWELD", "01", session=s)
        assert [(x["step_no"], x["proc_cd"], x["is_last"]) for x in cw["steps"]] == [(10, "P50", False), (20, "P70", True)]
        hw = md.md_routing_by_cd("HWELD", "01", session=s)
        assert [(x["step_no"], x["proc_cd"], x["is_last"]) for x in hw["steps"]] == [(10, "P50", True)]
        assert cw["routing_name"] == "코일 원주 용접" and hw["routing_name"] == "헤더 용접"
        harp = md.md_routing_by_cd("HARP", "01", session=s)
        assert [x["proc_cd"] for x in harp["steps"]] == ["P10", "P30", "P20", "P40", "P50", "P70", "P60", "P80", "P90"]
        drum = md.md_routing_by_cd("DRUM", "01", session=s)  # 같은 공정이 두 번(P70) — step_no로 구분
        assert [x["proc_cd"] for x in drum["steps"]].count("P70") == 2 and len({x["step_no"] for x in drum["steps"]}) == 9
        assert md.md_routing_by_cd("HEADER", session=s)["steps"][-1]["proc_cd"] == "P60"
        assert md.md_routing_by_cd("MODULE", session=s)["steps"][0]["proc_cd"] == "P40"


def test_78_workcenters(db):  # ERP 04 3.5: 워크센터 10개, WC170은 사내외주(한결비파괴검사)
    with db() as s:
        wcs = list(s.scalars(select(MdWorkcenter).order_by(MdWorkcenter.wc_cd)))
        assert [w.wc_cd for w in wcs] == ["WC110", "WC120", "WC130", "WC140", "WC150", "WC151", "WC160", "WC170", "WC180", "WC190"]
        p1 = md.md_plant_of("P1", session=s)
        assert all(w.plant_seq == p1.plant_seq and w.use_yn for w in wcs)
        kinds = {w.wc_cd: core.code_name(w.wc_kind, session=s) for w in wcs}
        assert kinds["WC170"] == "사내외주" and [k for k, v in kinds.items() if v == "사내외주"] == ["WC170"]
        assert s.get(MdCust, md.md_wc("WC170", session=s).os_cust_seq).cust_name == "한결비파괴검사(주)"
        assert md.md_wc("WC150", session=s).prod_dept_cd == "D630" and md.md_wc("WC180", session=s).prod_dept_cd == "D710"


def test_78_item_set_routings_and_default_wc(db):  # 01 7.8·7.16: 2호기 품목 셋의 공정흐름과 기본 워크센터
    with db() as s:
        expected = {
            "HRS-260202-001-02-HPSH": ("CWELD", [(10, "WC150"), (20, "WC170")]),
            "HRS-260202-001-02-HPEV": ("CWELD", [(10, "WC150"), (20, "WC170")]),
            "HRS-260202-001-02-HPHD": ("HWELD", [(10, "WC150")]),
        }
        for no, (rcd, flows) in expected.items():
            item = md.md_item(no, session=s)
            r = md.md_routing(item.item_seq, session=s)
            assert (r["routing_cd"], r["routing_rev"]) == (rcd, "01"), no
            for step_no, wc_cd in flows:
                cand = md.md_item_proc_wc(item.item_seq, r["routing_seq"], step_no, session=s)
                assert [(c["wc_cd"], c["is_default"]) for c in cand] == [(wc_cd, True)], (no, step_no)
            assert md.md_item_proc_wc(item.item_seq, r["routing_seq"], 30, session=s) == []
            assert md.md_routing(item.item_seq, rcd, "01", session=s)["routing_seq"] == r["routing_seq"]
            assert md.md_routing(item.item_seq, "HARP", session=s) is None  # 걸리지 않은 유형


def test_71_item_set_attributes(db):  # 개요 10.2·7.16: 2호기 품목 셋의 이름·프로젝트·등급·약호 (호기순번은 호기품목만 가진다 — ERP 01 `unit_order`)
    with db() as s:
        for tail, name, abbr in (("HPSH", "[2호기] 고압 과열기 코일", "HPSH"), ("HPEV", "[2호기] 고압 증발기 코일", "HPEV"),
                                 ("HPHD", "[2호기] 고압 헤더 조립체", "HPHD")):
            it = md.md_item(f"HRS-260202-001-02-{tail}", session=s)
            assert (it.item_name, it.item_abbr, it.erp_pjt_no, it.unit_order) == (name, abbr, "HRS-260202-001", None)
            assert core.code_name(it.sec_grade, session=s) == "대외비" and core.code_name(it.data_origin, session=s) == "자사"
        assert md.md_item("HRS-260202-001-02-HPEV", session=s).drawing_no == "D-HRS260202-HPEV-001"
        assert md.md_item("HRS-260202-001-02-HPHD", session=s).drawing_no == "D-HRS260202-HPHD-001"  # ERP가 보내는 값
        assert md.md_item("HRS-260202-001-01-HPDR", session=s).drawing_no is None
        # 7.16 약호 문단: 1·3·4호기는 호기를 담는다
        abbrs = {md.md_item(f"HRS-260202-001-{u:02d}-{t}", session=s).item_abbr for u, t in
                 ((1, "HPEV"), (1, "HPSH"), (1, "HPDR"), (3, "HPEV"), (3, "HPSH"), (4, "HPEV"), (4, "HPSH"))}
        assert abbrs == {"HPEV1", "HPSH1", "HPDR1", "HPEV3", "HPSH3", "HPEV4", "HPSH4"}
        # 도면 견본의 품목: HPEV·HPSH가 호기 1~4마다 있다
        assert all(md.md_item(f"HRS-260202-001-{u:02d}-{t}", session=s) for u in range(1, 5) for t in ("HPEV", "HPSH"))
        assert md.md_item("RM-TB-210A1-3832", session=s).material == "SA-210 Gr.A1"
        assert md.md_item("RM-TB-213T22-3840", session=s).item_name == "보일러 튜브"
        assert _n(s, MdItem) == 14 and _n(s, MdBom) == 0  # BOM은 표준품만 온다


def test_36_inspection_seed(db):  # ERP 04 3.6: 검사항목 15, 불량유형 9, 불량원인 7, 공정별검사항목
    with db() as s:
        assert (_n(s, MdInspItem), _n(s, MdDefectType), _n(s, MdDefectCause)) == (15, 9, 7)
        assert md.md_insp_item("RT", session=s).insp_item_name == "방사선투과(RT)" and md.md_insp_item("DIM", session=s).judge_kind == "N"
        dt = md.md_defect_type("DT03", session=s)
        assert dt.defect_type_name == "융합불량" and s.get(MdInspItem, dt.insp_item_seq).insp_item_cd == "RT"
        assert md.md_defect_cause("DC03", session=s).defect_cause_name == "예열 부족"
        p70 = md.md_proc("P70", session=s)
        rows = md.md_proc_insp_items(p70.proc_seq, session=s)
        assert [r["insp_item_cd"] for r in rows] == ["RT", "UT", "MT", "PT"] and {r["insp_party_name"] for r in rows} == {"자체"}
        assert [r["is_required"] for r in rows] == [True, False, False, False]  # P70은 RT만 필수(대조 문서 4절 16번)
        p80 = md.md_proc_insp_items(md.md_proc("P80", session=s).proc_seq, session=s)
        assert [(r["insp_item_cd"], r["insp_party_name"], r["witness_name"], r["is_required"]) for r in p80] == [
            ("HYDRO", "공인검사원", "H", True)]


def test_92_customers_and_warehouses(db):  # 01 9.2: 외주처 + 사내협력사·검사용역 + 외부직원 소속업체만 받는다
    with db() as s:
        custs = {c.cust_name: c for c in s.scalars(select(MdCust))}
        assert set(custs) == {"대성정밀(주)", "한결비파괴검사(주)", "한울산업(주)"}
        assert core.code_name(custs["한울산업(주)"].cust_class, session=s) == "사내협력사"
        assert core.code_name(custs["한결비파괴검사(주)"].cust_class, session=s) == "검사용역"
        assert all(len(c.biz_reg_no) == 10 and c.biz_reg_no.startswith("99999") for c in custs.values())
        assert core.code_name(custs["한결비파괴검사(주)"].trade_status, session=s) == "거래중"
        assert _n(s, MdWh) == 12 and _n(s, MdDept) == 21
        assert md.md_wh("P1-MAT", session=s).wh_name == "본사·1공장 자재창고"
        assert md.md_wh("P2-NG", session=s).plant_seq == md.md_plant_of("P2", session=s).plant_seq
        os_wh = md.md_wh("P3-OS01", session=s)
        assert core.code_name(os_wh.wh_type, session=s) == "외주처창고" and os_wh.os_cust_seq == custs["대성정밀(주)"].cust_seq
        d = {x.dept_cd: x for x in s.scalars(select(MdDept))}
        assert d["D630"].dept_name == "용접팀" and d["D630"].up_dept_cd == "D600" and d["D210"].biz_unit_cd == "S1"
