"""01-25 감사기록조회 (MES 01 5.25절, 7.15절, 8.6절) — 조회 화면, 탭 여섯.

| 탭 | 기록 | 탭 조회조건 |
|---|---|---|
| [로그인] | `sy_login_log` | 사용자, 결과, ☐실패만 |
| [POP 로그인] | `sy_pop_login_log` | 단말, 작업반, 작업자, 결과, ☐실패만 |
| [프로그램 사용] | `sy_prog_use_log` | 사용자·작업자, 화면, 동작 |
| [계정 변경] | `sy_account_change_log` | 처리유형, 대상 |
| [권한 변경] | `sy_auth_change_log` | 그룹, 권한설정유형 |
| [데이터 변경] | `sy_data_change_log` | 테이블, 작업 |

- 기간(★)은 탭마다 따로 두지 않고 한 칸(`log_from`~`log_to`)을 모든 탭이 같이 쓴다. 화면 틀은 조회 요청에 열린 탭을
  싣지 않으므로 한 번 조회에 여섯 시트를 모두 준다(탭마다 최대 2000줄, 01 12절). 한도에서 잘리면 머리의 `limit_notice`가 어느 탭이 잘렸는지 알린다.
- 규칙: 기록은 쓰기만 한다. 고치거나 지우는 버튼·API가 없다(저장·삭제는 공용 화면 틀이 403). 보관 기간이 지난 기록은
  `SY.LOG.PURGE`만 지운다. 읽는 사람은 `AUDIT`(읽기·엑셀)와 `SYSADMIN`(읽기만), 엑셀은 `AUDIT`만(8.1절 화면 예외 seed).
  이 화면을 열고 조회·엑셀한 것도 프로그램 사용 기록에 남는다(공용 라우터 → `MesAuthProvider.on_screen_event`).
- 비밀번호·PIN·단말 키·세션 토큰·연동 키는 기록에 처음부터 없다(7.15절 "담지 않는 것"). 세션 해시 칸은 보이지 않는다.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from sqlalchemy import or_, select

from plant_common.codes import code_name
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Option, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdCrew, MdCust, MdDept, MdWorker
from ..models import (
    SyAccountChangeLog, SyAuthChangeLog, SyDataChangeLog, SyFunc, SyLoginLog, SyPopLoginLog, SyPopTerminal, SyProcMenu,
    SyProgram, SyProgUseLog, SyUser, SyUserGroup,
)

LIMIT = 2000


def _ro(name: str, label: str, type_: str = "text", **kw) -> F:
    return F(name, label, type_, readonly=True, **kw)


LOGIN_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("login_at", "로그인일시", "datetime", width=140),
    _ro("input_user_id", "입력한 사용자ID", width=110),
    _ro("user_nm", "사용자", width=110),
    _ro("dept_nm", "부서", width=110),
    _ro("client_ip", "접속 IP", width=110),
    _ro("result", "결과", "code", major="1502", width=90),
    _ro("logout_at", "로그아웃일시", "datetime", width=140),
    _ro("logout_kind", "로그아웃구분", "code", major="1504", width=90),
]
POP_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("attempt_at", "시도일시", "datetime", width=140),
    _ro("term_nm", "단말", width=110),
    _ro("crew_nm", "작업반", width=110),
    _ro("input_emp_no", "입력한 사번", width=90),
    _ro("worker_nm", "작업자", width=90),
    _ro("ext_nm", "내/외부(소속업체)", width=130),
    _ro("result", "결과", "code", major="1503", width=90),
    _ro("logout_at", "로그아웃일시", "datetime", width=140),
    _ro("logout_kind", "로그아웃구분", "code", major="1504", width=90),
    _ro("client_ip", "접속 IP", width=110),
]
USE_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("used_at", "일시", "datetime", width=140),
    _ro("channel", "경로", "code", major="1514", width=70),
    _ro("actor_nm", "사용자·작업자", width=120),
    _ro("program_id", "화면ID", width=70),
    _ro("program_nm", "화면명", width=150),
    _ro("action", "동작", "code", major="1529", width=60),
    _ro("row_count", "건수", "int", width=60),
    _ro("params_summary", "조회조건 요약", width=220),
    _ro("where_nm", "접속 IP·단말", width=140),
]
ACCT_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("work_at", "작업일시", "datetime", width=140),
    _ro("actor_nm", "작업자", width=110),
    _ro("work_kind", "처리유형", "code", major="1530", width=90),
    _ro("target_nm", "대상", width=180),
    _ro("program_id", "작업 화면", width=70),
    _ro("client_ip", "접속 IP", width=110),
    _ro("detail", "변경 내용", width=320),
]
AUTH_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("work_at", "작업일시", "datetime", width=140),
    _ro("actor_nm", "작업자", width=110),
    _ro("work_kind", "처리유형", width=60),
    _ro("auth_set_kind", "권한설정유형", "code", major="1531", width=90),
    _ro("group_nm", "그룹", width=110),
    _ro("target_worker_nm", "대상 작업자", width=100),
    _ro("target_nm", "프로세스메뉴·화면·기능", width=180),
    _ro("can_rw", "읽고쓰기", "check", width=60),
    _ro("can_read", "읽기", "check", width=50),
    _ro("can_excel", "엑셀", "check", width=50),
    _ro("can_print", "출력", "check", width=50),
    _ro("detail", "변경 내용", width=300),
]
DATA_COLS = [
    F("log_seq", "번호", "int", hidden=True),
    _ro("created_at", "일시", "datetime", width=140),
    _ro("actor_nm", "처리자", width=130),
    _ro("table_name", "테이블", width=130),
    _ro("row_key", "행 키", width=120),
    _ro("work_kind", "작업", width=70),
    _ro("changes", "변경 내용(항목·전·후)", width=360),
]
TARGET_KINDS = ["사용자", "작업자", "단말", "연동계정"]


def _sheet(id_: str, label: str, cols: list) -> Sheet:
    return Sheet(id=id_, label=label, key=["log_seq"], columns=cols, editable=False, row_add=False, row_delete=False)


def _changes_text(raw: str | None) -> str | None:
    """JSON `{항목: [전, 후]}` → `항목: 전 → 후; …`."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(data, dict):
        return raw
    parts = []
    for k, v in data.items():
        if isinstance(v, list) and len(v) == 2:
            parts.append(f"{k}: {v[0]} → {v[1]}")
        else:
            parts.append(f"{k}: {v}")
    return "; ".join(parts)


