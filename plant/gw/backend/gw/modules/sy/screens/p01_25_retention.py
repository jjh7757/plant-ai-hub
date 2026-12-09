"""01-25 보관정책설정 (그룹웨어 01 5.25절, 3.8절, 7.16절) — 설정 화면. 탭 [보관 정책 설정]·[로그 기간 설정].

- [보관 정책 설정]: 결재 문서 보존 기간(년, 환경설정 `sy.doc_retain_years`), 첨부 기본 보존 기간(년, `att.retain_years`), 보존 기한이 지난 문서의 처리
  (1차는 `표시만`, 읽기 전용), 보존 기한이 지난 문서 수(03 `ap_retain_overdue_count`)·첨부 수(회색).
- [로그 기간 설정]: 보관대상 한 줄(`sy_retention`). 보관 기간·단위만 고친다(나머지는 회색). 최소보다 짧게는 저장할 수 없다(422).
  기간을 줄이면 변경 사유가 필요하고 `SY-POLICY-CHANGE`가 보안감사에 간다. 줄인 기간은 다음 `SY.LOG.PURGE`(매월 1일)부터 쓴다.
- `SYSADMIN`이 쓰고(읽고쓰기, 기능권한 `SY.POLICY.EDIT`) `AUDIT`가 읽는다(8.1절). 변경은 데이터 변경 기록에 남는다.
- 기록을 지우는 버튼·주소는 없다. 지우는 것은 `SY.LOG.PURGE`뿐이다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden
from plant_common.screen import F, Head, Option, Screen, ScreenContext, Sheet, Tab, screen

from .. import retention_services as rs
from ..models import SyRetention
from ..services import has_func

RET_COLS = [
    F("ret_seq", "보관", "int", hidden=True),
    F("target_cd", "보관대상", "code", major="1528", readonly=True, width=140),
    F("table_name", "테이블", readonly=True, width=240),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("keep_value", "보관 기간", "int", width=80),
    F("keep_unit", "단위", "select", options=[Option(value=u, label=u) for u in ("일", "월", "년")], width=60),
    F("min_text", "최소", readonly=True, width=70),
    F("purge_kind", "정리방식", "code", major="1529", readonly=True, width=90),
    F("last_purge_at", "마지막 정리일시", "datetime", readonly=True, width=140),
    F("last_purge_count", "지운 건수", "int", readonly=True, width=80),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

HEAD_FIELDS = [
    F("policy_seq", "정책", "int", hidden=True),
    F("doc_retain_years", "결재 문서 보존 기간(년)", "int", required=True),
    F("att_retain_years", "첨부 기본 보존 기간(년)", "int", required=True),
    F("overdue_action", "보존 기한이 지난 문서의 처리", "select", options=[Option(value="표시만", label="표시만")], readonly=True),
    F("overdue_docs", "보존 기한이 지난 문서 수", "int", readonly=True),
    F("overdue_files", "보존 기한이 지난 첨부 수", "int", readonly=True),
    F("change_reason", "변경 사유(기간을 줄일 때)", "textarea"),
]


@screen("01-25")
class RetentionScreen(Screen):
    module = "sy"
    name = "보관정책설정"
    kind = "설정"
    buttons = ["query", "save"]
    head = Head(key=["policy_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="t_policy", label="보관 정책 설정", blocks=[],
            head_fields=["doc_retain_years", "att_retain_years", "overdue_action", "overdue_docs", "overdue_files"]),
        Tab(id="t_log", label="로그 기간 설정", blocks=["retention"]),
    ]
    sheets = [Sheet(id="retention", label="로그 기간 설정", key=["ret_seq"], columns=RET_COLS, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for r in s.scalars(select(SyRetention).order_by(SyRetention.ret_seq)):
            d = {c.name: getattr(r, c.name, None) for c in RET_COLS if c.name not in ("min_text", "table_name")}
            d["table_name"] = rs.display_tables(s, r)
            d["min_text"] = f"{r.min_value}{r.keep_unit}" if r.min_value is not None else "—"
            rows.append(d)
        return {"head": rs.policy_head(s), "sheets": {"retention": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "SY.POLICY.EDIT", session=s):
            raise Forbidden("보관 기간을 바꿀 권한(SY.POLICY.EDIT)이 없습니다.")
        res = rs.save_retention(s, head, sheets.get("retention", []))
        msg = f"저장했습니다({res['changed']}건). 줄인 기간은 다음 기록 보관 정리(SY.LOG.PURGE, 매월 1일)부터 적용됩니다."
        if res["shortened"]:
            msg += " 기간을 줄인 것을 보안감사에 알렸습니다."
        return {"key": {"policy_seq": 1}, "message": msg}
