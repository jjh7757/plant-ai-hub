"""05 시연 기준 자료 (05 7.20절): 검사원 자격(05-16), 계측기와 교정(04-13~05-15). `uv run mes reset`에만 들어간다.

- 검사원 자격: 최유진 RT·UT Level II, 한결비파괴검사(주) 촬영원 RT Level I(촬영만, 판독 레벨 부족). 자격 등록 처리(`cert_save`)로 넣는다.
- 계측기 8대(`HTF-01`·`REC-HT-01`·`PG-018`·`PG-021`·`PG-009`·`XR-HG-02`·`DM-03`·`TM-OV-151`)를 등록 처리(`gauge_register`)로 넣고, 교정 기록(`calib_save`)을
  최유진이 입력해 강태민이 승인한다(`calib_approve`) — 교정 성적서 파일은 자리표시 PDF.
- 시간 흐름: `DM-03`은 2026-12-01 05:10 `CL.CALIB.DAILY`가 만료임박으로, `PG-009`는 12-11 05:10에 만료로 바꾼다(처리 본문 `calib_daily`를 그 날짜로 부른다).
  `PG-009`는 12-12에 교정기관으로 보내 상태 `교정중`(만료 뒤 사용 0건). 일일 알림(`CL-DUE`)은 그날 06:30 `NT.DAILY`의 일이라 `nt_daily`를 그 날짜로 부른다.
- 외부직원 촬영원은 01 seed에 한 명(`X260001` 구태오)뿐이라 설계서의 "2명" 가운데 한 명만 있다(자체 판단).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from mes.demo_util import close_mail, close_outbox, freeze_at, pdf, principal, unfreeze, user_seq, worker_seq

ORDER = 730
DEMO = True

PLANT = 1

# (계측기번호, 이름, 종류, 범위 최소, 최대, 단위, 소유 구분, 워크센터, 교정일, 차기 교정일, 성적서번호, 교정기관)
GAUGES = [
    ("HTF-01", "열처리로 1호", "열처리로", 0, 1100, "°C", "자사", "WC160", date(2026, 3, 1), date(2027, 2, 28), "CAL-HTF-2604-01", "새한계량검증원"),
    ("REC-HT-01", "PWHT 기록계", "온도기록계", 0, 1200, "°C", "자사", "WC160", date(2026, 3, 1), date(2027, 2, 28), "CAL-REC-2604-02", "새한계량검증원"),
    ("PG-018", "수압 압력계 A", "압력계", 0, 40, "MPa", "자사", "WC180", date(2026, 8, 15), date(2027, 2, 14), "CAL-PG-2609-18", "새한계량검증원"),
    ("PG-021", "수압 압력계 B", "압력계", 0, 40, "MPa", "자사", "WC180", date(2026, 8, 15), date(2027, 2, 14), "CAL-PG-2609-21", "새한계량검증원"),
    ("PG-009", "수압 압력계(예비)", "압력계", 0, 25, "MPa", "자사", "WC180", date(2026, 6, 11), date(2026, 12, 10), "CAL-PG-2607-09", "새한계량검증원"),
    ("XR-HG-02", "X선 장비", "방사선장비", 0, 300, "kV", "한결비파괴검사(주)", "WC170", date(2026, 6, 1), date(2027, 5, 31), "HG-XR-2607-02", "한결비파괴검사(주)"),
    ("DM-03", "필름 농도계", "농도계", 0, 4.5, "D", "자사", "WC170", date(2026, 1, 1), date(2026, 12, 31), "CAL-DM-2602-03", "새한계량검증원"),
    ("TM-OV-151", "용접재료 보관 오븐 온도계", "온도계", 0, 400, "°C", "자사", "WC151", date(2026, 5, 1), date(2027, 4, 30), "CAL-TM-2606-11", "새한계량검증원"),
]


def run(s):
    register_certs(s)
    register_gauges(s)
    gauge_days(s)
    close_outbox(s)
    close_mail(s)
    unfreeze()


def _evidence(s, label: str, table: str) -> int:
    from mes.modules.sy import attach_services as att

    return att.attach_put(None, [(f"{label}.pdf", pdf(label))], "사내", "자사", "05", table, None, session=s)[0]


def register_certs(s):
    """05-16 검사원 자격. 등록은 품질책임자 강태민이 2026-11-14에 했다(자체 날짜)."""
    from mes.modules.md.models import MdInspItem
    from mes.modules.qi import cert_services as cert

    freeze_at("2026-11-14 09:00")

    def item(cd):
        return s.scalars(select(MdInspItem.insp_item_seq).where(MdInspItem.insp_item_cd == cd)).one()

    def row(method, level, no, vf, vt, eye):
        return {"_state": "A", "insp_item_seq": item(method), "level": code("5523", level, session=s), "cert_no": no, "valid_from": vf,
                "valid_to": vt, "eye_exam_date": eye, "issuer": "한국비파괴검사협회(가상)"}

    yu = worker_seq(s, "210044")
    cert.cert_save(yu, [row("RT", "Level II", "NDT-RT2-0457", date(2024, 6, 1), date(2029, 5, 31), date(2026, 5, 10)),
                        row("UT", "Level II", "NDT-UT2-0458", date(2024, 6, 1), date(2029, 5, 31), date(2026, 5, 10))],
                   attach_group_seq=_evidence(s, "최유진 자격증 사본", "qi_inspector_cert"), session=s)
    cert.cert_save(worker_seq(s, "X260001"), [row("RT", "Level I", "HG-RT1-0211", date(2024, 12, 1), date(2027, 11, 30), date(2026, 2, 2))],
                   attach_group_seq=_evidence(s, "촬영원 자격증 사본", "qi_inspector_cert"), session=s)


def register_gauges(s):
    """05-13 계측기 등록 + 05-14 교정 기록(최유진 입력 → 강태민 승인). 교정일 자체는 과거(설계서)이고 등록·입력·승인은 2026-11-14에 했다(자체 날짜)."""
    from mes.modules.cl import calib_services as cs
    from mes.modules.md.models import MdCust, MdWorkcenter

    freeze_at("2026-11-14 10:00")
    enter, approve = user_seq(s, "210044"), user_seq(s, "090014")
    hangyeol = s.scalar(select(MdCust.cust_seq).where(MdCust.cust_name == "한결비파괴검사(주)"))
    for no, name, kind, lo, hi, unit, owner, wc, cdate, due, cert_no, lab in GAUGES:
        wc_seq = s.scalar(select(MdWorkcenter.wc_seq).where(MdWorkcenter.wc_cd == wc))
        g = cs.gauge_register(PLANT, no, name, code("5525", kind, session=s), lo, hi, unit, wc_seq=wc_seq,
                              owner_cust_seq=hangyeol if owner != "자사" else None, session=s)
        data = {"calib_date": cdate, "due_date": due, "lab_kind": code("5529", "외부", session=s), "lab_name": lab, "cert_no": cert_no,
                "as_found_ok": True, "judge": code("5527", "합격", session=s)}
        c = cs.calib_save(g.gauge_seq, None, data, [], attach_group_seq=_evidence(s, f"{cert_no} 교정 성적서", "cl_calib"), entered_by=enter, session=s)
        cs.calib_approve(c.calib_seq, by=approve, session=s)


def gauge_days(s):
    """12-01 05:10 `CL.CALIB.DAILY`(DM-03 만료임박) → 06:30 `NT.DAILY`(`CL-DUE`), 12-11 05:10(PG-009 만료) → 06:30, 12-12 PG-009 교정기관 발송(교정중)."""
    from mes.modules.cl import calib_services as cs
    from mes.modules.nt.services import nt_daily

    for day, hhmm in ((date(2026, 12, 1), "05:10"), (date(2026, 12, 11), "05:10")):
        freeze_at(f"{day} {hhmm}")
        cs.calib_daily(day, session=s)
        freeze_at(f"{day} 06:30")
        nt_daily(day, session=s)
    freeze_at("2026-12-12 09:30")
    cs.gauge_set_status(cs.gauge_get("PG-009", session=s).gauge_seq, "교정중", session=s)
