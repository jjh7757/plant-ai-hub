"""상대 시스템(PMS·MES·그룹웨어)이 실제로 보낸 통지의 견본(`erp/demo/fixture/*.json`)과 ERP 시연 seed가 어긋나지 않는지 본다
(`erp/demo/peer.py`).

1. 견본의 통지가 하나도 빠짐없이 시연 seed에서 받아졌고(수신 기록 `util.RECEIVED`), 받은 본문이 견본과 같다.
2. 시연 단계 파일이 **손으로 지은** 본문이 견본과 값이 같다(둘 다 가진 칸). 상대가 보내는 값이 바뀌어 견본을 다시 뽑았는데 단계 파일이 옛 값을 가지고 있으면 여기서 걸린다.
3. 견본의 통지를 ERP가 **한 번 더** 받아도 ERP 자료(연동 기록·송신 대기열 제외)가 달라지지 않는다.
4. PMS 진척 통지가 프로젝트진척보고 화면에 그 값으로 보인다.

견본을 다시 뽑는 법은 `plant/tools/refresh_fixtures.py` 머리말(한 번에 네 시스템의 견본을 뽑는다).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.db.engine import bind_session

from erp.db import Base
from erp.demo import peer, util
from erp.modules.pj.models import PjProgressReport, PjProgressReportRow, PjProject, PjReportPeriod

P1 = "HRS-260202-001"
FILES = {"PMS": ("IF-PMS-04", "IF-PMS-05"), "MES": ("IF-MES-03", "IF-MES-04", "IF-MES-05", "IF-MES-06", "IF-MES-07"), "GW": ("IF-GW-03",)}
ALL_IFS = [if_no for v in FILES.values() for if_no in v]


@pytest.fixture(scope="module")
def received(demo_template):
    """시연 seed가 받은 통지 기록(세션에 한 번 만든 시연 DB의 것)."""
    return list(util.RECEIVED)


def _fixture_rows():
    return [r for if_no in ALL_IFS for r in peer.rows(if_no)]


def test_fixture_is_the_peers_queue():
    """견본의 건수: 상대 시연 DB 대기열의 보냄 건(PMS 04·05, MES 03~07, 그룹웨어 03)."""
    by = {if_no: len(peer.rows(if_no)) for if_no in ALL_IFS}
    # MES: 2026-12-11부터 1호기·P2의 11월 실적 22건·노무 48건·자주검사 4건·식별 확인 3건·생산입고 대상 1건·자재투입 1건이 더해졌다.
    # D(12-18) 아침 RT 판독 장면의 촬영 실적 `WR202612180001`(실적 1건·노무 1건)도 들어 있다(시연 seed `d86_jan.py`가 견본 그대로 받는다)
    assert by == {"IF-PMS-04": 2, "IF-PMS-05": 45, "IF-MES-03": 65, "IF-MES-04": 96, "IF-MES-05": 10, "IF-MES-06": 3, "IF-MES-07": 11,
                  "IF-GW-03": 96}


# ---------------------------------------------------------------- 1. 빠짐없이 받았다

def test_every_fixture_notice_was_received_with_the_peers_body(received):
    """견본의 통지마다 (인터페이스, 키)가 같은 수신 기록이 하나 있고 그 본문이 견본의 본문이다."""
    got: dict[tuple, list[dict]] = {}
    for rec in received:
        if rec["from_fixture"]:
            got.setdefault((rec["if_no"], rec["key"]), []).append(rec)
    missing, wrong = [], []
    for r in _fixture_rows():
        k = peer.key_of(r["if_no"], r["payload"])
        recs = got.get((r["if_no"], k), [])
        if len(recs) != 1:
            missing.append((r["if_no"], k, len(recs)))
        elif recs[0]["payload"] != r["payload"]:
            wrong.append((r["if_no"], k))
    assert not missing, f"시연 seed가 받지 않았거나 두 번 받은 상대 통지 {len(missing)}건: {missing[:5]}"
    assert not wrong, wrong[:5]
    assert sum(len(v) for v in got.values()) == len(_fixture_rows())


def test_fixture_notices_were_received_soon_after_the_peer_sent_them(received):
    """받은 시각은 상대가 쌓은 시각(`created_at`) 이후, 2분 안이다(받는 데 걸리는 시간)."""
    by_key = {(r["if_no"], peer.key_of(r["if_no"], r["payload"])): r for r in _fixture_rows()}
    late = []
    for rec in received:
        if not rec["from_fixture"]:
            continue
        sent = datetime.fromisoformat(by_key[(rec["if_no"], rec["key"])]["created_at"][:19])
        lag = rec["at"] - sent
        if not timedelta(0) <= lag <= timedelta(minutes=2):
            late.append((rec["if_no"], rec["key"], str(sent), str(rec["at"])))
    assert not late, late[:8]


def test_notices_the_peer_never_sent_are_the_known_ones(received):
    """견본에 없는데 ERP 시연 seed가 지어서 받은 통지(상대 시연 DB에 그 일이 없다)를 못 박는다. 늘어나면 상대 seed와 맞출 것이 생긴 것이다.

    - 없다. IF-MES-03·04·07: 1호기·P2 작업지시의 실적 22건·작업자별 48건·자주검사(`QI-2026-01538`~`01541`)도 MES 시연 seed(`pp/seed/s897_demo_dec.py`)가
      만들고 ERP는 견본으로 받는다(2026-12-11 반영. 전에는 ERP가 그 70건과 `QI-2026-01541`을 지어 받았다)
    - IF-GW-03은 없다: 그룹웨어 시연 seed가 ERP 결재 문서 전부(구매품의 9건·전표 12건 포함 25건)를 만들고, ERP는 그 이벤트 96건(프로젝트 전표의 PM 협조 3건 포함)을 모두 견본으로 받는다
    """
    own = [r for r in received if not r["from_fixture"] and r["if_no"] in ALL_IFS]
    count: dict[str, int] = {}
    for r in own:
        count[r["if_no"]] = count.get(r["if_no"], 0) + 1
    assert count == {}, count
    got = {r["payload"]["result_no"] for r in received if r["from_fixture"] and r["if_no"] == "IF-MES-03"
           and r["payload"]["wo_no"] in ("202610240001", "202610260001", "202610260002", "202610260003", "202610260004")}
    assert len(got) == 22, len(got)


# ---------------------------------------------------------------- 2. 단계 파일이 지은 본문과 견본의 값

def test_hand_made_bodies_agree_with_the_fixture(received):
    """단계 파일이 지은 본문(`own`)과 견본이 둘 다 가진 칸에서 값이 같다. 숫자는 소수 5자리 끝수(`labor_hr` 합 7.66666 ↔ 7.66667) 안쪽이면 같다.
    단계 파일이 비워 둔 칸(`lot_no` 등)은 견본이 채우고, 견본이 더 가진 칸(`report_no`·`witness_kind` 등)은 받을 때 견본의 값이 쓰인다."""
    bad = []
    for rec in received:
        if rec["from_fixture"] and rec["own"] is not rec["payload"]:
            d = peer.differences(rec["own"], rec["payload"])
            if d:
                bad.append((rec["if_no"], rec["key"], d[:3]))
    assert not bad, f"단계 파일이 지은 본문이 상대의 실제 본문과 다른 값 {len(bad)}건: {bad[:5]}"


# ---------------------------------------------------------------- 3. 한 번 더 받아도 달라지지 않는다

# 비교에서 뺀다: 수신·송신의 흔적(연동 기록, 마감된 달의 보류가 쌓는 송신 대기열), 매번 바뀌는 시각·작업자 칸.
SKIP_TABLES = ("if_log", "if_outbox", "sy_job_run", "sy_audit", "sy_change_log", "sy_data_change", "sy_access_log", "sy_api_log")
SKIP_COLS = {"updated_at", "updated_by", "recv_at", "last_recv_changed_at"}


def _snapshot(s) -> dict[str, dict[tuple, tuple]]:
    snap: dict[str, dict[tuple, tuple]] = {}
    for t in Base.metadata.sorted_tables:
        if t.name.startswith(SKIP_TABLES):
            continue
        cols = [c.name for c in t.columns if c.name not in SKIP_COLS]
        pk = [c.name for c in t.primary_key.columns] or cols[:1]
        rows = {}
        for r in s.execute(select(*[t.c[n] for n in cols])).all():
            m = dict(zip(cols, r))
            rows[tuple(m[k] for k in pk if k in m)] = tuple(r)
        snap[t.name] = rows
    return snap


def _replay(s) -> list[tuple[str, str, str, str | None]]:
    """견본의 통지를 상대 대기열 순서(`seq`, 시스템별)대로 한 번 더 받는다. (인터페이스, 키, 결과 요약, 보류 이유)를 돌려준다."""
    out = []
    at = datetime(2026, 12, 18, 14, 0, 0)
    for system, ifs in FILES.items():
        rows = sorted((r for if_no in ifs for r in peer.rows(if_no)), key=lambda r: r["seq"])  # PMS는 BL00·BL01 사이에 진척 통지가 끼어 온다
        for r in rows:
            at += timedelta(seconds=1)
            res = util.receive(s, r["if_no"], r["payload"], account_id=peer.account_of(r["if_no"]), at=at, path=peer.path_of(r))
            out.append((r["if_no"], str(r["if_key"]), f"처리 {res.processed} 건너뜀 {res.skipped} 보류 {res.held} 오류 {len(res.errors)}",
                        res.extra.get("hold_reason")))
    return out


def test_receiving_the_peers_notices_again_changes_nothing(demo_db):
    """상대가 실제로 보낸 통지를 전부 한 번 더 ERP로 받아도(시연 DB에 이미 들어 있다) ERP 자료가 달라지지 않는다.

    마감된 달(2026-11)의 노무실적·자재투입은 `생산실적마감 202611`로 **보류**된다(받는 처리가 정한다. 실제 수신이면 송신 대기열에 받음·보류 행이
    쌓이지만 시연 seed의 `util.receive`는 남기지 않는다). 보류된 것이 마감된 달의 것뿐임을 아래에서 본다. 연동 기록·송신 대기열은 비교에서 뺀다."""
    with demo_db() as s:
        before = _snapshot(s)
        with ctxmod.use(user_seq=None, actor_kind="system", actor_label="시연 seed"), bind_session(s):
            results = _replay(s)
        after = _snapshot(s)
        s.rollback()
    errors = [x for x in results if not x[2].endswith(" 오류 0")]
    assert not errors, errors[:5]
    assert len(results) == len(_fixture_rows())
    changes = []
    for name in before:
        b, a = before[name], after[name]
        for k in a.keys() - b.keys():
            changes.append(("추가", name, k))
        for k in b.keys() - a.keys():
            changes.append(("삭제", name, k))
        for k in a.keys() & b.keys():
            if a[k] != b[k]:
                changes.append(("변경", name, k, [(x, y) for x, y in zip(b[k], a[k]) if x != y][:3]))
    assert not changes, f"한 번 더 받았더니 ERP 자료가 달라졌습니다 {len(changes)}건: {changes[:6]}"
    # 보류는 마감된 달(11월)의 노무실적(IF-MES-04)·생산입고 대상(IF-MES-05, 1호기 11-10)·자재투입(IF-MES-06)뿐이다(생산실적 IF-MES-03은 실적번호 순번이 같아 건너뛴다)
    held = [x for x in results if x[3]]
    assert {x[3] for x in held} == {"생산실적마감 202611"}, held[:3]
    assert {x[0] for x in held} == {"IF-MES-04", "IF-MES-05", "IF-MES-06"}, {x[0] for x in held}


# ---------------------------------------------------------------- 4. 진척 통지가 화면에 보인다

def test_progress_reports_from_pms_are_in_the_progress_screen(demo_db, demo_login):
    """PMS 진척 통지 45건 → 보고차수 22개, 보고서 22건·줄 89건. 화면(`FrmWPJProgress`)이 마지막으로 받은 값을 보인다."""
    rows = [r["payload"] for r in peer.rows("IF-PMS-05")]
    periods = sorted({p["period_no"] for p in rows})
    assert len(periods) == 22
    with demo_db() as s:
        p1 = s.scalars(select(PjProject).where(PjProject.pjt_no == P1, PjProject.is_current.is_(True))).one()
        reps = s.scalars(select(PjProgressReport).where(PjProgressReport.pjt_seq == p1.pjt_seq)).all()
        assert len(reps) == 22 and s.scalars(select(PjProgressReportRow)).all().__len__() == 89
        name = {x.period_seq: x.period_name for x in s.scalars(select(PjReportPeriod))}
        by_name = {name[r.period_seq]: r for r in reps}
        assert sorted(by_name) == periods
        # 보고차수마다: 그 차수의 마지막 통지(보고일·현재 STAGE·마감)와 그 통지가 보낸 줄들이 저장돼 있다
        last: dict[str, dict] = {}
        for p in rows:
            last[p["period_no"]] = p
        for per, p in last.items():
            rep = by_name[per]
            assert str(rep.report_date) == p["report_date"] and rep.current_stage == p["current_stage"], per
            assert rep.is_closed == bool(p["close_yn"]), per
            have = {x.wbs_key: x for x in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == rep.report_seq))}
            for row in p["rows"]:
                x = have[row["task_key"]]
                assert (float(x.prog_rate), float(x.plan_rate), bool(x.is_done)) == (float(row["rate"]), float(row["plan_rate"]), bool(row["done_yn"])), (per, row)
        seq = {k: v.report_seq for k, v in by_name.items()}
        pjt_seq = p1.pjt_seq
        want = {per: p for per, p in last.items()}
    c = demo_login("150012")
    for per in ("2026-06W", "2026-31W", "2026-51W"):  # 첫 차수·중간·마지막(시나리오를 한 달 앞당겨 원래 2026-10W·35W·2027-02W)
        r = c.post("/api/v1/pj/FrmWPJProgress/query", json={"cond": {"pjt_seq": pjt_seq, "period_seq": next(
            k for k, v in name_map(demo_db).items() if v == per)}})
        assert r.status_code == 200, r.text
        head = r.json()["head"]
        assert head["report_seq"] == seq[per] and head["recv_state"] == "수신"
        assert head["report_date"] == want[per]["report_date"] and head["current_stage"] == want[per]["current_stage"]
        # 머리의 진척률은 PMS가 보낸 프로젝트 진척률(%)이다
        assert float(head["prog_rate"]) == pytest.approx(want[per]["pjt_rate"], abs=0.005)
        sent = {x["task_key"]: x for x in want[per]["rows"]}
        shown = {x["wbs_key"]: x for x in r.json()["sheets"]["rows"]["rows"] if x["wbs_key"] in sent}
        assert set(shown) == set(sent)
        leaves = {k: x for k, x in shown.items() if not x["is_summary"]}  # 요약 행(하위가 있는 작업)은 화면이 하위의 가중평균으로 다시 계산한다(7.5절)
        assert leaves
        for k, x in leaves.items():
            assert float(x["prog_rate"]) == pytest.approx(sent[k]["rate"], abs=0.005), (per, k)
            assert bool(x["is_done"]) == bool(sent[k]["done_yn"]) or float(sent[k]["rate"]) >= 100, (per, k)


def name_map(demo_db) -> dict[int, str]:
    with demo_db() as s:
        return {x.period_seq: x.period_name for x in s.scalars(select(PjReportPeriod))}


def test_fixture_json_is_valid_and_ordered():
    """견본 파일 자체: 상대 대기열 순서(`seq`)가 겹치지 않고 본문이 객체다."""
    for name in peer.FILES:
        rows = json.loads((peer.FIXTURE_DIR / name).read_text(encoding="utf-8"))
        assert [r["seq"] for r in rows] == sorted({r["seq"] for r in rows})
        assert all(isinstance(r["payload"], dict) for r in rows)


# ---------------------------------------------------------------- 받은 결과가 ERP 자료로 남는다

def test_peer_notices_leave_their_marks_in_erp(demo_db):
    """실제 연동으로 처음 받았을 때 ERP에 더 생겼던 것(진척보고 외)이 이제 시연 seed에 이미 있다."""
    from erp.modules.hr.models import HrEmp
    from erp.modules.pd.models import PdMatInput, PdWorkResult
    from erp.modules.qc.models import QcProcInsp, QcProcInspSeq

    with demo_db() as s:
        # 과열기 코일 0002의 생산입고 대상 통지(IF-MES-05 prod-in-targets): 순번 1
        wr = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == "WR202612080003")).one()
        assert wr.mes_in_seq_no == 1
        # 과열기 비파괴검사 묶음 QI-2026-00088(RT·UT·MT·PT 네 줄, 순번 1)
        rows = s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == "QI-2026-00088")).all()
        assert len(rows) == 4 and {r.insp_date.isoformat() for r in rows} == {"2026-12-08"}
        assert len(s.scalars(select(QcProcInspSeq).where(QcProcInspSeq.mes_insp_no == "QI-2026-00088")).all()) == 1
        # 11월 자재투입 세 건(IF-MES-06): 2호기 튜브 둘, 1호기 보강판(강판 식별표 `MI202611040001` 16 TON, 11-04)
        assert len(s.scalars(select(PdMatInput)).all()) == 3
        # 사원 사내전화(ERP가 원천): 그룹웨어 조직 동기화가 지우지 않는다
        tel = {e.emp_no: e.office_tel for e in s.scalars(select(HrEmp)) if e.office_tel}
        assert tel == {"190027": "1631", "160022": "1632", "180041": "1633", "X250031": "1640"}
