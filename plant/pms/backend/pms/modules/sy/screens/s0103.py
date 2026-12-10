"""01-03 알림 목록(전체 보기) (설계서 01 5.3절). 경로 `Home / 알림`. 종 펼침의 `전체 보기`가 여는 화면이다.

- 모든 로그인 사용자가 연다(`open_to_all = True`, 메뉴에 넣지 않는다). 쓰기 권한은 없지만 읽음 처리는 본인 알림의 읽음 표시일 뿐이라
  버튼은 `need="read"`다.
- 규칙: **본인 알림만** 보인다(수신자 = 로그인한 사람, 화면 알림이 켜진 것, 시험 발송 제외). 통제기술 프로젝트의 문구도 화면에서는 그대로 보인다
  (메일 본문만 가린다, 7.8절). 알림을 받은 뒤 프로젝트에서 빠졌으면 문구는 보이되 링크는 7.2절 판정이 막는다.
- 조회조건: 받은 기간(둘 다 비우면 최근 30일), 알림 종류(규칙코드 또는 알림 이름의 일부), 프로젝트(번호 또는 이름의 일부).
  건수 배지(안 읽음 / 오늘 / 긴급 / 전체)는 `보기` 조건을 뺀 나머지 조건에 맞는 건수이고, 누르면 `보기`가 바뀐다.
- 버튼 `읽음 처리`(고른 줄), `모두 읽음`. 같은 `merge_key`의 줄은 함께 읽음으로 바뀐다(`notify.mark_read`).
- 종 펼침용 API는 `nt_api.py`.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.screen import Action, F, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ..models import NtItem, NtRule
from ..notify import _screen_items, mark_read
from .s0113 import day_range

LIMIT = 1000
RECENT_DAYS = 30

COLS = [
    F("item_seq", "알림", "int", hidden=True),
    F("link_url", "링크", hidden=True),
    F("created_at", "받은 시각", "datetime", readonly=True, width=150),
    F("importance_cd", "중요도", "code", major="1102", readonly=True, width=70),
    F("rule_name", "알림", readonly=True, width=170),
    F("pjt_label", "프로젝트", readonly=True, width=220),
    F("message", "내용", readonly=True, width=420),
    F("mail_status_cd", "메일", "code", major="1104", readonly=True, width=70),
    F("read_at", "읽은 시각", "datetime", readonly=True, width=150),
]


@screen("01-03")
class NoticeListScreen(PmsScreen):
    module = "sy"
    menu_cd = ""
    open_to_all = True
    in_menu = False
    name = "알림 목록"
    kind = "처리"
    cond = [
        F("recv_from", "받은 기간(부터)", "date"),
        F("recv_to", "받은 기간(까지)", "date"),
        F("rule", "알림 종류"),
        F("pjt", "프로젝트"),
    ]
    cond_more = [F("view", "보기", "select", options=[{"value": "", "label": "전체"}, {"value": "unread", "label": "안 읽음"},
                                                    {"value": "today", "label": "오늘"}, {"value": "urgent", "label": "긴급"}])]
    badges = [Badge("unread", "안 읽음", {"view": "unread"}), Badge("today", "오늘", {"view": "today"}),
              Badge("urgent", "긴급", {"view": "urgent"}), Badge("all", "전체", {"view": ""})]
    sheets = [Sheet(id="sheet1", label="알림", key=["item_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="read", label="읽음 처리", need="read", scope="rows"),
               Action(id="read_all", label="모두 읽음", need="read", scope="none")]

    # ---------- 조회 ----------
    def _where(self, ctx: ScreenContext, cond: dict) -> list:
        """본인 알림 + 조회조건(보기 제외)."""
        s = ctx.session
        w = list(_screen_items(ctx.user.user_seq))
        lo, hi = day_range(cond.get("recv_from"), cond.get("recv_to"))
        if lo is None and hi is None:
            lo = clock.now().replace(hour=0, minute=0, second=0) - timedelta(days=RECENT_DAYS)
        if lo:
            w.append(NtItem.created_at >= lo)
        if hi:
            w.append(NtItem.created_at < hi)
        if cond.get("rule"):
            t = cond["rule"].strip()
            w.append(NtItem.rule_seq.in_(select(NtRule.rule_seq).where(or_(NtRule.rule_cd == t, NtRule.rule_name.contains(t)))))
        if cond.get("pjt"):
            from ...pj.models import PjProject

            t = cond["pjt"].strip()
            w.append(NtItem.pjt_seq.in_(select(PjProject.pjt_seq).where(or_(PjProject.erp_pjt_no.contains(t), PjProject.pjt_name.contains(t)))))
        return w

    def _view(self, view: str | None) -> list:
        if view == "unread":
            return [NtItem.read_at.is_(None)]
        if view == "today":
            t0 = clock.now().replace(hour=0, minute=0, second=0)
            return [NtItem.created_at >= t0, NtItem.created_at < t0 + timedelta(days=1)]
        if view == "urgent":
            return [NtItem.importance_cd == code("1102", "긴급")]
        if view not in (None, ""):
            raise Invalid("보기는 전체·안 읽음·오늘·긴급 중에서 고르십시오.")
        return []

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        base = self._where(ctx, cond)
        q = (select(NtItem, NtRule.rule_name).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(*base, *self._view(cond.get("view")))
             .order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(LIMIT))
        found = list(s.execute(q).all())
        from ...pj.models import PjProject

        nos = {p.pjt_seq: f"{p.erp_pjt_no} {p.pjt_name}" for p in s.scalars(select(PjProject).where(
            PjProject.pjt_seq.in_({i.pjt_seq for i, _ in found if i.pjt_seq} or [-1])))}
        rows = [{"item_seq": i.item_seq, "link_url": i.link_url, "created_at": i.created_at, "importance_cd": i.importance_cd,
                 "rule_name": name, "pjt_label": nos.get(i.pjt_seq), "message": i.message, "mail_status_cd": i.mail_status_cd,
                 "read_at": i.read_at} for i, name in found]
        everything = list(s.execute(select(NtItem.read_at, NtItem.created_at, NtItem.importance_cd).where(*base)).all())
        t0 = clock.now().replace(hour=0, minute=0, second=0)
        urgent = code("1102", "긴급")
        badges = {"unread": sum(1 for r, _, _ in everything if r is None),
                  "today": sum(1 for _, c, _ in everything if t0 <= c < t0 + timedelta(days=1)),
                  "urgent": sum(1 for _, _, i in everything if i == urgent), "all": len(everything)}
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    # ---------- 버튼 ----------
    def action_read(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        seqs = [int(r["item_seq"]) for r in rows if r.get("item_seq") is not None]
        if not seqs:
            raise Invalid("읽음 처리할 알림을 고르십시오.")
        n = mark_read(ctx.session, ctx.user.user_seq, seqs)
        return {"message": f"{n}건을 읽음으로 바꿨습니다." if n else "이미 모두 읽은 알림입니다."}

    def action_read_all(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        n = mark_read(ctx.session, ctx.user.user_seq, all_=True)
        return {"message": f"{n}건을 읽음으로 바꿨습니다." if n else "안 읽은 알림이 없습니다."}
