"""01-09 알림 규칙(알림 설정) (설계서 01 5.9절). 설정 > 알림 설정, 메뉴 `SET10`. 두 번째 화면은 01-10 알림 발송 기록.

배치: 왼쪽 표(`rules`, 행을 고르면 오른쪽 상세) + 오른쪽 머리(틀 고치기). 건수 배지 5개(즉시 / 일일 / 주간 / 사용 안 함 / 전체).

규칙 [자체]
1. 규칙 행은 담당 문서가 seed로 넣는다. 여기서는 중요도·메일·화면·수신자가 끌 수 있음·사용과 문구 틀(제목·줄·블록·링크)만 고친다.
   발송 시점·메일 묶음·수신자·필수·추출 처리는 판정의 일부라 고칠 수 없다(서버가 요청 값을 무시한다).
2. 담당 문서가 `필수`로 seed한 규칙은 `사용`과 `수신자가 끌 수 있음`을 바꿀 수 없다(409가 아니라 칸 오류 422).
3. `미리 보기`: 선택한 규칙의 틀을 견본 값으로 채워 제목·문구·링크를 보인다. `시험 발송`: 누른 사람에게만 견본 메일 한 통(알림 기록에 시험 표시).
4. 변경은 감사 기록 `알림규칙변경`(바뀐 칸의 이전·이후)에 남는다. 이 화면에는 행 추가·삭제가 없다.
- 틀 검사: 길이(제목 200·줄 500·링크 300자), 블록 틀은 `{"blocks":[{"title","rows","columns":[[열 이름,행의 키],…]}]}` JSON이어야 한다(비우면 없음).
"""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Errors, Invalid, NotFound
from plant_common.mail import mask_email
from plant_common.screen import Action, F, Head, Layout, ScreenContext, Sheet, check_updated_at, screen

from ....screenbase import Badge, PmsScreen
from ..models import NtRule, SyUser
from ..nt_mail import preview, send_test
from ..services import audit

BOOLS = ("mail_yn", "screen_yn", "optout_yn", "use_yn")
LISTED = ["rule_seq", "rule_cd", "rule_name", "owner_doc", "timing_cd", "importance_cd", "mail_group_cd", "mail_yn", "screen_yn",
          "recipient_desc", "mandatory_yn", "optout_yn", "use_yn", "phase", "last_sent_at", "updated_at"]
TEMPLATES = {"title_tpl": ("제목 틀", 200), "line_tpl": ("줄 틀", 500), "link_tpl": ("링크 틀", 300)}

COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", readonly=True, width=200),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("timing_cd", "발송 시점", "code", major="1101", readonly=True, width=70),
    F("importance_cd", "중요도", "code", major="1102", required=True, width=70),
    F("mail_group_cd", "메일 묶음", "code", major="1103", readonly=True, width=120),
    F("mail_yn", "메일", "check", width=50),
    F("screen_yn", "화면", "check", width=50),
    F("recipient_desc", "수신자", readonly=True, width=200),
    F("mandatory_yn", "필수", "check", readonly=True, width=50),
    F("optout_yn", "수신자가 끌 수 있음", "check", width=110),
    F("use_yn", "사용", "check", width=50),
    F("phase", "차수", "int", readonly=True, width=50),
    F("last_sent_at", "마지막 발송일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]
HEAD = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True),
    F("rule_name", "알림 이름", readonly=True),
    F("title_tpl", "제목 틀"),
    F("line_tpl", "줄 틀", "textarea"),
    F("block_tpl", "블록 틀", "textarea"),
    F("link_tpl", "링크 틀"),
    F("param_desc", "틀에 쓸 수 있는 값 이름", "textarea", readonly=True),
    F("extractor", "대상 추출 처리", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]


def _b(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "예")


def _snap(r: NtRule) -> dict:
    return {"importance": code_name(r.importance_cd), "mail_yn": bool(r.mail_yn), "screen_yn": bool(r.screen_yn),
            "optout_yn": bool(r.optout_yn), "use_yn": bool(r.use_yn), "title_tpl": r.title_tpl, "line_tpl": r.line_tpl,
            "block_tpl": r.block_tpl, "link_tpl": r.link_tpl}


