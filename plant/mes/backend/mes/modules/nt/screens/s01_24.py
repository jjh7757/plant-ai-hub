"""01-24 알림설정 (MES 01 5.24절, 7.12절, 12절).

- 탭 [규칙]: 규칙 행(담당 문서가 seed로 넣는다)의 사용·메일·화면·POP 띠·중요도·수신자가 끌 수 있음·문구 틀만 고친다.
  필수 규칙은 사용과 끌 수 있음을 바꿀 수 없다. 규칙의 변경은 데이터 변경 기록(`nt_rule`, 7.15절)에 자동으로 남는다.
  설계서의 "행을 두 번 누르면 상세 창"은 화면 틀에 상세 창이 없어 제목 틀·줄 틀·링크 틀·자리표시자 목록·대상 추출 처리를
  같은 시트의 열로 두었다(12절).
- 탭 [배치 실행]·[메일]·[알림]: 발송 기록. 설계서의 하위 탭은 화면 틀에 없어 같은 줄의 탭으로 놓았다(12절). 모두 읽기만 한다.
- [미리 보기]: 고른 규칙의 문구 틀을 자리표시자 모양으로 보인다. [시험 발송]: 누른 사람의 작업자 이메일에만 견본 한 통(메일 기록에 남는다).
- [본문 보기]: 메일의 저장된(가림 처리 뒤) 본문을 보인다.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...sy.admin_services import user_names
from ...sy.models import SyJob, SyJobRun
from ...md.models import MdCrew, MdWorker
from ..models import NtItem, NtMail, NtRule
from ..services import placeholders, render_sample, send_test_mail
from ...sy.screens._common import audit_cols, fill_audit, truth
from ...sy.services import code_name

PID = "01-24"
LIMIT = 300
TASK_DAILY = "NT.DAILY"

RULE_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", readonly=True, width=220),
    F("owner_doc", "담당 문서", readonly=True, width=60),
    F("timing", "시점", "code", major="1522", readonly=True, width=60),
    F("importance", "중요도", "code", major="1523", width=70),
    F("mail_group", "메일 묶음", "code", major="1524", readonly=True, width=110),
    F("mail_yn", "메일", "check", width=50),
    F("screen_yn", "화면", "check", width=50),
    F("pop_yn", "POP 띠", "check", width=60),
    F("recipient_desc", "수신자", readonly=True, width=200),
    F("mandatory_yn", "필수", "check", readonly=True, width=50),
    F("optout_yn", "수신자가 끌 수 있음", "check", width=110),
    F("use_yn", "사용", "check", width=50),
    F("last_sent_at", "마지막 발송일시", "datetime", readonly=True, width=140),
    F("title_tpl", "제목 틀", width=240),
    F("line_tpl", "줄 틀", width=380),
    F("link_tpl", "링크 틀", width=180),
    F("param_desc", "자리표시자 목록", readonly=True, width=320),
    F("extractor", "대상 추출 처리", readonly=True, width=120),
] + audit_cols()

RUN_COLS = [
    F("base_date", "기준일", "date", readonly=True, width=90),
    F("started_at", "시작", "datetime", readonly=True, width=140),
    F("ended_at", "종료", "datetime", readonly=True, width=140),
    F("wait_min", "선행 대기", "int", readonly=True, width=70),
    F("item_cnt", "넣은 알림 수", "int", readonly=True, width=90),
    F("mail_cnt", "메일 수", "int", readonly=True, width=70),
    F("result_nm", "결과", readonly=True, width=70),
    F("mes_detail", "상세", readonly=True, width=360),
]
MAIL_COLS = [
    F("mail_seq", "메일", "int", hidden=True),
    F("queued_at", "대기일시", "datetime", readonly=True, width=140),
    F("sent_at", "발송일시", "datetime", readonly=True, width=140),
    F("recipient", "수신자", readonly=True, width=110),
    F("to_addr", "받는 주소", readonly=True, width=180),
    F("subject", "제목", readonly=True, width=300),
    F("item_count", "알림 수", "int", readonly=True, width=70),
    F("status", "상태", "code", major="1525", readonly=True, width=70),
    F("try_count", "시도횟수", "int", readonly=True, width=70),
    F("last_error", "마지막 오류", readonly=True, width=240),
]
ITEM_COLS = [
    F("item_seq", "알림", "int", hidden=True),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("rule_cd", "규칙", readonly=True, width=150),
    F("recipient", "수신자 또는 작업반", readonly=True, width=130),
    F("message", "문구", readonly=True, width=420),
    F("importance", "중요도", "code", major="1523", readonly=True, width=70),
    F("read_at", "읽은 시각", "datetime", readonly=True, width=140),
    F("read_by", "읽은 사람", readonly=True, width=90),
    F("mail_status", "메일 상태", "code", major="1525", readonly=True, width=80),
    F("created_src", "넣은 곳", readonly=True, width=160),
]


def _span(cond: dict, col):
    """기준일 기간 조건 → (시작 시각, 끝 시각(미포함))의 where 목록."""
    out = []
    if cond.get("base_date_from"):
        out.append(col >= datetime.combine(cond["base_date_from"], time.min))
    if cond.get("base_date_to"):
        out.append(col < datetime.combine(cond["base_date_to"] + timedelta(days=1), time.min))
    return out


@screen(PID)
class AlertSettingScreen(Screen):
    module = "nt"
    name = "알림설정"
    kind = "설정"
    buttons = ["query", "save"]
    actions = [
        Action(id="preview", label="미리 보기", need="read", scope="rows"),
        Action(id="test_send", label="시험 발송", need="rw", scope="rows",
               ask="고른 규칙의 견본 메일을 내 이메일에 한 통 보냅니다. 계속하시겠습니까?"),
        Action(id="view_body", label="본문 보기", need="read", scope="rows"),
    ]
    cond = [
        F("base_date_from", "기준일(부터)", "date"),
        F("base_date_to", "기준일(까지)", "date"),
    ]
    tabs = [Tab(id="rules", label="규칙", blocks=["rules"]),
            Tab(id="runs", label="배치 실행", blocks=["runs"]),
            Tab(id="mails", label="메일", blocks=["mails"]),
            Tab(id="items", label="알림", blocks=["items"])]
    sheets = [
        Sheet(id="rules", label="규칙", key=["rule_seq"], columns=RULE_COLS, row_add=False, row_delete=False),
        Sheet(id="runs", label="배치 실행", key=["base_date", "started_at"], columns=RUN_COLS, editable=False,
              row_add=False, row_delete=False),
        Sheet(id="mails", label="메일", key=["mail_seq"], columns=MAIL_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="items", label="알림", key=["item_seq"], columns=ITEM_COLS, editable=False, row_add=False,
              row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rules = list(s.scalars(select(NtRule).order_by(NtRule.owner_doc, NtRule.sort_no, NtRule.rule_cd)))
        rule_rows = []
        for r in rules:
            rule_rows.append({c.name: getattr(r, c.name, None) for c in RULE_COLS
                              if c.name not in ("updated_by_nm",)})
        fill_audit(s, rule_rows, rules)
        return {"head": None, "sheets": {
            "rules": {"rows": rule_rows},
            "runs": {"rows": self._runs(s, cond)},
            "mails": {"rows": self._mails(s, cond)},
            "items": {"rows": self._items(s, cond, {r.rule_seq: r.rule_cd for r in rules})},
        }}

    def _runs(self, s, cond: dict) -> list[dict]:
        q = (select(SyJobRun).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name == TASK_DAILY)
             .order_by(SyJobRun.run_seq.desc()).limit(LIMIT))
        if cond.get("base_date_from"):
            q = q.where(SyJobRun.base_date >= cond["base_date_from"])
        if cond.get("base_date_to"):
            q = q.where(SyJobRun.base_date <= cond["base_date_to"])
        out = []
        for r in s.scalars(q):
            mails = len(list(s.scalars(select(NtMail.mail_seq).where(NtMail.job_run_seq == r.run_seq))))
            out.append({"base_date": r.base_date, "started_at": r.started_at, "ended_at": r.ended_at,
                        "wait_min": r.wait_min, "item_cnt": r.processed_count, "mail_cnt": mails,
                        "result_nm": code_name(r.mes_result, session=s), "mes_detail": r.mes_detail})
        return out

    def _mails(self, s, cond: dict) -> list[dict]:
        q = select(NtMail).order_by(NtMail.mail_seq.desc()).limit(LIMIT)
        for w in _span(cond, NtMail.queued_at):
            q = q.where(w)
        mails = list(s.scalars(q))
        names = user_names(s, {m.recipient_user_seq for m in mails})
        return [{"mail_seq": m.mail_seq, "queued_at": m.queued_at, "sent_at": m.sent_at,
                 "recipient": names.get(m.recipient_user_seq), "to_addr": m.to_addr, "subject": m.subject,
                 "item_count": m.item_count, "status": m.status, "try_count": m.try_count, "last_error": m.last_error}
                for m in mails]

    def _items(self, s, cond: dict, rule_cds: dict[int, str]) -> list[dict]:
        q = select(NtItem).order_by(NtItem.item_seq.desc()).limit(LIMIT)
        for w in _span(cond, NtItem.created_at):
            q = q.where(w)
        items = list(s.scalars(q))
        names = user_names(s, {i.recipient_user_seq for i in items})
        crews = {c.crew_seq: c.crew_name for c in s.scalars(select(MdCrew).where(MdCrew.crew_seq.in_(
            {i.recipient_crew_seq for i in items if i.recipient_crew_seq})))}
        workers = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(
            {i.read_by_worker_seq for i in items if i.read_by_worker_seq})))}
        out = []
        for i in items:
            who = (f"작업반 {crews.get(i.recipient_crew_seq, i.recipient_crew_seq)}" if i.recipient_crew_seq
                   else names.get(i.recipient_user_seq))
            out.append({"item_seq": i.item_seq, "created_at": i.created_at, "rule_cd": rule_cds.get(i.rule_seq),
                        "recipient": who, "message": i.message, "importance": i.importance, "read_at": i.read_at,
                        "read_by": workers.get(i.read_by_worker_seq), "mail_status": i.mail_status,
                        "created_src": i.created_src})
        return out

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("rules", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("알림 규칙은 화면에서 더하거나 지울 수 없습니다. 규칙은 담당 문서가 정합니다.")
            if st != "U":
                continue
            rule = s.get(NtRule, r.get("rule_seq")) if r.get("rule_seq") else None
            if rule is None:
                errs.add("rules", i, "rule_seq", "없는 규칙입니다. 다시 조회하십시오.")
                continue
            check_updated_at(rule, r.get("updated_at"))
            new = {"mail_yn": truth(r.get("mail_yn")), "screen_yn": truth(r.get("screen_yn")),
                   "pop_yn": truth(r.get("pop_yn")), "optout_yn": truth(r.get("optout_yn")),
                   "use_yn": truth(r.get("use_yn")), "importance": r.get("importance") or rule.importance,
                   "title_tpl": (r.get("title_tpl") or "").strip(), "line_tpl": (r.get("line_tpl") or "").strip(),
                   "link_tpl": (r.get("link_tpl") or "").strip()}
            if rule.mandatory_yn and (new["use_yn"] != bool(rule.use_yn) or new["optout_yn"] != bool(rule.optout_yn)):
                errs.add("rules", i, "use_yn", f"{rule.rule_cd}: 필수 규칙은 사용과 '수신자가 끌 수 있음'을 바꿀 수 없습니다.")
                continue
            if rule.mandatory_yn and new["optout_yn"]:
                errs.add("rules", i, "optout_yn", f"{rule.rule_cd}: 필수 규칙은 수신자가 끌 수 없습니다.")
                continue
            if not code_name(new["importance"], session=s) or new["importance"][:4] != "1523":
                errs.add("rules", i, "importance", f"{rule.rule_cd}: 중요도가 올바르지 않습니다.")
                continue
            bad = False
            for col, lim, label in (("title_tpl", 200, "제목 틀"), ("line_tpl", 500, "줄 틀"), ("link_tpl", 300, "링크 틀")):
                if len(new[col]) > lim:
                    errs.add("rules", i, col, f"{rule.rule_cd}: {label}은 {lim}자까지입니다.")
                    bad = True
            known = placeholders(rule.param_desc)
            if known:  # 자리표시자 목록에 없는 이름을 쓰면 값이 안 들어가 빈 칸이 된다. 오타를 막는다
                for col, label in (("title_tpl", "제목 틀"), ("line_tpl", "줄 틀"), ("link_tpl", "링크 틀")):
                    extra = placeholders(new[col]) - known
                    if extra:
                        errs.add("rules", i, col, f"{rule.rule_cd}: {label}에 목록에 없는 자리표시자가 있습니다: "
                                                  f"{', '.join('{' + x + '}' for x in sorted(extra))}")
                        bad = True
            if bad:
                continue
            changed = False
            for k, v in new.items():
                if getattr(rule, k) != v:
                    setattr(rule, k, v)
                    changed = True
            n += int(changed)
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- 처리 ----------
    def _rule_of(self, s, rows: list[dict]) -> NtRule:
        if not rows or not rows[0].get("rule_seq"):
            raise Invalid("규칙 탭에서 규칙을 고르십시오.")
        rule = s.get(NtRule, int(rows[0]["rule_seq"]))
        if rule is None:
            raise NotFound("없는 규칙입니다.")
        return rule

    def action_preview(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        r = self._rule_of(ctx.session, rows)
        parts = [f"제목: {render_sample(r.title_tpl) or '(없음)'}", f"줄: {render_sample(r.line_tpl)}",
                 f"링크: {render_sample(r.link_tpl) or '(없음)'}"]
        return {"message": " / ".join(parts), "result": {"title": render_sample(r.title_tpl),
                                                        "line": render_sample(r.line_tpl),
                                                        "link": render_sample(r.link_tpl)}}

    def action_test_send(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        r = self._rule_of(ctx.session, rows)
        return {"message": send_test_mail(r, ctx.user.user_seq, session=ctx.session)}

    def action_view_body(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows or not rows[0].get("mail_seq"):
            raise Invalid("메일 탭에서 메일을 고르십시오.")
        m = ctx.session.get(NtMail, int(rows[0]["mail_seq"]))
        if m is None:
            raise NotFound("없는 메일입니다.")
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.body_html or "")).strip()  # 저장된 본문은 이미 가림 처리가 끝난 것이다
        return {"message": m.subject, "show": [{"label": "본문(가림 처리 뒤)", "value": text, "copy": False}]}