class _Names:
    """기록의 키 → 보이는 이름(한 조회 안에서 모아 찾는다)."""

    def __init__(self, s):
        self.s = s
        self._users: dict[int, tuple[str, int | None]] = {}
        self._workers: dict[int, MdWorker] = {}
        self.cut_tabs: list[str] = []  # 한도(LIMIT)에서 잘린 탭

    def cut(self, logs: list, label: str) -> list:
        """한도보다 한 줄 더 읽었으면 앞의 LIMIT줄만 남기고 그 탭을 기억한다(조회 머리의 안내 문구용)."""
        if len(logs) > LIMIT:
            self.cut_tabs.append(label)
            return logs[:LIMIT]
        return logs

    def users(self, seqs) -> None:
        seqs = {x for x in seqs if x} - set(self._users)
        if seqs:
            for u in self.s.scalars(select(SyUser).where(SyUser.user_seq.in_(seqs))):
                self._users[u.user_seq] = (u.user_id, u.worker_seq)
            self.workers(w for _, w in self._users.values())

    def workers(self, seqs) -> None:
        seqs = {x for x in seqs if x} - set(self._workers)
        if seqs:
            for w in self.s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(seqs))):
                self._workers[w.worker_seq] = w

    def worker(self, seq: int | None) -> MdWorker | None:
        return self._workers.get(seq) if seq else None

    def worker_nm(self, seq: int | None) -> str | None:
        w = self.worker(seq)
        return f"{w.worker_name}({w.emp_no})" if w else None

    def user_nm(self, seq: int | None) -> str | None:
        if not seq:
            return None
        uid, wseq = self._users.get(seq, (None, None))
        if uid is None:
            return f"#{seq}"
        w = self.worker(wseq)
        return f"{w.worker_name}({uid})" if w else uid

    def user_worker(self, seq: int | None) -> MdWorker | None:
        return self.worker(self._users.get(seq, (None, None))[1]) if seq else None


def _depts(s, codes) -> dict[str, str]:
    codes = {c for c in codes if c}
    if not codes:
        return {}
    return {d.dept_cd: d.dept_name for d in s.scalars(select(MdDept).where(MdDept.dept_cd.in_(codes)))}


