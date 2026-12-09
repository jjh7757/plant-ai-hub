"""01-18 첨부파일조회 (그룹웨어 01 5.18절) — 처리 화면(조회 + 고른 행에 [보기]·[가져오기 다시]).

- **파일 내용은 이 화면에서 열지 않는다.** [보기]는 그 파일의 열람 기록(누가 언제 보았나)만 연다. 결재 문서의 첨부를 시스템관리자가 내용까지 볼 수
  있으면 "시스템관리자는 결재 문서 본문을 보지 못한다"(개요 8절)가 깨지기 때문이다. 내용은 각 업무 화면의 첨부 부품에서 `attach_get`을 거쳐서만 본다.
- [가져오기 다시]는 가져오기에 `실패`한 ERP 사본을 `대기`로 돌린다. 기능권한 `IF.RESEND`(8.2절)가 있어야 보이고 서버도 거절한다.
  크기·해시가 달라 실패한 것은 ERP에서 다시 상신해야 하므로 막는다.
- 삭제 표시된 파일은 ☐삭제 표시 포함을 켜야 보인다(업무 화면의 첨부 부품에는 보이지 않고 여기서만 보인다, 7.11절).
- `SYSADMIN`(읽고쓰기)·`AUDIT`(읽기)가 본다(8.1절).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen

from ...og.models import OgEmp
from ..attach_services import attach_refetch, attach_view_list
from ..models import SyAttachFile, SyAttachGroup, SyUser

LIMIT = 2000
MANAGE = "IF.RESEND"

COLS = [
    F("attach_group_seq", "첨부묶음", "int", readonly=True, width=80),
    F("serl", "순번", "int", readonly=True, width=50),
    F("file_name", "파일명", readonly=True, width=260),
    F("file_size", "크기", "int", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1508", readonly=True, width=60),
    F("data_origin", "출처", "code", major="1509", readonly=True, width=90),
    F("src_kind", "첨부출처", "code", major="1512", readonly=True, width=80),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("src", "원천(테이블·번호)", readonly=True, width=170),
    F("retain_until", "보존 기한", "date", readonly=True, width=90),
    F("fetch_status", "가져오기 상태", readonly=True, width=90),
    F("file_hash_short", "해시(앞 12자)", readonly=True, width=110),
    F("is_deleted", "삭제 표시", "check", readonly=True, width=70),
    F("delete_reason", "삭제 사유", readonly=True, width=160),
    F("uploader", "올린 사람", readonly=True, width=100),
    F("created_at", "올린 일시", "datetime", readonly=True, width=140),
]


@screen("01-18")
class AttachScreen(Screen):
    module = "sy"
    name = "첨부파일조회"
    kind = "처리"
    cond = [
        F("created_from", "등록일자(부터)", "date"),
        F("created_to", "등록일자(까지)", "date"),
        F("owner_doc", "담당 문서"),
        F("src_table", "원천 테이블"),
        F("sec_grade", "등급", "code", major="1508"),
        F("src_kind", "첨부출처", "code", major="1512"),
        F("fetch_status", "가져오기 상태", "select",
          options=[Option(value=v, label=v) for v in ("대기", "완료", "실패")]),
        F("with_deleted", "삭제 표시 포함", "check"),
        F("retain_over", "보존 기한 지남", "check"),
    ]
    actions = [
        Action(id="view", label="보기", need="read", scope="rows"),
        Action(id="refetch", label="가져오기 다시", need="rw", scope="rows", action_cd=MANAGE,
               ask="가져오기에 실패한 ERP 사본을 다시 받도록 대기로 돌리시겠습니까?"),
    ]
    sheets = [Sheet(id="sheet1", label="첨부 파일", key=["attach_group_seq", "serl"], columns=COLS, editable=False,
                    row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(SyAttachFile, SyAttachGroup).join(SyAttachGroup, SyAttachGroup.attach_group_seq == SyAttachFile.attach_group_seq)
             .order_by(SyAttachFile.attach_group_seq.desc(), SyAttachFile.serl).limit(LIMIT))
        if cond.get("created_from"):
            q = q.where(SyAttachFile.created_at >= datetime.combine(cond["created_from"], time(0)))
        if cond.get("created_to"):
            q = q.where(SyAttachFile.created_at < datetime.combine(cond["created_to"], time(0)) + timedelta(days=1))
        if cond.get("owner_doc"):
            q = q.where(SyAttachGroup.owner_doc == cond["owner_doc"].strip())
        if cond.get("src_table"):
            q = q.where(SyAttachGroup.src_table.contains(cond["src_table"].strip()))
        if cond.get("sec_grade"):
            q = q.where(SyAttachFile.sec_grade == cond["sec_grade"])
        if cond.get("src_kind"):
            q = q.where(SyAttachFile.src_kind == cond["src_kind"])
        if cond.get("fetch_status"):
            q = q.where(SyAttachFile.fetch_status == cond["fetch_status"])
        if not cond.get("with_deleted"):
            q = q.where(SyAttachFile.is_deleted == False)  # noqa: E712
        if cond.get("retain_over"):
            q = q.where(SyAttachGroup.retain_until < clock.today())
        found = list(s.execute(q))
        uids = {f.created_by for f, _g in found if f.created_by}
        names: dict[int, str] = {}
        if uids:
            for uid, user_id, emp_name in s.execute(
                    select(SyUser.user_seq, SyUser.user_id, OgEmp.emp_name).outerjoin(OgEmp, OgEmp.emp_seq == SyUser.emp_seq)
                    .where(SyUser.user_seq.in_(uids))):
                names[uid] = emp_name or user_id
        rows = []
        for f, g in found:
            rows.append({
                "attach_group_seq": f.attach_group_seq, "serl": f.serl, "file_name": f.file_name, "file_size": f.file_size,
                "sec_grade": f.sec_grade, "data_origin": f.data_origin, "src_kind": f.src_kind, "owner_doc": g.owner_doc,
                "src": f"{g.src_table} {g.src_seq}" if g.src_table else None, "retain_until": g.retain_until,
                "fetch_status": f.fetch_status, "file_hash_short": (f.file_hash or "")[:12] or None,
                "is_deleted": bool(f.is_deleted), "delete_reason": f.delete_reason,
                "uploader": names.get(f.created_by) if f.created_by else None, "created_at": f.created_at})
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    @staticmethod
    def _file(ctx: ScreenContext, row: dict) -> SyAttachFile:
        f = ctx.session.get(SyAttachFile, (int(row.get("attach_group_seq") or 0), int(row.get("serl") or 0)))
        if f is None:
            raise NotFound("이미 없는 파일입니다. 다시 조회하십시오.")
        return f

    def action_view(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        """그 파일의 열람 기록만 연다(내용은 열지 않는다)."""
        if len(rows) != 1:
            raise Invalid("파일 한 행을 고르십시오.")
        f = self._file(ctx, rows[0])
        views = attach_view_list(f.attach_group_seq, serl=f.serl, session=ctx.session)
        return {"message": f"열람 기록 {len(views)}건" if views else "열람 기록이 없습니다.",
                "result": {"file_name": f.file_name, "rows": [
                    {"viewed_at": v["viewed_at"], "emp_no": v["emp_no"], "name": v["name"], "result": v["result"],
                     "deny_reason": v["deny_reason"], "ctx_ref": v["ctx_ref"]} for v in views]}}

    def action_refetch(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows:
            raise Invalid("다시 받을 파일을 고르십시오.")
        for r in rows:
            f = self._file(ctx, r)
            attach_refetch(f.attach_group_seq, f.serl, session=ctx.session)
        return {"message": f"다시 받도록 대기로 돌렸습니다({len(rows)}건). 다음 가져오기 때 받습니다."}
