"""01-10 알림 발송 기록 (설계서 01 5.10절). 설정 > 알림 설정의 두 번째 화면(메뉴 `SET10`). 하위 탭 셋: 배치 실행 / 메일 / 알림.

화면 틀이 탭과 상관없이 조회조건을 모두 실어 `query`를 부르므로 셋을 한 번에 조회해 시트 셋을 돌려준다(01-17과 같다). 시트마다 1000건, 최근 순.

- 배치 실행: `NT.DAILY`·`NT.MAIL.SEND`의 실행 기록(`sy_job_run`). 넣은 알림 수·건너뜀은 실행 상세에 적은 건수(`nt_mail.parse_detail`),
  만든 메일·발송·실패는 그 실행이 만든 `nt_mail`(`job_run_seq`)에서 센다. `다시 실행`은 고른 줄의 기준일로 `NT.DAILY`를 다시 돈다
  (대상 추출은 다시 하되 같은 알림은 중복 키로 걸러지고 아직 `대기`인 알림만 묶는다).
- 메일: `재발송`(실패 → 대기, 다음 `NT.MAIL.SEND`가 보낸다)과 `본문 보기`. 본문은 보낸 그대로(통제기술·협력업체 가림은 이미 끝난 본문)다.
- 알림: 읽기 전용. 시험 발송은 `시험` 칸으로 보인다.
- 조회자가 볼 수 없는 프로젝트(통제기술 등, 8.6절 "관리자도 업무 데이터는 범위대로")의 알림은 행을 남기되 문구·프로젝트 번호를 가린다.
  메일은 담은 알림 중 하나라도 그런 것이 있으면 제목을 가리고 `본문 보기`를 막는다. 프로젝트 조건도 볼 수 있는 프로젝트만 찾는다.
- 엑셀 다운로드는 7.4절 검사를 거친다: 알림·메일 행의 `pjt_seq`(메일은 알림들 중 등급이 가장 높은 프로젝트)로 걸러진다.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from ..access import visible_projects
from ..models import NtItem, NtMail, NtRule, SyJob, SyJobRun, SyUser
from ..nt_mail import mail_text, parse_detail, resend
from ..runner import rerun_nt_daily
from ..services import grade_level
from .s0113 import day_range

LIMIT = 1000
HIDDEN_TEXT = "볼 수 없는 프로젝트의 알림"
TASKS = ("NT.DAILY", "NT.MAIL.SEND")


def _sheet(sid: str, label: str, key: str, cols) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False)


BATCH_COLS = [
    F("run_seq", "실행", "int", hidden=True),
    F("base_date", "기준일", "date", readonly=True, width=100),
    F("task_name", "예약명", readonly=True, width=130),
    F("started_at", "시작", "datetime", readonly=True, width=150),
    F("ended_at", "종료", "datetime", readonly=True, width=150),
    F("wait_min", "선행 대기(분)", "int", readonly=True, width=90),
    F("put_cnt", "넣은 알림 수", "int", readonly=True, width=90),
    F("mail_cnt", "만든 메일 수", "int", readonly=True, width=90),
    F("sent_cnt", "발송", "int", readonly=True, width=60),
    F("failed_cnt", "실패", "int", readonly=True, width=60),
    F("skip_cnt", "건너뜀", "int", readonly=True, width=60),
    F("result_cd", "결과", "code", major="1205", readonly=True, width=60),
]
MAIL_COLS = [
    F("mail_seq", "메일", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("queued_at", "대기일시", "datetime", readonly=True, width=150),
    F("sent_at", "발송일시", "datetime", readonly=True, width=150),
    F("recipient_nm", "수신자", readonly=True, width=100),
    F("to_addr", "받는 주소", readonly=True, width=200),
    F("mail_group_cd", "메일 묶음", "code", major="1103", readonly=True, width=120),
    F("subject", "제목", readonly=True, width=300),
    F("item_count", "알림 수", "int", readonly=True, width=70),
    F("status_cd", "상태", "code", major="1104", readonly=True, width=70),
    F("try_count", "시도횟수", "int", readonly=True, width=70),
    F("last_error", "마지막 오류", readonly=True, width=240),
]
ITEM_COLS = [
    F("item_seq", "알림", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("created_at", "생성일시", "datetime", readonly=True, width=150),
    F("rule_name", "규칙", readonly=True, width=170),
    F("recipient_nm", "수신자", readonly=True, width=100),
    F("pjt_no", "프로젝트", readonly=True, width=140),
    F("message", "문구", readonly=True, width=380),
    F("importance_cd", "중요도", "code", major="1102", readonly=True, width=70),
    F("read_at", "화면 읽음일시", "datetime", readonly=True, width=150),
    F("mail_status_cd", "메일 상태", "code", major="1104", readonly=True, width=80),
    F("mail_seq", "메일 번호", "int", readonly=True, width=80),
    F("created_src", "넣은 곳", readonly=True, width=150),
    F("is_test", "시험", "check", readonly=True, width=50),
]


@screen("01-10")
class SendLogScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET10"
    in_menu = True
    name = "알림 발송 기록"
    kind = "처리"
    cond = [
        F("run_from", "실행일자(부터)", "date", tab="batch"),
        F("run_to", "실행일자(까지)", "date", tab="batch"),
        F("mail_from", "발송일자(부터)", "date", tab="mail"),
        F("mail_to", "발송일자(까지)", "date", tab="mail"),
        F("mail_user", "수신자", tab="mail"),
        F("mail_group_cd", "메일 묶음", "code", major="1103", tab="mail"),
        F("mail_status_cd", "상태", "code", major="1104", tab="mail"),
        F("item_from", "생성일자(부터)", "date", tab="item"),
        F("item_to", "생성일자(까지)", "date", tab="item"),
        F("item_rule", "규칙", tab="item"),
        F("item_user", "수신자", tab="item"),
        F("item_pjt", "프로젝트", tab="item"),
        F("item_mail_status_cd", "메일 상태", "code", major="1104", tab="item"),
    ]
    tabs = [Tab(id="batch", label="배치 실행", blocks=["batch"]), Tab(id="mail", label="메일", blocks=["mail"]),
            Tab(id="item", label="알림", blocks=["item"])]
    sheets = [_sheet("batch", "배치 실행", "run_seq", BATCH_COLS), _sheet("mail", "메일", "mail_seq", MAIL_COLS),
              _sheet("item", "알림", "item_seq", ITEM_COLS)]
    actions = [Action(id="rerun", label="다시 실행", need="rw", scope="rows",
                      ask="고른 줄의 기준일로 일일 알림 배치를 다시 실행합니다(같은 알림은 중복으로 만들지 않습니다). 계속하시겠습니까?"),
               Action(id="resend", label="재발송", need="rw", scope="rows"),
               Action(id="body", label="본문 보기", need="read", scope="rows")]

    # ---------- 조회 ----------
    def _batch(self, s, c: dict) -> list[dict]:
        q = (select(SyJobRun, SyJob.task_name).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name.in_(TASKS))
             .order_by(SyJobRun.started_at.desc(), SyJobRun.run_seq.desc()).limit(LIMIT))
        lo, hi = day_range(c.get("run_from"), c.get("run_to"))
        if lo:
            q = q.where(SyJobRun.started_at >= lo)
        if hi:
            q = q.where(SyJobRun.started_at < hi)
        found = list(s.execute(q).all())
        ids = [r.run_seq for r, _ in found] or [-1]
        sent, failed = code("1104", "발송"), code("1104", "실패")
        counts: dict[int, dict[str, int]] = {}
        for run_seq, st, n in s.execute(select(NtMail.job_run_seq, NtMail.status_cd, func.count()).where(NtMail.job_run_seq.in_(ids))
                                        .group_by(NtMail.job_run_seq, NtMail.status_cd)).all():
            d = counts.setdefault(run_seq, {"all": 0, "sent": 0, "failed": 0})
            d["all"] += n
            d["sent"] += n if st == sent else 0
            d["failed"] += n if st == failed else 0
        rows = []
        for r, task in found:
            d = counts.get(r.run_seq, {"all": 0, "sent": 0, "failed": 0})
            det = parse_detail(r.pms_detail)
            rows.append({"run_seq": r.run_seq, "base_date": r.base_date, "task_name": task, "started_at": r.started_at,
                         "ended_at": r.ended_at, "wait_min": r.wait_min, "put_cnt": det["put"], "mail_cnt": d["all"],
                         "sent_cnt": d["sent"], "failed_cnt": d["failed"], "skip_cnt": det["skipped"], "result_cd": r.pms_result_cd})
        return rows

    def _mail(self, s, c: dict, user_seq: int) -> list[dict]:
        q = select(NtMail, SyUser.user_name).join(SyUser, SyUser.user_seq == NtMail.recipient_seq)
        q = q.order_by(NtMail.queued_at.desc(), NtMail.mail_seq.desc()).limit(LIMIT)
        lo, hi = day_range(c.get("mail_from"), c.get("mail_to"))
        when = func.coalesce(NtMail.sent_at, NtMail.queued_at)  # 아직 안 나간 메일은 대기일시로 본다
        if lo:
            q = q.where(when >= lo)
        if hi:
            q = q.where(when < hi)
        if c.get("mail_user"):
            t = c["mail_user"].strip()
            q = q.where(or_(SyUser.user_name.contains(t), SyUser.login_id.contains(t)))
        if c.get("mail_group_cd"):
            q = q.where(NtMail.mail_group_cd == c["mail_group_cd"])
        if c.get("mail_status_cd"):
            q = q.where(NtMail.status_cd == c["mail_status_cd"])
        found = list(s.execute(q).all())
        grade_of = self._mail_projects(s, [m.mail_seq for m, _ in found])
        hidden = self._hidden_mails(s, user_seq, [m.mail_seq for m, _ in found])
        return [{"mail_seq": m.mail_seq, "pjt_seq": grade_of.get(m.mail_seq), "queued_at": m.queued_at, "sent_at": m.sent_at,
                 "recipient_nm": name, "to_addr": m.to_addr, "mail_group_cd": m.mail_group_cd,
                 "subject": HIDDEN_TEXT if m.mail_seq in hidden else m.subject,
                 "item_count": m.item_count, "status_cd": m.status_cd, "try_count": m.try_count, "last_error": m.last_error}
                for m, name in found]

    @staticmethod
    def _hidden_mails(s, user_seq: int, mail_seqs: list[int]) -> set[int]:
        """담은 알림 중 하나라도 조회자가 볼 수 없는 프로젝트의 것인 메일."""
        from ...pj.models import PjProject

        pairs = s.execute(select(NtItem.mail_seq, NtItem.pjt_seq).where(NtItem.mail_seq.in_(mail_seqs or [-1]),
                                                                         NtItem.pjt_seq.is_not(None)).distinct()).all()
        seen = {p for _, p in pairs}
        ok = set(s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_seq.in_(seen or [-1]),
                                                           PjProject.pjt_seq.in_(visible_projects(s, user_seq)))))
        return {m for m, p in pairs if p not in ok}

    @staticmethod
    def _mail_projects(s, mail_seqs: list[int]) -> dict[int, int]:
        """메일 하나가 담은 알림들의 프로젝트 중 등급이 가장 높은 것(엑셀 검사가 보수적으로 보게)."""
        out: dict[int, tuple[int, int]] = {}
        for seq, pjt, grade in s.execute(select(NtItem.mail_seq, NtItem.pjt_seq, NtItem.sec_grade_cd).where(
                NtItem.mail_seq.in_(mail_seqs or [-1]), NtItem.pjt_seq.is_not(None))).all():
            lvl = grade_level(grade, session=s)
            if seq not in out or lvl > out[seq][0]:
                out[seq] = (lvl, pjt)
        return {k: v[1] for k, v in out.items()}

    def _item(self, s, c: dict, user_seq: int) -> list[dict]:
        from ...pj.models import PjProject

        q = (select(NtItem, NtRule.rule_name, SyUser.user_name).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
             .join(SyUser, SyUser.user_seq == NtItem.recipient_seq).order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(LIMIT))
        lo, hi = day_range(c.get("item_from"), c.get("item_to"))
        if lo:
            q = q.where(NtItem.created_at >= lo)
        if hi:
            q = q.where(NtItem.created_at < hi)
        if c.get("item_rule"):
            t = c["item_rule"].strip()
            q = q.where(or_(NtRule.rule_cd == t, NtRule.rule_name.contains(t)))
        if c.get("item_user"):
            t = c["item_user"].strip()
            q = q.where(or_(SyUser.user_name.contains(t), SyUser.login_id.contains(t)))
        if c.get("item_pjt"):
            t = c["item_pjt"].strip()
            q = q.where(NtItem.pjt_seq.in_(select(PjProject.pjt_seq).where(
                PjProject.pjt_seq.in_(visible_projects(s, user_seq)), or_(PjProject.erp_pjt_no.contains(t), PjProject.pjt_name.contains(t)))))
        if c.get("item_mail_status_cd"):
            q = q.where(NtItem.mail_status_cd == c["item_mail_status_cd"])
        found = list(s.execute(q).all())
        nos = {p.pjt_seq: p.erp_pjt_no for p in s.scalars(select(PjProject).where(
            PjProject.pjt_seq.in_({i.pjt_seq for i, _, _ in found if i.pjt_seq} or [-1]), PjProject.pjt_seq.in_(visible_projects(s, user_seq))))}
        users = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(
            {int(i.created_src[5:]) for i, _, _ in found if i.created_src.startswith("user:") and i.created_src[5:].isdigit()} or [-1])))}
        rows = []
        for i, rule_name, user_name in found:
            src = i.created_src
            if src.startswith("user:") and src[5:].isdigit():
                src = users.get(int(src[5:])) or src
            hide = i.pjt_seq is not None and i.pjt_seq not in nos  # 볼 수 없는 프로젝트: 문구·번호를 가린다(행은 남긴다)
            rows.append({"item_seq": i.item_seq, "pjt_seq": i.pjt_seq, "created_at": i.created_at, "rule_name": rule_name,
                         "recipient_nm": user_name, "pjt_no": nos.get(i.pjt_seq), "message": HIDDEN_TEXT if hide else i.message,
                         "importance_cd": i.importance_cd, "read_at": i.read_at, "mail_status_cd": i.mail_status_cd,
                         "mail_seq": i.mail_seq, "created_src": src, "is_test": bool(i.is_test)})
        return rows

    def _all(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        return {"head": None, "sheets": {"batch": {"rows": self._batch(s, cond)}, "mail": {"rows": self._mail(s, cond, ctx.user.user_seq)},
                                         "item": {"rows": self._item(s, cond, ctx.user.user_seq)}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._all(ctx, cond)

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        return self._all(ctx, cond)

    # ---------- 버튼 ----------
    def action_rerun(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1 or rows[0].get("run_seq") is None:
            raise Invalid("배치 실행 탭에서 일일 알림(NT.DAILY) 한 줄을 고르십시오.")
        run = ctx.session.get(SyJobRun, int(rows[0]["run_seq"]))
        job = ctx.session.get(SyJob, run.job_seq) if run is not None else None
        if run is None or job is None:
            raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
        if job.task_name != "NT.DAILY":
            raise Invalid("다시 실행은 일일 알림(NT.DAILY)만 할 수 있습니다.")
        out = rerun_nt_daily(ctx.session, ctx.user.user_seq, run.base_date)
        return {"message": f"{run.base_date} 기준으로 다시 실행했습니다(결과: {out['result']}). {out['detail'] or ''}".strip(), "result": out}

    def action_resend(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        seqs = [int(r["mail_seq"]) for r in rows if r.get("mail_seq") is not None]
        if not seqs:
            raise Invalid("메일 탭에서 실패한 메일을 고르십시오.")
        failed = code("1104", "실패")
        mails = [ctx.session.get(NtMail, q) for q in seqs]
        if any(m is None for m in mails):
            raise NotFound("이미 없는 메일이 있습니다. 다시 조회하십시오.")
        if any(m.status_cd != failed for m in mails):
            raise Conflict("실패한 메일만 다시 보낼 수 있습니다. 아무것도 바꾸지 않았습니다.")
        for q in seqs:
            resend(ctx.session, q)
        return {"message": f"{len(seqs)}통을 대기로 되돌렸습니다. 1분 안에 다시 보냅니다."}

    def action_body(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1 or rows[0].get("mail_seq") is None:
            raise Invalid("메일 탭에서 메일 한 통을 고르십시오.")
        m = ctx.session.get(NtMail, int(rows[0]["mail_seq"]))
        if m is None:
            raise NotFound("이미 없는 메일입니다. 다시 조회하십시오.")
        if m.mail_seq in self._hidden_mails(ctx.session, ctx.user.user_seq, [m.mail_seq]):
            raise Forbidden("볼 수 없는 프로젝트의 알림이 담긴 메일입니다.")
        return {"message": m.subject, "result": {"subject": m.subject, "status": code_name(m.status_cd), "html": m.body_html,
                                                 "text": mail_text(m.body_html)}}
