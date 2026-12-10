"""06 데이터북 처리(조립·점검·발행·제출) 시험 도우미. 시연 자료와 겹치지 않게 호기번호는 `T-BK…`, 프로젝트번호는 `T-BKP…`다.

- `make_unit(s, tag, ...)`: 호기 하나(생산계획 `n_plans`개, 계획마다 작업지시 하나). 공장은 시험용 `TP1`.
- `upload(s, ...)`: 06-08 첨부 틀이 올리는 것과 같은 파일 묶음(소유 표 `db_book_item`).
- `fake_origin(monkeypatch, ...)`: 막히지 않는 원천을 흉내 낸다(이동표 확인완료·미결 부적합 0건·수압 입회 기록). 진짜 원천 시험은 `test_collect_real.py`.
- `fill_required(s, b)`: 누락인 필수 목차마다 사람이 파일 하나씩 올려 채운다(사람이 넣는 항목이다).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pymupdf
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.book import book_services as bs
from mes.modules.book import check_services as cs
from mes.modules.book.common import secs_of
from mes.modules.book.scope import Scope
from mes.modules.sy import attach_services as att

from ..wo.helpers import make_plan, make_wo

TAG_PLANT = "TP1"


def pdf_bytes(text: str = "test") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontname="korea", fontsize=12)
    try:
        return doc.tobytes()
    finally:
        doc.close()


def upload(s, *, grade: str = "사내", name: str = "f.pdf", text: str = "x", files: int = 1, table: str = "db_book_item", owner: str = "06") -> int:
    group = None
    for i in range(files):
        group, _ = att.attach_put(group, [(name if i == 0 else f"{i}_{name}", pdf_bytes(f"{text}{i}"))], grade, "자사", owner, table, None, session=s)
    return group


def make_unit(s, tag: str, *, n_plans: int = 1, plant_seq: int | None = None, grade: str = "사내", due: date | None = date(2027, 3, 1),
              wo_status: str = "완료", pjt_no: str | None = None, procs=(("P20", 10),), no_drawing: bool = False) -> SimpleNamespace:
    """호기 `T-BK{tag}`: 생산계획 `T-BKPL{tag}{n}`마다 `procs`의 작업지시. `SimpleNamespace(unit_no, plant_seq, plans, wos)`."""
    unit = f"T-BK{tag}"
    plans, wos = [], []
    for n in range(1, n_plans + 1):
        kw = dict(unit_no=unit, pjt_no=pjt_no or f"T-BKP{tag}", unit_due_date=due, sec_grade=code("1511", grade, session=s))
        if no_drawing:  # 시연 seed의 도면 파일은 시험 바탕 DB를 처음 만든 시험의 저장소에만 있다 → 파일 바이트를 읽는 시험은 도면 없는 품목을 쓴다
            from ..wd.helpers import make_item

            kw["item_seq"] = make_item(s, f"T-BKIT-{tag}", f"TB{tag}"[:10]).item_seq
        if plant_seq is not None:
            kw["plant_seq"] = plant_seq
        p = make_plan(s, f"T-BKPL{tag}{n}", **kw)
        plans.append(p)
        for i, (pc, step) in enumerate(procs, start=1):
            wos.append(make_wo(s, p, f"TBK{tag}{n}{i:02d}", pc, wo_status, step_no=step))
    return SimpleNamespace(unit_no=unit, plant_seq=plans[0].plant_seq, plans=plans, wos=wos)


def make_book(s, tag: str = "A", *, tmpl_cd: str | None = None, **unit_kw):
    """호기와 그 데이터북(조립중)."""
    u = make_unit(s, tag, **unit_kw)
    b = bs.book_create(u.unit_no, u.plant_seq, tmpl_cd=tmpl_cd, session=s)
    return u, b


def fill_required(s, b, *, grade: str = "사내") -> list[str]:
    """누락·판단대기인 목차마다 사람이 파일을 올려 채운다. 채운 목차 순번."""
    done = []
    for sec in secs_of(s, b.book_seq):
        st = code_name(sec.fill_status, session=s)
        if st in ("누락", "판단대기"):
            bs.item_add(b, sec.sec_no, f"사람이 올린 {sec.sec_no}", attach_group_seq=upload(s, grade=grade, text=sec.sec_no), session=s)
            done.append(sec.sec_no)
    return done


def check_result(c: dict, name: str) -> dict:
    return next(i for i in c["items"] if i["check_name"] == name)


def results(c: dict) -> dict[str, str]:
    return {i["check_name"]: i["result_name"] for i in c["items"]}


def fake_origin(monkeypatch, *, ncr: list | None = None, trv_ok: bool = True, hydro: bool = True, s=None):
    """막히지 않는 원천을 흉내 낸다. `ncr`가 `None`이면 `Scope.open_ncrs`를 건드리지 않는다.

    - 이동표: 모든 생산계획이 `확인완료`. 수압: 입회확인 서명본이 있는 수압시험 기록 하나(`hydro`).
    """
    if ncr is not None:
        monkeypatch.setattr(Scope, "open_ncrs", lambda self: (list(ncr), None))
    if trv_ok:
        monkeypatch.setattr(Scope, "trv", lambda self, plan_seq: {"itp_no": f"ITP-{plan_seq}", "rev": 0, "trv_status": "확인완료", "missing": []})
    if hydro:
        from mes.modules.qi.models import QiInsp

        base = Scope.insp_items.fget

        def insp_items(self):
            out = dict(base(self))
            wit = self.s.scalars(select(QiInsp).where(QiInsp.insp_no == "QI-T-BKWIT")).first()
            if wit is not None:
                out["hydro_reports"] = [{"insp_no": "QI-T-BKH", "witness_insp_nos": [wit.insp_no], "print_attach_group_seq": wit.attach_group_seq,
                                         "signed_attach_group_seq": wit.attach_group_seq}]
            return out

        monkeypatch.setattr(Scope, "insp_items", property(insp_items))


def make_witness_insp(s, wo, group: int):
    """수압 입회확인 서명본 검사 기록(`QI-T-BKWIT`): 파일이 든 묶음을 가진다."""
    from mes.modules.qi.models import QiInsp

    i = QiInsp(insp_no="QI-T-BKWIT", plant_seq=wo.plant_seq, insp_date=date(2027, 1, 17), insp_form=code("5512", "공정검사", session=s),
               mode=code("5511", "입회확인", session=s), stage=code("5510", "해당없음", session=s), wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
               insp_party=code("6032", "공인검사원", session=s), report_no="QI-T-BKWIT", status=code("5509", "확정", session=s), sec_grade=wo.sec_grade,
               data_origin=wo.data_origin, attach_group_seq=group, correct_cnt=0)
    s.add(i)
    s.flush()
    return i


def issuable(s, monkeypatch, tag: str = "I", **unit_kw):
    """막음이 없는 데이터북(조립중): 모든 작업지시 완료, 원천 흉내(이동표·부적합·수압), 필수 목차는 사람이 채움. `(unit, book)`."""
    u, b = make_book(s, tag, **unit_kw)
    make_witness_insp(s, u.wos[0], upload(s, table="qi_insp", owner="05", text="witness"))
    fake_origin(monkeypatch, ncr=[], s=s)
    fill_required(s, b)
    return u, b


def issue_acked(book, who, **kw) -> dict:
    """[발행] 두 번: 경고가 있으면 첫 호출이 경고를 보이고, 둘째 호출이 "본 경고"를 확인한다(7.12절 4, 중-7)."""
    from mes.modules.book import issue_services as iss

    r = iss.book_issue(book, who, **kw)
    if r["need_ack"]:
        r = iss.book_issue(book, who, ack_warnings=True, **kw)
    return r


NOW = datetime(2027, 1, 18, 9, 0, 0)
__all__ = [n for n in dir() if not n.startswith("_")]
_ = (Decimal, cs)