def _programs(s, seqs) -> dict[int, SyProgram]:
    seqs = {x for x in seqs if x}
    if not seqs:
        return {}
    return {p.program_seq: p for p in s.scalars(select(SyProgram).where(SyProgram.program_seq.in_(seqs)))}


@screen("01-25")
class AuditLogScreen(Screen):
    module = "sy"
    name = "감사기록조회"
    kind = "조회"
    cond = [
        F("log_from", "일자(부터)", "date", required=True, default="this_month"),
        F("log_to", "일자(까지)", "date", required=True, default="this_month"),
        # [로그인]
        F("login_user", "사용자", tab="login"),
        F("login_result", "결과", "code", major="1502", tab="login"),
        F("login_fail_only", "실패만", "check", tab="login"),
        # [POP 로그인]
        F("pop_term", "단말", tab="pop"),
        F("pop_crew", "작업반", tab="pop"),
        F("pop_worker", "작업자", tab="pop"),
        F("pop_result", "결과", "code", major="1503", tab="pop"),
        F("pop_fail_only", "실패만", "check", tab="pop"),
        # [프로그램 사용]
        F("use_actor", "사용자·작업자", tab="use"),
        F("use_program", "화면", tab="use"),
        F("use_action", "동작", "code", major="1529", tab="use"),
        # [계정 변경]
        F("acct_kind", "처리유형", "code", major="1530", tab="acct"),
        F("acct_target", "대상", "select", options=[Option(value=k, label=k) for k in TARGET_KINDS], tab="acct"),
        # [권한 변경]
        F("auth_group", "그룹", tab="auth"),
        F("auth_kind", "권한설정유형", "code", major="1531", tab="auth"),
        # [데이터 변경]
        F("data_table", "테이블", tab="data"),
        F("data_kind", "작업", tab="data"),
    ]
    tabs = [
        Tab(id="login", label="로그인", blocks=["login"]),
        Tab(id="pop", label="POP 로그인", blocks=["pop"]),
        Tab(id="use", label="프로그램 사용", blocks=["use"]),
        Tab(id="acct", label="계정 변경", blocks=["acct"]),
        Tab(id="auth", label="권한 변경", blocks=["auth"]),
        Tab(id="data", label="데이터 변경", blocks=["data"]),
    ]
    head = Head(key=["limit_notice"], fields=[F("limit_notice", "조회 안내", readonly=True)])
    sheets = [
        _sheet("login", "로그인", LOGIN_COLS), _sheet("pop", "POP 로그인", POP_COLS),
        _sheet("use", "프로그램 사용", USE_COLS), _sheet("acct", "계정 변경", ACCT_COLS),
        _sheet("auth", "권한 변경", AUTH_COLS), _sheet("data", "데이터 변경", DATA_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        lo = datetime.combine(cond["log_from"], time(0))
        hi = datetime.combine(cond["log_to"], time(0)) + timedelta(days=1)
        if hi <= lo:
            raise Invalid("일자의 끝이 시작보다 빠릅니다.")
        s = ctx.session
        nm = _Names(s)
        sheets = {
            "login": {"rows": self._login(s, nm, cond, lo, hi)},
            "pop": {"rows": self._pop(s, nm, cond, lo, hi)},
            "use": {"rows": self._use(s, nm, cond, lo, hi)},
            "acct": {"rows": self._acct(s, nm, cond, lo, hi)},
            "auth": {"rows": self._auth(s, nm, cond, lo, hi)},
            "data": {"rows": self._data(s, nm, cond, lo, hi)},
        }
        notice = (f"[{']·['.join(nm.cut_tabs)}] 탭의 조회 결과가 {LIMIT}건을 넘어 앞의 {LIMIT}건만 보입니다. 기간을 좁히십시오."
                  if nm.cut_tabs else "")
        return {"head": {"limit_notice": notice}, "sheets": sheets}

    # ------------------------------------------------------------ [로그인]
    def _login(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyLoginLog).where(SyLoginLog.login_at >= lo, SyLoginLog.login_at < hi)
        if c.get("login_user"):
            q = q.where(SyLoginLog.input_user_id.contains(c["login_user"].strip()))
        if c.get("login_result"):
            q = q.where(SyLoginLog.result == c["login_result"])
        if c.get("login_fail_only"):
            q = q.where(SyLoginLog.result != _cd(s, "1502", "성공"))
        logs = list(s.scalars(q.order_by(SyLoginLog.login_at.desc(), SyLoginLog.log_seq.desc()).limit(LIMIT + 1)))
        logs = nm.cut(logs, "로그인")
        nm.users(lg.user_seq for lg in logs)
        depts = _depts(s, [(nm.user_worker(lg.user_seq) or _NoW).dept_cd for lg in logs])
        return [{"log_seq": lg.log_seq, "login_at": lg.login_at, "input_user_id": lg.input_user_id,
                 "user_nm": nm.user_nm(lg.user_seq),
                 "dept_nm": depts.get((nm.user_worker(lg.user_seq) or _NoW).dept_cd),
                 "client_ip": lg.client_ip, "result": lg.result, "logout_at": lg.logout_at,
                 "logout_kind": lg.logout_kind} for lg in logs]

    # ------------------------------------------------------------ [POP 로그인]
    def _pop(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyPopLoginLog).where(SyPopLoginLog.attempt_at >= lo, SyPopLoginLog.attempt_at < hi)
        if c.get("pop_term"):
            tseqs = list(s.scalars(select(SyPopTerminal.term_seq).where(or_(
                SyPopTerminal.term_no.contains(c["pop_term"].strip()),
                SyPopTerminal.term_name.contains(c["pop_term"].strip())))))
            q = q.where(SyPopLoginLog.term_seq.in_(tseqs or [-1]))
        if c.get("pop_crew"):
            cseqs = list(s.scalars(select(MdCrew.crew_seq).where(or_(
                MdCrew.crew_cd.contains(c["pop_crew"].strip()), MdCrew.crew_name.contains(c["pop_crew"].strip())))))
            q = q.where(SyPopLoginLog.crew_seq.in_(cseqs or [-1]))
        if c.get("pop_worker"):
            t = c["pop_worker"].strip()
            wseqs = list(s.scalars(select(MdWorker.worker_seq).where(or_(MdWorker.emp_no.contains(t),
                                                                         MdWorker.worker_name.contains(t)))))
            q = q.where(or_(SyPopLoginLog.input_emp_no.contains(t), SyPopLoginLog.worker_seq.in_(wseqs or [-1])))
        if c.get("pop_result"):
            q = q.where(SyPopLoginLog.result == c["pop_result"])
        if c.get("pop_fail_only"):
            q = q.where(SyPopLoginLog.result != _cd(s, "1503", "성공"))
        logs = list(s.scalars(q.order_by(SyPopLoginLog.attempt_at.desc(), SyPopLoginLog.log_seq.desc()).limit(LIMIT + 1)))
        logs = nm.cut(logs, "POP 로그인")
        nm.workers(lg.worker_seq for lg in logs)
        terms = {t.term_seq: t for t in s.scalars(select(SyPopTerminal).where(
            SyPopTerminal.term_seq.in_({lg.term_seq for lg in logs if lg.term_seq} or [-1])))}
        crews = {x.crew_seq: x for x in s.scalars(select(MdCrew).where(
            MdCrew.crew_seq.in_({lg.crew_seq for lg in logs if lg.crew_seq} or [-1])))}
        custs = {x.cust_seq: x.cust_name for x in s.scalars(select(MdCust).where(MdCust.cust_seq.in_(
            {w.cust_seq for w in (nm.worker(lg.worker_seq) for lg in logs) if w and w.cust_seq} or [-1])))}
        out = []
        for lg in logs:
            w = nm.worker(lg.worker_seq)
            ext = None
            if w is not None:
                kind = code_name(w.emp_kind) or ""
                ext = f"{kind}({custs[w.cust_seq]})" if w.cust_seq in custs else kind
            t = terms.get(lg.term_seq)
            cr = crews.get(lg.crew_seq)
            out.append({"log_seq": lg.log_seq, "attempt_at": lg.attempt_at,
                        "term_nm": f"{t.term_no} {t.term_name}" if t else "(등록되지 않은 기기)",
                        "crew_nm": f"{cr.crew_cd} {cr.crew_name}" if cr else None, "input_emp_no": lg.input_emp_no,
                        "worker_nm": w.worker_name if w else None, "ext_nm": ext, "result": lg.result,
                        "logout_at": lg.logout_at, "logout_kind": lg.logout_kind, "client_ip": lg.client_ip})
        return out

    # ------------------------------------------------------------ [프로그램 사용]
    def _use(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyProgUseLog).where(SyProgUseLog.used_at >= lo, SyProgUseLog.used_at < hi)
        if c.get("use_program"):
            t = c["use_program"].strip()
            pseqs = list(s.scalars(select(SyProgram.program_seq).where(or_(SyProgram.program_id.contains(t),
                                                                           SyProgram.program_name.contains(t)))))
            q = q.where(SyProgUseLog.program_seq.in_(pseqs or [-1]))
        if c.get("use_actor"):
            t = c["use_actor"].strip()
            useqs = list(s.scalars(select(SyUser.user_seq).where(SyUser.user_id.contains(t))))
            wseqs = list(s.scalars(select(MdWorker.worker_seq).where(or_(MdWorker.emp_no.contains(t),
                                                                         MdWorker.worker_name.contains(t)))))
            q = q.where(or_(SyProgUseLog.user_seq.in_(useqs or [-1]), SyProgUseLog.worker_seq.in_(wseqs or [-1])))
        if c.get("use_action"):
            q = q.where(SyProgUseLog.action == c["use_action"])
        logs = list(s.scalars(q.order_by(SyProgUseLog.used_at.desc(), SyProgUseLog.log_seq.desc()).limit(LIMIT + 1)))
        logs = nm.cut(logs, "프로그램 사용")
        nm.users(lg.user_seq for lg in logs)
        nm.workers(lg.worker_seq for lg in logs)
        progs = _programs(s, [lg.program_seq for lg in logs])
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(
            SyPopTerminal.term_seq.in_({lg.term_seq for lg in logs if lg.term_seq} or [-1])))}
        out = []
        for lg in logs:
            p = progs.get(lg.program_seq)
            where = lg.client_ip or ""
            if lg.term_seq:
                where = f"{where} / {terms.get(lg.term_seq, lg.term_seq)}".strip(" /")
            out.append({"log_seq": lg.log_seq, "used_at": lg.used_at, "channel": lg.channel,
                        "actor_nm": nm.user_nm(lg.user_seq) or nm.worker_nm(lg.worker_seq),
                        "program_id": p.program_id if p else None, "program_nm": p.program_name if p else None,
                        "action": lg.action, "row_count": lg.row_count, "params_summary": lg.params_summary,
                        "where_nm": where or None})
        return out

    # ------------------------------------------------------------ [계정 변경]
    def _acct(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyAccountChangeLog).where(SyAccountChangeLog.work_at >= lo, SyAccountChangeLog.work_at < hi)
        if c.get("acct_kind"):
            q = q.where(SyAccountChangeLog.work_kind == c["acct_kind"])
        if c.get("acct_target"):
            q = q.where(SyAccountChangeLog.target_kind == c["acct_target"])
        logs = list(s.scalars(q.order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc())
                              .limit(LIMIT + 1)))
        logs = nm.cut(logs, "계정 변경")
        nm.users([lg.actor_user_seq for lg in logs] + [lg.target_seq for lg in logs if lg.target_kind == "사용자"])
        nm.workers([lg.actor_worker_seq for lg in logs] + [lg.target_seq for lg in logs if lg.target_kind == "작업자"])
        progs = _programs(s, [lg.program_seq for lg in logs])
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_seq.in_(
            {lg.target_seq for lg in logs if lg.target_kind == "단말"} or [-1])))}
        from ...ifm.models import IfAccount

        accts = {a.acct_seq: a.account_id for a in s.scalars(select(IfAccount).where(IfAccount.acct_seq.in_(
            {lg.target_seq for lg in logs if lg.target_kind == "연동계정"} or [-1])))}
        out = []
        for lg in logs:
            tk = lg.target_kind
            if tk == "사용자":
                t = nm.user_nm(lg.target_seq)
            elif tk == "작업자":
                t = nm.worker_nm(lg.target_seq)
            elif tk == "단말":
                t = terms.get(lg.target_seq)
            elif tk == "연동계정":
                t = accts.get(lg.target_seq)
            else:
                t = None
            p = progs.get(lg.program_seq)
            actor = nm.user_nm(lg.actor_user_seq) or nm.worker_nm(lg.actor_worker_seq) or "시스템"
            out.append({"log_seq": lg.log_seq, "work_at": lg.work_at, "actor_nm": actor, "work_kind": lg.work_kind,
                        "target_nm": f"{tk} {t or lg.target_seq}", "program_id": p.program_id if p else None,
                        "client_ip": lg.client_ip or None, "detail": _changes_text(lg.detail)})
        return out

    # ------------------------------------------------------------ [권한 변경]
    def _auth(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyAuthChangeLog).where(SyAuthChangeLog.work_at >= lo, SyAuthChangeLog.work_at < hi)
        if c.get("auth_group"):
            t = c["auth_group"].strip()
            gseqs = list(s.scalars(select(SyUserGroup.group_seq).where(or_(SyUserGroup.group_cd.contains(t),
                                                                           SyUserGroup.group_name.contains(t)))))
            q = q.where(SyAuthChangeLog.group_seq.in_(gseqs or [-1]))
        if c.get("auth_kind"):
            q = q.where(SyAuthChangeLog.auth_set_kind == c["auth_kind"])
        logs = list(s.scalars(q.order_by(SyAuthChangeLog.work_at.desc(), SyAuthChangeLog.log_seq.desc()).limit(LIMIT + 1)))
        logs = nm.cut(logs, "권한 변경")
        nm.users(lg.actor_user_seq for lg in logs)
        nm.workers(lg.target_worker_seq for lg in logs)
        groups = {g.group_seq: f"{g.group_cd} {g.group_name}" for g in s.scalars(select(SyUserGroup))}
        progs = _programs(s, [lg.program_seq for lg in logs])
        menus = {m.proc_menu_seq: m.proc_menu_name for m in s.scalars(select(SyProcMenu).where(
            SyProcMenu.proc_menu_seq.in_({lg.proc_menu_seq for lg in logs if lg.proc_menu_seq} or [-1])))}
        funcs = {f.func_seq: f.func_cd for f in s.scalars(select(SyFunc).where(
            SyFunc.func_seq.in_({lg.func_seq for lg in logs if lg.func_seq} or [-1])))}
        out = []
        for lg in logs:
            p = progs.get(lg.program_seq)
            target = menus.get(lg.proc_menu_seq) or (f"{p.program_id} {p.program_name}" if p else None) \
                or funcs.get(lg.func_seq)
            out.append({"log_seq": lg.log_seq, "work_at": lg.work_at,
                        "actor_nm": nm.user_nm(lg.actor_user_seq) or "시스템", "work_kind": lg.work_kind,
                        "auth_set_kind": lg.auth_set_kind, "group_nm": groups.get(lg.group_seq),
                        "target_worker_nm": nm.worker_nm(lg.target_worker_seq), "target_nm": target,
                        "can_rw": lg.can_rw, "can_read": lg.can_read, "can_excel": lg.can_excel,
                        "can_print": lg.can_print, "detail": _changes_text(lg.detail)})
        return out

    # ------------------------------------------------------------ [데이터 변경]
    def _data(self, s, nm: _Names, c: dict, lo, hi) -> list[dict]:
        q = select(SyDataChangeLog).where(SyDataChangeLog.created_at >= lo, SyDataChangeLog.created_at < hi)
        if c.get("data_table"):
            q = q.where(SyDataChangeLog.table_name.contains(c["data_table"].strip()))
        if c.get("data_kind"):
            q = q.where(SyDataChangeLog.work_kind.contains(c["data_kind"].strip()))
        logs = list(s.scalars(q.order_by(SyDataChangeLog.created_at.desc(), SyDataChangeLog.log_seq.desc())
                              .limit(LIMIT + 1)))
        logs = nm.cut(logs, "데이터 변경")
        nm.users(lg.actor_user_seq for lg in logs)
        out = []
        for lg in logs:
            if lg.actor_kind == "사용자":
                actor = lg.actor_label or nm.user_nm(lg.actor_user_seq)
            else:  # 연동:계정ID · 시스템(예약:작업명)
                actor = lg.actor_label or lg.actor_kind
            out.append({"log_seq": lg.log_seq, "created_at": lg.created_at, "actor_nm": actor,
                        "table_name": lg.table_name, "row_key": lg.row_key, "work_kind": lg.work_kind,
                        "changes": _changes_text(lg.changes)})
        return out


class _NoW:
    dept_cd = None


def _cd(s, major: str, name: str) -> str:
    from plant_common.codes import code

    return code(major, name, session=s)
