"""01-17 알림설정 (그룹웨어 01 5.17절) — 설정 화면. 탭 [규칙]·[사용자 알림 구성표]·[알림 메시지 템플릿]·[리마인더]·[발송 기록].

- 규칙 행은 담당 문서가 seed로 넣는다. 여기서는 사용·화면·메일·중요도·수신자가 끌 수 있음·구성표·템플릿·리마인더 값만 고친다.
  필수 규칙은 사용과 끌 수 있음을 바꿀 수 없다. 틀에는 규칙의 자리표시자 목록에 있는 이름만 쓸 수 있다(저장 때 검사).
- [미리 보기](견본 값으로 카드 모양), [시험 발송](누른 사람에게만 견본 한 통). 이 화면은 `SYSADMIN`이 쓰고 `APPRADMIN`이 읽는다(8.1절).
  변경은 데이터 변경 기록(`sy_data_change_log`)에 남는다(`nt_rule`·`nt_rule_role`은 `__change_log__`).
- 탭 [알림 메시지 템플릿]의 항목 줄 목록은 칸 `card_lines_text` 하나에 한 줄에 하나씩 `이름 | 값 틀`로 적는다. 순서가 곧 카드의 순서다
  (화면 틀에는 선택한 행에 딸린 시트의 새 행을 만들 길이 없어 칸 하나로 두었다).
- 탭 [발송 기록]은 세 시트(배치 실행·메일·알림)를 위아래로 둔다(화면 틀에 하위 탭이 없다). 조회조건 `기준일`로 기간을 좁힌다.
  [본문 보기]는 등급 대외비 이상 알림이 든 메일이면 요약만 보인다(시스템관리자가 결재 문서 내용을 보지 못해야 하므로).
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import mail
from plant_common.codes import code, code_name
from plant_common.errors import Errors, Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ...sy.models import SyJob, SyJobRun, SyUser
from ...sy.services import env_int, grade_level
from .. import cards, mailing
from ..models import NtItem, NtMail, NtRule, NtRuleRole
from ..services import allowed_role_codes, get_rule

LIMIT = 500
ROLES = ["본인", "기안자", "결재자", "협조자", "수신자", "열람자", "원결재자", "대결자", "결재관리자", "시스템관리자", "보안감사"]

RULE_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", required=True, width=240),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("timing", "시점", "code", major="1521", readonly=True, width=60),
    F("importance", "중요도", "code", major="1522", required=True, width=70),
    F("mail_group", "메일 묶음", "code", major="1523", readonly=True, width=100),
    F("screen_yn", "화면", "check", width=50),
    F("mail_yn", "메일", "check", width=50),
    F("mandatory_yn", "필수", "check", readonly=True, width=50),
    F("optout_yn", "수신자가 끌 수 있음", "check", width=110),
    F("remind_yn", "리마인더", "check", readonly=True, width=70),
    F("use_yn", "사용", "check", width=50),
    F("last_sent_at", "마지막 발송일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

MATRIX_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", readonly=True, width=220),
    F("allowed", "허용 역할", hidden=True, readonly=True),
] + [c for i, role in enumerate(ROLES) for c in (F(f"s{i}", f"{role} 화면", "check", width=70),
                                                   F(f"m{i}", f"{role} 메일", "check", width=70))]

TPL_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", readonly=True, width=200),
    F("card_title_tpl", "카드 제목 틀", required=True, width=200),
    F("card_head_tpl", "머리 줄 틀", width=300),
    F("card_lines_text", "항목 줄 목록(한 줄에 `이름 | 값 틀`)", "textarea", width=360),
    F("button_label", "버튼 이름", width=100),
    F("link_tpl", "링크 틀", required=True, width=200),
    F("mail_subject_tpl", "메일 제목 틀", width=240),
    F("param_desc", "자리표시자 목록", readonly=True, width=360),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

REMIND_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙코드", readonly=True, width=150),
    F("rule_name", "알림 이름", readonly=True, width=200),
    F("remind_first_days", "첫 기준(영업일)", "int", width=100),
    F("remind_interval_days", "간격(영업일)", "int", width=100),
    F("remind_max", "최대 횟수", "int", width=80),
    F("remind_escalate_role", "최대를 넘으면 알릴 역할", "code", major="1525", width=150),
    F("env_hint", "비우면(환경설정 값)", readonly=True, width=160),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

RUN_COLS = [
    F("run_seq", "실행", "int", hidden=True),
    F("base_date", "기준일", "date", readonly=True, width=90),
    F("task_name", "작업", readonly=True, width=110),
    F("started_at", "시작", "datetime", readonly=True, width=140),
    F("ended_at", "종료", "datetime", readonly=True, width=140),
    F("wait_min", "선행 대기(분)", "int", readonly=True, width=90),
    F("n_put", "넣은 알림 수", "int", readonly=True, width=90),
    F("n_remind", "다시 알린 수", "int", readonly=True, width=90),
    F("n_mail", "메일 수", "int", readonly=True, width=70),
    F("result", "결과", readonly=True, width=70),
    F("detail", "상세", readonly=True, width=360),
]

MAIL_COLS = [
    F("mail_seq", "메일", "int", hidden=True),
    F("queued_at", "대기일시", "datetime", readonly=True, width=140),
    F("sent_at", "발송일시", "datetime", readonly=True, width=140),
    F("recipient", "수신자", readonly=True, width=100),
    F("to_masked", "받는 주소", readonly=True, width=170),
    F("subject", "제목", readonly=True, width=300),
    F("item_count", "알림 수", "int", readonly=True, width=70),
    F("status", "상태", "code", major="1524", readonly=True, width=70),
    F("try_count", "시도횟수", "int", readonly=True, width=70),
    F("last_error", "마지막 오류", readonly=True, width=240),
]

ITEM_COLS = [
    F("item_seq", "알림", "int", hidden=True),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("rule_cd", "규칙", readonly=True, width=150),
    F("recipient", "수신자", readonly=True, width=100),
    F("role_cd", "역할", "code", major="1525", readonly=True, width=80),
    F("title", "카드 제목", readonly=True, width=240),
    F("importance", "중요도", "code", major="1522", readonly=True, width=70),
    F("remind_round", "리마인더 회차", "int", readonly=True, width=90),
    F("read_at", "읽은 시각", "datetime", readonly=True, width=140),
    F("mail_status", "메일 상태", "code", major="1524", readonly=True, width=80),
    F("created_src", "넣은 곳", readonly=True, width=120),
]

NT_TASKS = ("NT.MAIL.SEND", "NT.REMIND", "NT.DAILY")


def _sample(names) -> dict:
    return {n: f"〈{n}〉" for n in names}


@screen("01-17")
class NoticeScreen(Screen):
    module = "nt"
    name = "알림설정"
    kind = "설정"
    buttons = ["query", "save"]
    cond = [
        F("rule_cd", "규칙코드"),
        F("base_from", "기준일(부터)", "date"),
        F("base_to", "기준일(까지)", "date"),
    ]
    tabs = [
        Tab(id="t_rule", label="규칙", blocks=["rules"]),
        Tab(id="t_matrix", label="사용자 알림 구성표", blocks=["matrix"]),
        Tab(id="t_tpl", label="알림 메시지 템플릿", blocks=["tpl"]),
        Tab(id="t_remind", label="리마인더", blocks=["remind"]),
        Tab(id="t_log", label="발송 기록", blocks=["runs", "mails", "items"]),
    ]
    sheets = [
        Sheet(id="rules", label="규칙", key=["rule_seq"], columns=RULE_COLS, row_add=False, row_delete=False),
        Sheet(id="matrix", label="사용자 알림 구성표", key=["rule_seq"], columns=MATRIX_COLS, row_add=False, row_delete=False),
        Sheet(id="tpl", label="알림 메시지 템플릿", key=["rule_seq"], columns=TPL_COLS, row_add=False, row_delete=False),
        Sheet(id="remind", label="리마인더", key=["rule_seq"], columns=REMIND_COLS, row_add=False, row_delete=False),
        Sheet(id="runs", label="배치 실행", key=["run_seq"], columns=RUN_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="mails", label="메일", key=["mail_seq"], columns=MAIL_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="items", label="알림", key=["item_seq"], columns=ITEM_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="preview", label="미리 보기", need="read", scope="rows"),
        Action(id="test_send", label="시험 발송", need="rw", scope="rows",
               ask="고른 규칙의 견본 메일 한 통을 내 메일로 보냅니다."),
        Action(id="mail_body", label="본문 보기", need="read", scope="rows"),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(NtRule).order_by(NtRule.owner_doc, NtRule.sort_no, NtRule.rule_cd)
        if cond.get("rule_cd"):
            q = q.where(NtRule.rule_cd.contains(cond["rule_cd"].strip().upper()))
        rules = list(s.scalars(q))
        by_role = {code("1525", r, session=s): i for i, r in enumerate(ROLES)}
        cells = {}
        for rr in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq.in_([r.rule_seq for r in rules] or [0]))):
            cells.setdefault(rr.rule_seq, {})[rr.role_cd] = rr
        out_rules, out_matrix, out_tpl, out_remind = [], [], [], []
        defaults = (env_int("nt.remind_biz_days", 2, session=s), env_int("nt.remind_interval_biz_days", 1, session=s),
                    env_int("nt.remind_max", 3, session=s))
        for r in rules:
            out_rules.append({c.name: getattr(r, c.name, None) for c in RULE_COLS})
            allowed = allowed_role_codes(r)
            m = {"rule_seq": r.rule_seq, "rule_cd": r.rule_cd, "rule_name": r.rule_name,
                 "allowed": ",".join(code_name(a, session=s) or a for a in sorted(allowed))}
            for i in range(len(ROLES)):
                m[f"s{i}"], m[f"m{i}"] = False, False
            for rc, rr in cells.get(r.rule_seq, {}).items():
                i = by_role.get(rc)
                if i is not None:
                    m[f"s{i}"], m[f"m{i}"] = bool(rr.screen_yn), bool(rr.mail_yn)
            out_matrix.append(m)
            t = {c.name: getattr(r, c.name, None) for c in TPL_COLS if c.name != "card_lines_text"}
            t["card_lines_text"] = "\n".join(f"{ln['label']} | {ln['value_tpl']}" for ln in cards.lines_of(r.card_lines))
            out_tpl.append(t)
            if r.remind_yn:
                d = {c.name: getattr(r, c.name, None) for c in REMIND_COLS if c.name != "env_hint"}
                d["env_hint"] = f"{defaults[0]} / {defaults[1]} / {defaults[2]}"
                out_remind.append(d)
        return {"head": None, "sheets": {"rules": {"rows": out_rules}, "matrix": {"rows": out_matrix},
                                         "tpl": {"rows": out_tpl}, "remind": {"rows": out_remind},
                                         "runs": {"rows": self._runs(s, cond)}, "mails": {"rows": self._mails(s, cond)},
                                         "items": {"rows": self._items(s, cond)}}}

    @staticmethod
    def _range(col, cond: dict, q):
        if cond.get("base_from"):
            q = q.where(col >= cond["base_from"])
        if cond.get("base_to"):
            q = q.where(col <= cond["base_to"])
        return q

    def _runs(self, s, cond: dict) -> list[dict]:
        q = (select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name.in_(NT_TASKS)))
        q = self._range(SyJobRun.base_date, cond, q).order_by(SyJobRun.run_seq.desc()).limit(LIMIT)
        rows = []
        for run, job in s.execute(q):
            n_put = n_remind = 0
            if job.task_name != "NT.MAIL.SEND":
                base = select(func.count()).select_from(NtItem).where(NtItem.created_src == job.task_name,
                                                                      NtItem.base_date == run.base_date)
                n_put = s.scalar(base.where(NtItem.remind_round == 0)) or 0
                n_remind = s.scalar(base.where(NtItem.remind_round > 0)) or 0
            n_mail = s.scalar(select(func.count()).select_from(NtMail).where(NtMail.job_run_seq == run.run_seq)) or 0
            rows.append({"run_seq": run.run_seq, "base_date": run.base_date, "task_name": job.task_name,
                         "started_at": run.started_at, "ended_at": run.ended_at, "wait_min": run.wait_min, "n_put": n_put,
                         "n_remind": n_remind, "n_mail": n_mail, "result": code_name(run.gw_result, session=s),
                         "detail": run.gw_detail})
        return rows

    def _mails(self, s, cond: dict) -> list[dict]:
        q = self._range(NtMail.base_date, cond, select(NtMail)).order_by(NtMail.mail_seq.desc()).limit(LIMIT)
        mails = list(s.scalars(q))
        names = self._user_names(s, {m.recipient_user_seq for m in mails})
        return [{**{c.name: getattr(m, c.name, None) for c in MAIL_COLS if c.name not in ("recipient", "to_masked")},
                 "recipient": names.get(m.recipient_user_seq), "to_masked": mail.mask_email(m.to_addr)} for m in mails]

    def _items(self, s, cond: dict) -> list[dict]:
        q = select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
        if cond.get("rule_cd"):
            q = q.where(NtRule.rule_cd.contains(cond["rule_cd"].strip().upper()))
        q = self._range(NtItem.base_date, cond, q).order_by(NtItem.item_seq.desc()).limit(LIMIT)
        found = list(s.execute(q))
        names = self._user_names(s, {it.recipient_user_seq for it, _ in found})
        return [{"item_seq": it.item_seq, "created_at": it.created_at, "rule_cd": r.rule_cd,
                 "recipient": names.get(it.recipient_user_seq), "role_cd": it.role_cd, "title": cards.loads(it.card_json)["title"],
                 "importance": it.importance, "remind_round": it.remind_round, "read_at": it.read_at,
                 "mail_status": it.mail_status, "created_src": it.created_src} for it, r in found]

    @staticmethod
    def _user_names(s, seqs: set) -> dict:
        if not seqs:
            return {}
        return {u.user_seq: u.user_id for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(seqs)))}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0
        if sheets.get("rules"):
            n += self._save_rules(s, sheets["rules"])
        if sheets.get("matrix"):
            n += self._save_matrix(s, sheets["matrix"])
        if sheets.get("tpl"):
            n += self._save_tpl(s, sheets["tpl"])
        if sheets.get("remind"):
            n += self._save_remind(s, sheets["remind"])
        return {"key": None, "message": f"저장했습니다({n}건)."}

    def _save_rules(self, s, rows: list[dict]) -> int:
        def validate(row: dict, i: int, errs: Errors) -> None:
            r = s.get(NtRule, row.get("rule_seq"))
            if r is None:
                return
            if r.mandatory_yn and not row.get("use_yn"):
                errs.add("rules", i, "use_yn", f"필수 규칙 {r.rule_cd}은(는) 사용을 끌 수 없습니다.")
            if r.mandatory_yn and row.get("optout_yn"):
                errs.add("rules", i, "optout_yn", f"필수 규칙 {r.rule_cd}은(는) 수신자가 끌 수 있게 바꿀 수 없습니다.")

        rows = [r for r in rows if r.get("_state") == "U"]
        return len(save_rows(s, NtRule, rows, parent={}, fields=RULE_COLS, block="rules", serl=None, key=["rule_seq"],
                             validate=validate))

    def _save_matrix(self, s, rows: list[dict]) -> int:
        errs, n = Errors(), 0
        role_cds = [code("1525", r, session=s) for r in ROLES]
        for i, row in enumerate(rows):
            if row.get("_state") != "U":
                continue
            rule = s.get(NtRule, row.get("rule_seq"))
            if rule is None:
                errs.add("matrix", i, "rule_seq", "이미 지워졌거나 없는 규칙입니다. 다시 조회하십시오.")
                continue
            allowed = allowed_role_codes(rule)
            for k, rc in enumerate(role_cds):
                sc, ml = bool(row.get(f"s{k}")), bool(row.get(f"m{k}"))
                if (sc or ml) and rc not in allowed:
                    errs.add("matrix", i, f"s{k}", f"{rule.rule_cd}은(는) 수신 역할 '{ROLES[k]}'을(를) 쓸 수 없습니다.")
                    continue
                cell = s.get(NtRuleRole, (rule.rule_seq, rc))
                if sc or ml:
                    if cell is None:
                        s.add(NtRuleRole(rule_seq=rule.rule_seq, role_cd=rc, screen_yn=sc, mail_yn=ml))
                    else:
                        cell.screen_yn, cell.mail_yn = sc, ml
                elif cell is not None:  # 둘 다 끄면 행을 지운다(행이 없는 역할은 받지 않는다)
                    s.delete(cell)
            n += 1
        errs.raise_if_any()
        s.flush()
        return n

    def _save_tpl(self, s, rows: list[dict]) -> int:
        errs, n = Errors(), 0
        for i, row in enumerate(rows):
            if row.get("_state") != "U":
                continue
            rule = s.get(NtRule, row.get("rule_seq"))
            if rule is None:
                errs.add("tpl", i, "rule_seq", "이미 지워졌거나 없는 규칙입니다. 다시 조회하십시오.")
                continue
            lines = []
            for ln in (row.get("card_lines_text") or "").splitlines():
                if not ln.strip():
                    continue
                label, sep, value = ln.partition("|")
                if not sep or not label.strip():
                    errs.add("tpl", i, "card_lines_text", f"항목 줄은 `이름 | 값 틀` 꼴이어야 합니다: {ln.strip()[:40]}")
                    continue
                lines.append({"label": label.strip(), "value_tpl": value.strip()})
            names = cards.param_names(rule.param_desc) | set(cards.BUILTIN)
            used = cards.placeholders(row.get("card_title_tpl"), row.get("card_head_tpl"), row.get("link_tpl"),
                                      row.get("mail_subject_tpl"), *[ln["value_tpl"] for ln in lines])
            bad = sorted(used - names)
            if bad:
                errs.add("tpl", i, "card_title_tpl", f"{rule.rule_cd}의 자리표시자 목록에 없는 이름입니다: {', '.join(bad)}")
                continue
            rule.card_title_tpl = row.get("card_title_tpl") or ""
            rule.card_head_tpl = row.get("card_head_tpl") or ""
            rule.card_lines = cards.dump_lines(lines)
            rule.button_label = (row.get("button_label") or "자세히 보기")[:20]
            rule.link_tpl = row.get("link_tpl") or ""
            rule.mail_subject_tpl = row.get("mail_subject_tpl") or rule.card_title_tpl
            n += 1
        errs.raise_if_any()
        s.flush()
        return n

    def _save_remind(self, s, rows: list[dict]) -> int:
        errs, n = Errors(), 0
        for i, row in enumerate(rows):
            if row.get("_state") != "U":
                continue
            rule = s.get(NtRule, row.get("rule_seq"))
            if rule is None or not rule.remind_yn:
                errs.add("remind", i, "rule_seq", "리마인더를 쓰는 규칙이 아닙니다.")
                continue
            for f, lo in (("remind_first_days", 0), ("remind_interval_days", 1), ("remind_max", 1)):
                v = row.get(f)
                if v is not None and not (lo <= int(v) <= 30):
                    errs.add("remind", i, f, f"{lo}~30 사이로 넣으십시오.")
            esc = row.get("remind_escalate_role")
            if esc and code_name(esc, session=s) not in ROLES:
                errs.add("remind", i, "remind_escalate_role", "수신 역할(1525)이 아닙니다.")
            rule.remind_first_days = row.get("remind_first_days")
            rule.remind_interval_days = row.get("remind_interval_days")
            rule.remind_max = row.get("remind_max")
            rule.remind_escalate_role = esc or None
            n += 1
        errs.raise_if_any()
        s.flush()
        return n

    # ------------------------------------------------------------ 미리 보기·시험 발송·본문 보기
    def _rule_of(self, ctx: ScreenContext, rows: list[dict]) -> tuple[NtRule, dict]:
        if len(rows) != 1:
            raise Invalid("규칙 한 행을 고르십시오.")
        row = rows[0]
        rule = ctx.session.get(NtRule, row.get("rule_seq")) if row.get("rule_seq") else None
        if rule is None:
            raise NotFound("규칙을 찾을 수 없습니다. 다시 조회하십시오.")
        return rule, row

    def _sample_card(self, ctx: ScreenContext, rule: NtRule, row: dict) -> tuple[dict, str]:
        """고른 행에 편집 중인 틀이 있으면 그것으로, 없으면 저장된 틀로 견본 값을 채운다."""
        names = cards.param_names(rule.param_desc) | cards.placeholders(
            rule.card_title_tpl, rule.card_head_tpl, rule.link_tpl, rule.mail_subject_tpl,
            *[ln["value_tpl"] for ln in cards.lines_of(rule.card_lines)])
        values = {**_sample(names), "company": "(회사)", "base_url": ""}
        lines = cards.lines_of(rule.card_lines)
        if row.get("card_lines_text") is not None:
            lines = []
            for ln in row["card_lines_text"].splitlines():
                label, sep, value = ln.partition("|")
                if sep and label.strip():
                    lines.append({"label": label.strip(), "value_tpl": value.strip()})

        class _Tpl:  # 편집 중인 틀(저장 전)을 규칙처럼 읽게 한다
            rule_cd = rule.rule_cd
            card_title_tpl = row.get("card_title_tpl") or rule.card_title_tpl
            card_head_tpl = row.get("card_head_tpl") if row.get("card_head_tpl") is not None else rule.card_head_tpl
            card_lines = cards.dump_lines(lines)
            button_label = row.get("button_label") or rule.button_label
            mail_subject_tpl = row.get("mail_subject_tpl") or rule.mail_subject_tpl

        try:
            card = cards.build_card(_Tpl, values)
        except ValueError as exc:
            raise Invalid(str(exc)) from None
        return card, card.get("subject") or card["title"]

    def action_preview(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        rule, row = self._rule_of(ctx, rows)
        card, subject = self._sample_card(ctx, rule, row)
        return {"message": "견본 값으로 채운 카드입니다.", "result": {"card": card, "subject": subject}}

    def action_test_send(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        rule, row = self._rule_of(ctx, rows)
        card, subject = self._sample_card(ctx, rule, row)
        try:
            m = mailing.send_test(ctx.session, ctx.user.user_seq, rule, card, subject)
        except ValueError as exc:
            raise Invalid(str(exc)) from None
        return {"message": f"견본 메일을 {mail.mask_email(m.to_addr)}로 보냈습니다({code_name(m.status, session=ctx.session)}).",
                "result": {"mail_seq": m.mail_seq, "status": code_name(m.status, session=ctx.session)}}

    def action_mail_body(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("메일 한 행을 고르십시오.")
        s = ctx.session
        m = s.get(NtMail, rows[0].get("mail_seq")) if rows[0].get("mail_seq") else None
        if m is None:
            raise NotFound("메일을 찾을 수 없습니다. 다시 조회하십시오.")
        top = max([grade_level(i.sec_grade, session=s) for i in s.scalars(select(NtItem).where(NtItem.mail_seq == m.mail_seq))]
                  or [0])
        if top >= 3:
            return {"message": "대외비 이상 알림이 든 메일이라 요약만 보입니다.",
                    "result": {"subject": m.subject, "summary": f"알림 {m.item_count}건, 상태 {code_name(m.status, session=s)}",
                               "body": None}}
        return {"message": "본문", "result": {"subject": m.subject, "body": m.body_html, "summary": None}}
