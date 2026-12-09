"""시험 전용 원천 문서 테이블과 화면.

- 결재 연동 공통 처리(7.9절)를 문서 모듈(02·03·05) 없이 시험한다: ERP 개요 4.5절대로 `appr_status`(1008),
  `appr_doc_id`, `appr_round` 칸을 가진다.
- 첨부파일관리(규격 2.5절)와 변경내역의 금액 가림을 시험한다: 머리에 `attach_group_seq`·`sec_grade`, 금액 칸 `amount`.
"""

from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, Code, Int, SmallInt, Str
from plant_common.screen import ChangeLog, F, Head, Screen, apply, screen

from erp.db import Base


class TtApprDoc(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "tt_appr_doc"
    __change_log__ = True
    doc_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    doc_no: Mapped[str] = mapped_column(Str(30))
    amount: Mapped[int] = mapped_column(Amount, default=0)
    status: Mapped[str | None] = mapped_column(Code)
    appr_status: Mapped[str | None] = mapped_column(Code)
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(SmallInt)
    attach_group_seq: Mapped[int | None] = mapped_column(Int)
    sec_grade: Mapped[int | None] = mapped_column(Int)


@screen("FrmWTTDoc")
class TtDocScreen(Screen):
    name = "시험문서"
    kind = "입력"
    attach = True
    attach_source = ("tt_appr_doc", "doc_seq")
    change_log = ChangeLog(tables=["tt_appr_doc"], key="doc_seq")
    head = Head(key=["doc_seq"], fields=[
        F("doc_seq", "문서", "int", hidden=True),
        F("doc_no", "문서번호", required=True),
        F("amount", "금액", "amount", amount=True),
        F("sec_grade", "등급", "int"),
        F("attach_group_seq", "첨부", "int", hidden=True),
    ])

    def query(self, ctx, cond, key):
        d = ctx.session.get(TtApprDoc, int(key["doc_seq"])) if key else \
            ctx.session.scalars(select(TtApprDoc).limit(1)).first()
        return {"head": {f.name: getattr(d, f.name) for f in self.head.fields} if d else None, "sheets": {}}

    def save(self, ctx, head, sheets):
        from plant_common import attach

        d = ctx.session.get(TtApprDoc, head["doc_seq"]) if head.get("doc_seq") else TtApprDoc()
        apply(d, head, self.head.fields, is_new=d.doc_seq is None)
        ctx.session.add(d)
        ctx.session.flush()
        attach.claim(d.attach_group_seq, "tt_appr_doc", d.doc_seq, session=ctx.session)
        return {"key": {"doc_seq": d.doc_seq}}
