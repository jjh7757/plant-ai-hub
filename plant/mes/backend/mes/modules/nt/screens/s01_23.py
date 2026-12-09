"""01-23 알림함 (MES 01 5.23절, 7.12절, 12절).

- 메뉴 밖 화면이다. 로그인한 누구나 **자기 알림만** 본다(12절: 화면 권한은 서버가 모두에게 열고, 내용은 `ctx.user`의 것만 거른다).
- 작업반 앞으로 온 알림은 POP 머리 띠에만 보인다(목록에 없다). 읽은 지 30일이 지난 알림은 숨긴다(기록은 남는다).
- [모두 읽음], [바로가기](누르면 그 알림을 읽음으로 하고 링크를 연다. 링크가 가리키는 화면이 로그인과 화면 권한을 다시 거친다).
- 머리 띠의 종(안 읽은 수)은 `services.nt_unread_count`가 계산한다. 화면 틀(`plant/ui`)에 종을 부르는 코드가 아직 없어 주소는 만들지 않았다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ..services import _abs, _base_url, nt_mark_read, nt_user_list

PID = "01-23"
LIMIT = 500

COLS = [
    F("item_seq", "알림", "int", hidden=True),
    F("created_at", "받은 일시", "datetime", readonly=True, width=140),
    F("importance", "중요도", "code", major="1523", readonly=True, width=70),
    F("rule_name", "알림 이름", readonly=True, width=200),
    F("message", "내용", readonly=True, width=520),
    F("link_url", "링크", hidden=True),
    F("is_read", "읽음", "check", readonly=True, width=50),
]


@screen(PID)
class InboxScreen(Screen):
    module = "nt"
    name = "알림함"
    kind = "조회"
    actions = [
        Action(id="read_all", label="모두 읽음", need="read", scope="none", ask="안 읽은 알림을 모두 읽음으로 표시합니다."),
        Action(id="goto", label="바로가기", need="read", scope="rows"),
    ]
    cond = [
        F("only_unread", "안 읽은 것만", "check"),
        F("importance", "중요도", "code", major="1523"),
        F("rule_name", "알림 이름"),
    ]
    sheets = [Sheet(id="items", label="알림", key=["item_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = nt_user_list(ctx.user.user_seq, only_unread=bool(cond.get("only_unread")),
                            importance=cond.get("importance") or None, rule_name=cond.get("rule_name") or None,
                            session=ctx.session)[:LIMIT]
        return {"sheets": {"items": {"rows": rows}}}

    def action_read_all(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        n = nt_mark_read(ctx.user.user_seq, None, session=ctx.session)
        return {"message": f"{n}건을 읽음으로 표시했습니다." if n else "안 읽은 알림이 없습니다."}

    def action_goto(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows:
            raise Invalid("열 알림을 고르십시오.")
        seq = int(rows[0]["item_seq"])
        # 자기 알림만 다룬다: 읽음 처리와 링크 조회 모두 `nt_user_list`가 준 자기 행에서만 한다
        mine = {r["item_seq"]: r for r in nt_user_list(ctx.user.user_seq, session=ctx.session)}
        row = mine.get(seq)
        if row is None:
            raise Invalid("없는 알림입니다. 다시 조회하십시오.")
        nt_mark_read(ctx.user.user_seq, [seq], session=ctx.session)
        link = row["link_url"] or ""
        if not link:
            return {"message": "이 알림에는 바로가기가 없습니다. 읽음으로 표시했습니다."}
        return {"message": "알림을 열었습니다.", "open_url": _abs(_base_url(ctx.session), link)}
