"""02-08 결재선점검현황 (그룹웨어 02 5.8절, 4.5절, 7.9절, 8.1·8.2절) — 점검 항목 한 시트. 종류 `처리`.

- 점검 항목은 조직 변동(`@og_listener`)과 매일 점검(`AL.DAILY`)이 `al_check_item`에 연다. 이 화면은 조회와 [처리됨]·[무시]·[대상 열기]뿐이다.
- 규칙: ① 개인 즐겨찾는 결재선은 주인과 이름을 보이지 않고 건수만 보인다(대상 칸이 "개인 결재선 3개(주인 2명)") — 점검 항목 자체가 건수만 담는다.
  ② [처리됨]은 대상을 다시 검사해 아직 문제가 남아 있으면 메모 없이는 닫지 않는다(문제를 알리는 422, 메모를 넣어 다시 누르면 닫힌다). ③ [무시]는 메모 필수.
  ④ 처리자·일시·메모가 시트에 남고 변경 기록이 쌓인다. 두 버튼은 기능 권한 `AL.CHECK.CLOSE`가 있어야 보이고 서버도 거절한다(8.2절).
- 5.8절 표와 다르게 한 곳: 조회조건의 `상태`는 코드 칸이 아니라 `열림·처리됨·무시·전체` 선택(기본 `열림`)이다(화면 틀에 코드 칸의 기본값이 없다).
  `발견일`은 두 칸이 모두 비면 서버가 최근 30일로 채운다. 엑셀은 조회와 같은 조건의 표다.
- [대상 열기](Jump)는 대상 화면을 조회 조건으로 연다: 부재 설정 → 02-05(그 원 결재자·기간), 규칙 단계 → 02-03(그 양식), 직책 서열 → 02-04, 직인 → 02-02.
  개인 즐겨찾는 결재선은 열 수 없다(건수만 보이는 개인 설정).
- 화면 권한: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기(8.1절).
"""

from __future__ import annotations

from datetime import timedelta

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ...og.services import emp_label, emp_of_user
from ..checks import check_close, check_list
from ..models import AlAbsence, AlLineRule
from ..screen_util import emp_cols, emp_no_of_seq

SOURCE_TEXT = {"조직변동": "조직 변동", "매일점검": "매일 점검"}
STATUS_OPTIONS = [Option(value=v, label=v) for v in ("열림", "처리됨", "무시", "전체")]

ITEM_COLS = [
    F("check_seq", "점검 항목", "int", hidden=True),
    F("ref_table", "대상 테이블", hidden=True),
    F("ref_key", "대상 키", hidden=True),
    F("found_at", "발견일시", "datetime", readonly=True, width=140),
    F("kind", "종류", readonly=True, width=120),
    F("emp_text", "원인 사람", readonly=True, width=240),
    F("target_text", "대상", readonly=True, width=260),
    F("summary", "요약", readonly=True, width=320),
    F("status", "상태", readonly=True, width=60),
    F("handled_by_nm", "처리자", readonly=True, width=100),
    F("handled_at", "처리일시", "datetime", readonly=True, width=140),
    F("handle_note", "처리 메모", readonly=True, width=200),
    F("source_text", "출처", readonly=True, width=80),
]


