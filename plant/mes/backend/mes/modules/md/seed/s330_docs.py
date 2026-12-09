"""시연 표준류·도면 (MES 01 7.16절 "표준류·도면 (01-19, 01-20)", 개요 10절).

- 작업표준서 `WI-P50-003` Rev.4(2026-11-02 시행, 대외비/자사, 발췌본 사내), 검사기준서 `IS-P70-001` Rev.3(2026-10-05, 대외비/자사),
  도면 `D-HRS260302-HPEV-001`·`D-HRS260302-HPSH-001` Rev.B(2026-09-15, 대외비/자사)와 연결 품목(품목 seed가 도면번호를 건 호기 품목).
- 실제 PDF가 없으므로 쪽 수만 맞춘 자리표시 PDF를 만들어 본문 묶음에 올린다. 앞 개정(Rev.0~3, Rev.A)은 폐지 상태로 둔다.
- 문서번호는 채번(`next_no`)으로 낸다: `WI-P50-003`이 나오도록 세 번 불러 001·002는 낸 번호로만 남긴다(다음 새 문서는 004).
- ORDER 330: 작성자·승인자(오세훈·박서준·윤가람·강태민)의 관리 화면 계정이 300대 seed에 있어서 그 뒤에 둔다(지시 ORDER 260과 다름, 보고).
- 공정·공정흐름유형·워크센터·품목 seed가 없으면 건너뛴다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code

from ...sy import attach_services as att
from ...sy import doc_render
from ...sy.models import SyUser
from ...sy.services import next_no
from ..models import (
    MdDrawing, MdDrawingItem, MdDrawingRev, MdItem, MdProc, MdRouting, MdStdDoc, MdStdDocRev, MdStdDocScope,
    MdWorkcenter,
)

ORDER = 330

PEOPLE = {"박서준": "190027", "윤가람": "130027", "강태민": "090014", "오세훈": "170031"}


def _user(s, emp_no: str) -> int | None:
    return s.scalar(select(SyUser.user_seq).where(SyUser.user_id == emp_no))


def _group(s, table: str, rev_seq: int | None, grade: str, title: str, lines: list[str], pages: int) -> int:
    g = att.attach_new_group("01", table, rev_seq, grade, "자사", session=s)
    att.attach_put(g, [(f"{title}.pdf", doc_render.make_placeholder_pdf(title, lines, pages))], grade, "자사", "01", table,
                   rev_seq, session=s)
    return g


def _std(s, kind: str, no_rule: str, proc_cd: str, title: str, ref: str | None, rev_no: int, effective: date,
         drafter: int, approver: int, scope: dict, pages: int, extract: bool, lines: list[str]) -> None:
    proc = s.scalars(select(MdProc).where(MdProc.proc_cd == proc_cd)).first()
    if proc is None:
        return
    count = 3 if kind == "작업표준서" else 1  # 문서번호 WI-P50-003 · IS-P70-001이 나오게 앞 번호를 낸다
    no = None
    for _ in range(count):
        no = next_no(no_rule, effective, proc_cd, session=s)
    doc = MdStdDoc(doc_kind=code("1509", kind, session=s), doc_no=no, title=title, main_proc_seq=proc.proc_seq,
                   ref_doc_text=ref, use_yn=True)
    s.add(doc)
    s.flush()
    s.add(MdStdDocScope(doc_seq=doc.doc_seq, proc_seq=proc.proc_seq, **scope))
    secret = code("1511", "대외비", session=s)
    for n in range(rev_no + 1):
        cur = n == rev_no
        eff = effective if cur else date(effective.year - 1, 1 + n, 1)
        rev = MdStdDocRev(doc_seq=doc.doc_seq, rev_no=str(n), status=code("1510", "유효" if cur else "폐지", session=s),
                          change_summary=f"Rev.{n} " + ("최신 개정" if cur else "이전 개정"), effective_from=eff,
                          sec_grade=secret, data_origin=code("1512", "자사", session=s), attach_group_seq=0,
                          drafted_by=drafter, reviewed_by=approver, reviewed_at=datetime.combine(eff, datetime.min.time()),
                          approved_by=approver, approved_at=datetime.combine(eff, datetime.min.time()),
                          obsoleted_at=None if cur else datetime.combine(effective, datetime.min.time()))
        s.add(rev)
        s.flush()
        rev.attach_group_seq = _group(s, "md_std_doc_rev", rev.doc_rev_seq, "대외비", f"{no} Rev.{n}", lines, pages) if cur \
            else att.attach_new_group("01", "md_std_doc_rev", rev.doc_rev_seq, "대외비", "자사", session=s)
        if cur:
            doc.current_rev_seq = rev.doc_rev_seq
            if extract:
                inner = code("1511", "사내", session=s)
                rev.extract_grade = inner
                rev.extract_attach_group_seq = _group(s, "md_std_doc_rev", rev.doc_rev_seq, "사내", f"{no} Rev.{n} 발췌본",
                                                      ["예열·층간 온도, 퍼지, 자주검사 항목만"], 2)
    s.flush()


def _drawing(s, drawing_no: str, title: str, sheets: int, drafter: int, approver: int) -> None:
    items = list(s.scalars(select(MdItem).where(MdItem.drawing_no == drawing_no).order_by(MdItem.item_no)))
    if not items:
        return
    dwg = MdDrawing(drawing_no=drawing_no, title=title, erp_pjt_no=items[0].erp_pjt_no, use_yn=True)
    s.add(dwg)
    s.flush()
    for it in items:
        s.add(MdDrawingItem(dwg_seq=dwg.dwg_seq, item_seq=it.item_seq))
    secret = code("1511", "대외비", session=s)
    for rev_no, cur in (("A", False), ("B", True)):
        eff = date(2026, 9, 15) if cur else date(2026, 6, 1)
        rev = MdDrawingRev(dwg_seq=dwg.dwg_seq, rev_no=rev_no, status=code("1510", "유효" if cur else "폐지", session=s),
                           change_summary="설계 승인본" if cur else "초판", effective_from=eff, sec_grade=secret,
                           data_origin=code("1512", "자사", session=s), sheet_count=sheets, attach_group_seq=0,
                           registered_by=drafter, approved_by=approver,
                           approved_at=datetime.combine(eff, datetime.min.time()),
                           obsoleted_at=None if cur else datetime(2026, 9, 15))
        s.add(rev)
        s.flush()
        rev.attach_group_seq = _group(s, "md_drawing_rev", rev.dwg_rev_seq, "대외비", f"{drawing_no} Rev.{rev_no}",
                                      [title], sheets) if cur else att.attach_new_group("01", "md_drawing_rev", rev.dwg_rev_seq,
                                                                                         "대외비", "자사", session=s)
        if cur:
            dwg.current_rev_seq = rev.dwg_rev_seq
    s.flush()


def run(s):
    users = {n: _user(s, e) for n, e in PEOPLE.items()}
    if None in users.values() or s.scalars(select(MdProc).limit(1)).first() is None:
        return  # 사람·공정 seed가 없는 환경(일부만 시험할 때)
    rt = s.scalars(select(MdRouting).where(MdRouting.routing_cd == "CWELD")).first()
    wc150 = s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == "WC150")).first()
    wc170 = s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == "WC170")).first()
    if rt is None or wc150 is None or wc170 is None:
        return
    _std(s, "작업표준서", "MD_STD_WI", "P50", "튜브 맞대기 원주 용접(GTAW) 작업표준서", "WPS-GT-012 Rev.2", 4, date(2026, 11, 2),
         users["박서준"], users["윤가람"], {"routing_seq": rt.routing_seq, "wc_seq": wc150.wc_seq}, 4, True,
         ["개선 가공, 퍼지, 예열·층간 온도, 용접 조건, 자주검사 항목"])
    _std(s, "검사기준서", "MD_STD_IS", "P70", "튜브 맞대기 용접부 방사선투과검사 기준서", None, 3, date(2026, 10, 5),
         users["윤가람"], users["강태민"], {"routing_seq": rt.routing_seq, "wc_seq": wc170.wc_seq}, 3, False,
         ["RT 촬영 조건, 판독 기준, 합격 판정"])
    _drawing(s, "D-HRS260302-HPEV-001", "고압 증발기 코일 조립도", 6, users["윤가람"], users["오세훈"])
    _drawing(s, "D-HRS260302-HPSH-001", "고압 과열기 코일 조립도", 5, users["윤가람"], users["오세훈"])
