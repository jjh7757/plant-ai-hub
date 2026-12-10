"""05 부적합의 예약 작업과 일일 알림 — MES 05 4.5절, 7.14절(`NC.WATCH`), 7.18절(`QI.DAILY` 5번), 7.19절(`NC-DECIDE-DUE`·`NC-AGED`), 7.16절(OOT 후속 `부적합`).

| 무엇 | 등록 |
|---|---|
| `NC.WATCH`(간격 10분) | `@job("NC.WATCH")` → `ncr_services.watch_run` — 04 보수 상태를 읽어 보수중·재검사대기(IF-MES-07·`NC-RETEST`·재검사 요청), 재검사 판정 반영 |
| `QI.DAILY` 단계 60 | `register_daily_step(60, "부적합 결정 기한·장기 미결", …)` — 7.18절 5: 세기만 하고 실행 기록에 남긴다 |
| `NC-DECIDE-DUE` | `@nt_extractor` `nc_ext_due`: 세부 `결정대기`(번호 있음, 상태 발행·처리중)로 `nc.decide_due_days`가 지남. dedup = 부적합번호 + 결정대기 진입일 |
| `NC-AGED` | `@nt_extractor` `nc_ext_aged`: 발행 뒤 `nc.aged_days`가 지난 미결. dedup = 부적합번호 + 경과 단계(14일마다 한 번 — 정함) |
| 05-15 영향 조사 `부적합` | `register_oot_followup("부적합", …)` — 대상 = 차지(PWHT) 또는 품목, 발견경로 `기타`, **초안**(정함: 품질책임자가 05-10에서 확인·발행) |
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ...nt.services import nt_extractor
from ...qi.common import group_users
from ...qi.jobs.daily import register_daily_step
from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import code, env_int
from .. import ncr_services as ns
from ..models import NcNcr


@job("NC.WATCH")
def nc_watch_job(ctx: JobContext) -> JobResult:
    r = ns.watch_run(session=ctx.session)
    return JobResult(processed=r["processed"], warnings=r["warnings"], errors=r.get("errors", 0), detail=r["detail"])


def decide_since(n: NcNcr, s: Session) -> date | None:
    """결정을 기다리기 시작한 날: 상태 `발행`이면 발행일, 처리중(재검사 불합격·재개·처리유형 변경 뒤)이면 가장 최근에 세부 `결정대기`로 들어온 이력의 날."""
    from ..models import NcNcrHist

    if n.status == code("6036", "발행", session=s):
        return n.issue_date
    h = s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq, NcNcrHist.to_step == n.detail_step, NcNcrHist.from_step != n.detail_step)
                  .order_by(NcNcrHist.hist_seq.desc())).first()
    return h.at.date() if h is not None else n.issue_date


def due_ncrs(base: date, s: Session) -> list[NcNcr]:
    """7.18절 5 앞: 결정을 기다린 지 `nc.decide_due_days`일이 지난 세부 `결정대기` 부적합(번호 있음) — 발행 직후뿐 아니라 재검사 불합격·재개·처리유형 변경 뒤
    `처리중`/`결정대기`도 센다(기준일은 `decide_since`)."""
    days = env_int("nc.decide_due_days", 2, session=s)
    q = select(NcNcr).where(NcNcr.ncr_no.is_not(None), NcNcr.detail_step == code("5515", "결정대기", session=s), NcNcr.status.is_not(None))
    out = []
    for n in s.scalars(q.order_by(NcNcr.issue_date, NcNcr.ncr_seq)):
        d0 = decide_since(n, s)
        if d0 and (base - d0).days > days:
            out.append(n)
    return out


def aged_ncrs(base: date, s: Session) -> list[NcNcr]:
    """7.18절 5 뒤: 발행 뒤 `nc.aged_days`일이 지난 미결 부적합."""
    days = env_int("nc.aged_days", 14, session=s)
    closed = code("6036", "종결", session=s)
    q = select(NcNcr).where(NcNcr.ncr_no.is_not(None), NcNcr.status.is_not(None), NcNcr.status != closed)
    return [n for n in s.scalars(q.order_by(NcNcr.issue_date, NcNcr.ncr_seq)) if n.issue_date and (base - n.issue_date).days >= days]


def _step_ncr(ctx: JobContext) -> dict:
    d, a = due_ncrs(ctx.base_date, ctx.session), aged_ncrs(ctx.base_date, ctx.session)
    return {"processed": len(d) + len(a), "warnings": len(d) + len(a), "detail": f"결정 기한 지난 부적합 {len(d)}건, 오래된 미결 부적합 {len(a)}건"}


register_daily_step(60, "부적합 결정 기한·장기 미결", _step_ncr)


def _target(n: NcNcr) -> dict:
    return {"plant_seq": n.plant_seq, "ref_table": "nc_ncr", "ref_seq": n.ncr_seq, "sec_grade": n.sec_grade}


@nt_extractor("NC-DECIDE-DUE")
def nc_ext_due(base_date):
    s = current_session()
    out = []
    for n in due_ncrs(base_date, s):
        r = group_users("QAMGR", n.plant_seq, s)
        if r:
            d0 = decide_since(n, s)
            out.append((r, _target(n), {"ncr_no": n.ncr_no, "days": (base_date - d0).days}, f"NCR-DUE:{n.ncr_no}:{d0}", None, f"NCR:{n.ncr_no}"))
    return out


@nt_extractor("NC-AGED")
def nc_ext_aged(base_date):
    s = current_session()
    days = env_int("nc.aged_days", 14, session=s)
    out = []
    for n in aged_ncrs(base_date, s):
        r = group_users("QAMGR", n.plant_seq, s)
        age = (base_date - n.issue_date).days
        if r:
            out.append((r, _target(n), {"ncr_no": n.ncr_no, "days": age, "detail_step": ns.step_of(n, s)},
                        f"NCR-AGED:{n.ncr_no}:{age // max(days, 1)}", None, f"NCR:{n.ncr_no}"))
    return out


# ---------------------------------------------------------------- 7.16절 영향 조사의 조치 `부적합`


def _oot_ncr(s: Session, oot, item) -> int | None:
    """교정 이탈·만료 사용 영향 조사의 조치 `부적합` → 초안(대상 = PWHT 차지 또는 품목, 발견경로 `기타`). 불량유형은 이름에 `기타`가 든 것,
    없으면 코드가 가장 앞선 사용 중 유형(정함 — 01 불량유형에 교정 이탈 유형이 없다). 만들지 못하면 None(사람이 05-10에서 발행)."""
    from ...cl.models import ClGauge
    from ...md.models import MdDefectType

    if not item.wo_seq:
        return None
    if item.charge_seq:
        target = {"target_kind": "PWHT차지", "charge_seq": item.charge_seq, "qty": 1}
    elif item.item_seq:
        target = {"target_kind": "품목", "item_seq": item.item_seq, "qty": 1}
    else:
        return None
    dt = (s.scalars(select(MdDefectType).where(MdDefectType.use_yn == True, MdDefectType.defect_type_name.contains("기타"))).first()  # noqa: E712
          or s.scalars(select(MdDefectType).where(MdDefectType.use_yn == True).order_by(MdDefectType.defect_type_cd)).first())  # noqa: E712
    g = s.get(ClGauge, oot.gauge_seq)
    content = f"계측기 {g.gauge_no if g else oot.gauge_seq} {oot.trigger} 영향 조사({oot.period_from}~{oot.period_to}) — {item.src_kind} 사용 {item.use_date}"
    ctx = {"channel": "관리화면", "wo_seq": item.wo_seq, "found_insp_seq": item.insp_seq, "targets": [target], "src": "QI" if item.insp_seq else "MANUAL",
           "src_seq": oot.oot_seq, "who": None}
    try:
        with s.begin_nested():
            r = ns.ncr_create(ctx, {"defect_type_seq": dt.defect_type_seq if dt else None, "content": content, "found_via": "기타"}, "초안", session=s)
    except ns.NcReject:
        return None
    return r["ncr_seq"]


try:
    from ...cl.calib_services import register_oot_followup

    register_oot_followup("부적합", _oot_ncr)
except ImportError:  # pragma: no cover
    pass