@screen("02-08")
class CheckScreen(Screen):
    module = "al"
    name = "결재선점검현황"
    kind = "처리"
    buttons = ["query", "excel"]
    cond = [
        F("found_from", "발견일 시작", "date"),
        F("found_to", "발견일 끝", "date"),
        F("kind", "점검종류", "code", major="2513"),
        F("status", "상태", "select", options=STATUS_OPTIONS, default="열림"),
        F("emp_seq", "원인 사원", "help", help="sy_emp"),
    ]
    sheets = [Sheet(id="items", label="점검 항목", key=["check_seq"], columns=ITEM_COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_target")]
    actions = [
        Action(id="done", label="처리됨", need="rw", scope="rows", action_cd="AL.CHECK.CLOSE",
               params=[F("note", "처리 메모(대상에 문제가 남아 있으면 필수)")]),
        Action(id="ignore", label="무시", need="rw", scope="rows", action_cd="AL.CHECK.CLOSE",
               params=[F("note", "처리 메모", required=True)]),
    ]
    jumps = [Jump(id="open_target", label="대상 열기", target="02-05", **{"from": "items"})]

    # ------------------------------------------------------------ 읽기
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        today = clock.today()
        f, t = cond.get("found_from"), cond.get("found_to")
        if f is None and t is None:
            f, t = today - timedelta(days=30), today
        status = cond.get("status") or "열림"
        items = check_list(date_from=f, date_to=t, kind=code_name(cond["kind"], session=s) if cond.get("kind") else None,
                           status=None if status == "전체" else status, emp_no=emp_no_of_seq(s, cond.get("emp_seq")), session=s)
        rows = []
        for it in items:
            who = None
            if it["emp_no"]:
                who = f"{emp_label(it['emp_no'], 'short', session=s)} · {it['emp_no']}" + (f" · {it['change_text']}" if it["change_text"] else "")
            by = emp_of_user(it["handled_by"], session=s) if it["handled_by"] else None
            rows.append({"check_seq": it["check_seq"], "ref_table": it["ref_table"], "ref_key": it["ref_key"], "found_at": it["found_at"],
                         "kind": it["kind"], "emp_text": who, "target_text": it["target_text"], "summary": it["summary"], "status": it["status"],
                         "handled_by_nm": emp_label(by, "short", session=s) if by else None, "handled_at": it["handled_at"],
                         "handle_note": it["handle_note"], "source_text": SOURCE_TEXT.get(it["source"], it["source"])})
        return {"head": None, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 버튼
    @staticmethod
    def _close(ctx: ScreenContext, rows: list[dict], what: str, note: str | None) -> dict:
        seqs = [int(r["check_seq"]) for r in rows if r.get("check_seq")]
        if not seqs:
            raise Invalid("점검 항목을 고르십시오.")
        out = [check_close(n, what, note, user=ctx.user, session=ctx.session) for n in seqs]
        left = [o["check_seq"] for o in out if o["remaining_problem"]]
        msg = f"{len(out)}건을 {what}(으)로 닫았습니다."
        if left:
            msg += f" 대상에 문제가 남아 있었지만 메모를 남기고 닫았습니다({len(left)}건)."
        return {"message": msg, "result": {"closed": [o["check_seq"] for o in out]}}

    def action_done(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._close(ctx, rows, "처리됨", params.get("note"))

    def action_ignore(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._close(ctx, rows, "무시", params.get("note"))

    # ------------------------------------------------------------ Jump
    def jump_open_target(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("열 점검 항목을 고르십시오.")
        r = rows[0]
        table, key = r.get("ref_table"), str(r.get("ref_key") or "")
        if table == "al_absence":
            a = s.get(AlAbsence, int(key)) if key.isdigit() else None
            if a is None:
                raise Invalid("대상 부재 설정이 없어졌습니다.")
            return {"program_id": "02-05", "cond": {**emp_cols(s, "emp", a.emp_no), "period_from": a.from_date, "period_to": a.to_date}}
        if table == "al_line_rule_step":
            rule = s.get(AlLineRule, int(key.split(":")[0]))
            if rule is None:
                raise Invalid("대상 규칙이 없어졌습니다.")
            return {"program_id": "02-03", "cond": {"form_seq": rule.form_seq}}
        if table == "al_duty_rank":
            return {"program_id": "02-04", "cond": {}}
        if table == "fm_seal_grant":
            return {"program_id": "02-02", "cond": {}}
        raise Invalid("개인 즐겨찾는 결재선은 건수만 보이는 개인 설정이라 대상을 열 수 없습니다.")
