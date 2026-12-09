"""01-22 첨부파일조회 (MES 01 5.22절, 6.5절 `sy_attach_group`·`sy_attach_file`, 7.11절).

- 조회 화면. `SYSADMIN`·`AUDIT`가 본다. 올리기·삭제는 각 업무 화면의 첨부 부품에서만 한다.
- [보기]: 파일 내용은 `attach_get`의 판정(7.11절)을 거쳐 본다 — 이 화면은 열 주소(`open_url`)만 주고, 첨부 API가 판정·열람 기록을 한다.
- [가져오기 다시]: ERP 사본 가져오기에 실패한 파일을 `대기`로 되돌리고 바로 한 번 받아 본다(`IF.RESEND` 기능).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from .. import attach_services as att
from ..models import SyAttachFile, SyAttachGroup, SyUser

LIMIT = 5000

COLS = [
    F("attach_group_seq", "첨부묶음", "int", readonly=True, width=80),
    F("serl", "순번", "int", readonly=True, width=50),
    F("file_name", "파일명", readonly=True, width=240),
    F("file_size", "크기", "int", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=90),
    F("src_kind", "첨부출처", "code", major="1515", readonly=True, width=80),
    F("owner_doc", "담당 문서", readonly=True, width=60),
    F("src_table", "원천 테이블", readonly=True, width=140),
    F("src_seq", "원천 번호", "int", readonly=True, width=80),
    F("retain_until", "보존 기한", "date", readonly=True, width=90),
    F("fetch_status", "가져오기 상태", readonly=True, width=90),
    F("fetch_error", "가져오기 오류", readonly=True, width=200),
    F("hash12", "해시(앞 12자)", readonly=True, width=110),
    F("is_deleted", "삭제 표시", "check", readonly=True, width=70),
    F("delete_reason", "삭제 사유", readonly=True, width=160),
    F("uploader", "올린 사람", readonly=True, width=90),
    F("created_at", "올린 일시", "datetime", readonly=True, width=140),
]


@screen("01-22")
class AttachListScreen(Screen):
    module = "sy"
    name = "첨부파일조회"
    kind = "조회"
    actions = [
        Action(id="view", label="보기", need="read", scope="rows"),
        Action(id="refetch", label="가져오기 다시", need="read", scope="rows", action_cd="IF.RESEND",
               ask="가져오기에 실패한 ERP 사본을 다시 받습니다."),
    ]
    cond = [
        F("created_from", "등록일자(부터)", "date"),
        F("created_to", "등록일자(까지)", "date"),
        F("owner_doc", "담당 문서"),
        F("src_table", "원천 테이블"),
        F("sec_grade", "등급", "code", major="1511"),
        F("src_kind", "첨부출처", "code", major="1515"),
        F("fetch_status", "가져오기 상태", "select",
          options=[{"value": "대기", "label": "대기"}, {"value": "완료", "label": "완료"}, {"value": "실패", "label": "실패"}]),
        F("incl_deleted", "삭제 표시 포함", "check"),
        F("retention_over", "보존 기한 지남", "check"),
    ]
    head = Head(key=["limit_notice"], fields=[F("limit_notice", "조회 안내", readonly=True)])
    sheets = [Sheet(id="files", label="첨부 파일", key=["attach_group_seq", "serl"], columns=COLS, editable=False,
                    row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyAttachFile, SyAttachGroup).join(SyAttachGroup,
                                                     SyAttachGroup.attach_group_seq == SyAttachFile.attach_group_seq)
        if cond.get("created_from"):
            q = q.where(SyAttachFile.created_at >= datetime.combine(cond["created_from"], time.min))
        if cond.get("created_to"):
            q = q.where(SyAttachFile.created_at < datetime.combine(cond["created_to"] + timedelta(days=1), time.min))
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
        if not cond.get("incl_deleted"):
            q = q.where(SyAttachFile.is_deleted == False)  # noqa: E712
        if cond.get("retention_over"):
            q = q.where(SyAttachGroup.retain_until < clock.today())
        pairs = list(s.execute(q.order_by(SyAttachFile.created_at.desc(), SyAttachFile.attach_group_seq.desc(),
                                          SyAttachFile.serl).limit(LIMIT + 1)))
        notice = ""
        if len(pairs) > LIMIT:  # 조용히 잘리지 않게 머리에 알린다
            pairs = pairs[:LIMIT]
            notice = f"조회 결과가 {LIMIT}건을 넘어 앞의 {LIMIT}건만 보입니다. 기간을 좁히십시오."
        users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(
            {f.created_by for f, _ in pairs if f.created_by})))}
        rows = [{"attach_group_seq": f.attach_group_seq, "serl": f.serl, "file_name": f.file_name,
                 "file_size": f.file_size, "sec_grade": f.sec_grade, "data_origin": f.data_origin,
                 "src_kind": f.src_kind, "owner_doc": g.owner_doc, "src_table": g.src_table, "src_seq": g.src_seq,
                 "retain_until": g.retain_until, "fetch_status": f.fetch_status, "fetch_error": f.fetch_error,
                 "hash12": (f.file_hash or "")[:12], "is_deleted": f.is_deleted, "delete_reason": f.delete_reason,
                 "uploader": users.get(f.created_by), "created_at": f.created_at} for f, g in pairs]
        return {"head": {"limit_notice": notice}, "sheets": {"files": {"rows": rows}}}

    def action_view(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows:
            raise Invalid("보려는 파일을 고르십시오.")
        r = rows[0]
        g, n = int(r["attach_group_seq"]), int(r["serl"])
        # 열람 판정과 기록은 첨부 API가 한다(7.11절). 삭제 표시된 파일은 판정에서 없는 파일로 거절된다.
        return {"message": "파일을 엽니다.",
                "open_url": f"/api/v1/mes/sy/attach/{g}/{n}?program_id={self.program_id}"}

    def action_refetch(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("다시 받을 파일을 고르십시오.")
        done = failed = 0
        for r in rows:
            g, n = int(r["attach_group_seq"]), int(r["serl"])
            att.attach_fetch_reset(g, n, session=s)
            res = att.attach_fetch_pending(only=(g, n), force=True, session=s)
            done += res["done"]
            failed += res["failed"] + res["retry"] + res["waiting"]
        return {"message": f"다시 받았습니다: 성공 {done}건, 아직 못 받음 {failed}건."}