@screen("01-09")
class RuleScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET10"
    in_menu = True
    menu_label = "알림 규칙"
    name = "알림 규칙"
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["rules"], left_width=640)
    badges = [Badge("imm", "즉시", {"timing_cd": "@code:1101:즉시", "use_yn": ""}),
              Badge("daily", "일일", {"timing_cd": "@code:1101:일일", "use_yn": ""}),
              Badge("weekly", "주간", {"timing_cd": "@code:1101:주간", "use_yn": ""}),
              Badge("off", "사용 안 함", {"timing_cd": None, "use_yn": "0"}),
              Badge("all", "전체", {"timing_cd": None, "use_yn": ""})]
    cond = [F("owner_doc", "담당 문서", "select", options=[{"value": "", "label": "전체"}] + [
                {"value": f"{i:02d}", "label": f"{i:02d}"} for i in range(1, 7)]),
            F("timing_cd", "발송 시점", "code", major="1101"),
            F("use_yn", "사용", "select", options=[{"value": "", "label": "전체"}, {"value": "1", "label": "사용"},
                                                   {"value": "0", "label": "사용 안 함"}])]
    head = Head(key=["rule_seq"], fields=HEAD)
    sheets = [Sheet(id="rules", label="알림 규칙", key=["rule_seq"], columns=COLS, row_add=False, row_delete=False, select_query=True)]
    actions = [Action(id="preview", label="미리 보기", need="read", scope="doc"),
               Action(id="test_send", label="시험 발송", need="rw", scope="doc",
                      ask="선택한 규칙의 견본 메일을 내 이메일로 한 통 보냅니다. 계속하시겠습니까?")]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            r = self._rule(s, key)
            return {"head": {c.name: getattr(r, c.name, None) for c in HEAD}, "sheets": {}}
        q = select(NtRule).order_by(NtRule.owner_doc, NtRule.sort_no, NtRule.rule_seq)
        rows_all = list(s.scalars(q))
        by_doc = [r for r in rows_all if not cond.get("owner_doc") or r.owner_doc == cond["owner_doc"]]
        shown = by_doc
        if cond.get("timing_cd"):
            shown = [r for r in shown if r.timing_cd == cond["timing_cd"]]
        if cond.get("use_yn") in ("0", "1"):
            shown = [r for r in shown if bool(r.use_yn) == (cond["use_yn"] == "1")]
        t = {n: code("1101", n) for n in ("즉시", "일일", "주간")}
        badges = {"imm": sum(1 for r in by_doc if r.timing_cd == t["즉시"]), "daily": sum(1 for r in by_doc if r.timing_cd == t["일일"]),
                  "weekly": sum(1 for r in by_doc if r.timing_cd == t["주간"]), "off": sum(1 for r in by_doc if not r.use_yn),
                  "all": len(by_doc)}
        return {"head": None, "sheets": {"rules": {"rows": [{n: getattr(r, n) for n in LISTED} for r in shown]}}, "badges": badges}

    @staticmethod
    def _rule(s, key: dict | None) -> NtRule:
        seq = (key or {}).get("rule_seq")
        r = s.get(NtRule, int(seq)) if seq is not None else None
        if r is None:
            raise NotFound("알림 규칙이 없습니다. 다시 조회하십시오.")
        return r

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changes: dict[int, tuple[NtRule, dict]] = {}
        for i, row in enumerate(sheets.get("rules", [])):
            if row.get("_state") in ("A", "D"):
                errs.add("rules", i, None, "알림 규칙은 담당 문서가 seed로 넣습니다. 여기서는 값만 바꿉니다.")
                continue
            if row.get("_state") != "U":
                continue
            r = s.get(NtRule, int(row.get("rule_seq") or 0))
            if r is None:
                errs.add("rules", i, "rule_seq", "이미 없는 규칙입니다. 다시 조회하십시오.")
                continue
            check_updated_at(r, row.get("updated_at"))
            new = {"importance_cd": row.get("importance_cd") or r.importance_cd}
            for n in BOOLS:
                new[n] = _b(row[n]) if n in row else bool(getattr(r, n))
            if r.mandatory_yn:  # 규칙 2: 필수 규칙은 사용·수신자가 끌 수 있음을 바꿀 수 없다
                if not new["use_yn"]:
                    errs.add("rules", i, "use_yn", f"'{r.rule_name}'은 필수 알림이라 사용을 끌 수 없습니다.")
                if new["optout_yn"]:
                    errs.add("rules", i, "optout_yn", f"'{r.rule_name}'은 필수 알림이라 수신자가 끌 수 있게 할 수 없습니다.")
            changes[r.rule_seq] = (r, new)
        if head and head.get("rule_seq") is not None:
            r = self._rule(s, head)
            check_updated_at(r, head.get("updated_at"))
            tpl = {n: (head.get(n) or "").strip() for n in (*TEMPLATES, "block_tpl")}
            for n, (label, size) in TEMPLATES.items():
                if len(tpl[n]) > size:
                    errs.add("head", None, n, f"{label}은 {size}자까지입니다.")
            if not tpl["line_tpl"]:
                errs.add("head", None, "line_tpl", "줄 틀은 비울 수 없습니다.")
            if tpl["block_tpl"]:
                try:
                    blocks = json.loads(tpl["block_tpl"])["blocks"]
                    ok = isinstance(blocks, list) and all(isinstance(b, dict) and "rows" in b and isinstance(b.get("columns"), list)
                                                          for b in blocks)
                except (ValueError, KeyError, TypeError):
                    ok = False
                if not ok:
                    errs.add("head", None, "block_tpl", '블록 틀은 {"blocks":[{"title","rows","columns":[[열 이름,행의 키]]}]} 모양이어야 합니다.')
            cur = changes.get(r.rule_seq, (r, {}))[1]
            changes[r.rule_seq] = (r, {**cur, **tpl})
        errs.raise_if_any("입력값을 확인하십시오.")
        done = 0
        for r, new in changes.values():
            before = _snap(r)
            if "importance_cd" in new:
                r.importance_cd = new["importance_cd"]
            for n in BOOLS:
                if n in new:
                    setattr(r, n, new[n])
            for n in (*TEMPLATES, "block_tpl"):
                if n in new:
                    setattr(r, n, new[n] or (None if n == "block_tpl" else ""))
            s.flush()
            after = _snap(r)
            diff = [k for k in after if after[k] != before[k]]
            if diff:
                done += 1
                audit("알림규칙변경", "nt_rule", r.rule_seq, f"{r.rule_cd} {r.rule_name}",
                      {k: before[k] for k in diff}, {k: after[k] for k in diff}, session=s)
        return {"key": {"rule_seq": head["rule_seq"]} if head and head.get("rule_seq") is not None else None,
                "message": f"저장했습니다({done}건 바뀜)." if done else "바뀐 것이 없습니다."}

    # ---------- 미리 보기·시험 발송 ----------
    def _target(self, ctx: ScreenContext, key, rows) -> NtRule:
        seq = (key or {}).get("rule_seq") or (rows[0].get("rule_seq") if rows else None)
        if seq is None:
            raise Invalid("왼쪽에서 규칙을 고르십시오.")
        return self._rule(ctx.session, {"rule_seq": seq})

    def action_preview(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        pv = preview(ctx.session, self._target(ctx, key, rows))
        text = f"제목: {pv['title']}\n문구: {pv['line']}\n바로가기: {pv['link']}"
        for b in pv["blocks"]:
            text += f"\n블록 {b['title']}: {' | '.join(b['columns'])}"
        return {"message": text, "result": pv}

    def action_test_send(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        rule = self._target(ctx, key, rows)
        me = s.get(SyUser, ctx.user.user_seq)
        mail = send_test(s, rule, me)
        ok = mail.status_cd == code("1104", "발송")
        msg = (f"시험 메일을 {mask_email(me.email)}로 보냈습니다." if ok
               else f"시험 메일을 보내지 못했습니다: {mail.last_error or '메일 서버 오류'}")
        return {"message": msg, "result": {"mail_seq": mail.mail_seq, "sent": ok}}
