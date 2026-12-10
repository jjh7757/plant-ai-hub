"""01-06 POP단말등록 (MES 01 5.6절, 4.4·4.5·7.4절, 6.3절 `sy_pop_terminal`, 8.2절 `SY.TERM.ENROLL`).

- 시트 하나(`term`). 단말번호는 저장 때 `SY_TERM`(`POP-(C)-(B)`, (C) = 공장 약호)으로 채번한다. 새 단말은 `등록대기`다.
- [등록 코드 발급]은 기능권한 `SY.TERM.ENROLL`이 필요하고, 8자 코드(영문 대문자·숫자, 0·O·1·I 제외)를 30분(`pop.enroll_code_valid_min`) 유효로
  만들어 액션 응답의 `show`로 **한 번만** 보인다(서버는 해시만 둔다). 사용 중인 단말에 다시 발급하면 그 코드로 활성화할 때 앞 단말 키가 무효가 된다.
- [정지](세션을 끝내고 로그인을 막는다), [정지 해제](키가 살아 있으면 `사용`, 아니면 `등록대기`), [폐기](되돌릴 수 없음, 단말 키 무효)도
  `SY.TERM.ENROLL`이다(8.2절 기능명 "단말 등록 코드 발급·정지·폐기").
- 작업반을 바꾸면 그 단말의 POP 세션이 끝난다(`단말정지`). 작업반은 그 단말의 공장 것만이다.
- 행삭제는 `등록대기`이고 접속 기록(마지막 접속, POP 로그인 기록)이 없을 때만 된다. 폐기된 단말은 고칠 수 없다.
- 단말 키 만료 30일 전부터 숨은 칸 `expire_warn`·`key_expire_days`를 싣는다(화면 틀의 행 강조 자리, 단말 머리 띠는 `GET /api/v1/pop/terminal`의 `key_expire_days`).
- 모든 조작은 계정 변경 기록 `단말등록`(신규·수정·삭제·등록 코드 발급·활성화) / `단말정지`(정지·정지 해제·폐기·작업반 변경)에 남는다.
- 데이터 권한(7.2절): 조회는 읽기 공장, 저장·처리는 쓰기 공장.
"""

from __future__ import annotations

import ipaddress

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ....lookups import fill_help
from ...md.models import MdCrew
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond
from ..models import SyPopLoginLog, SyPopTerminal
from ..pop_services import KEY_WARN_DAYS, term_change_crew, term_discard, term_issue_code, term_resume, term_stop
from ..services import account_log, next_no
from ._common import audit_cols, fill_audit

PID = "01-06"
FUNC = "SY.TERM.ENROLL"

COLS = [
    F("term_seq", "단말", "int", hidden=True, readonly=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("expire_warn", "단말 키 만료 임박", "check", hidden=True, readonly=True),
    F("key_expire_days", "단말 키 남은 일수", "int", hidden=True, readonly=True),
    F("term_no", "단말번호", readonly=True, width=110),
    F("term_name", "단말명", required=True, width=160),
    F("crew_seq", "작업반", "help", help="crew", help_ctx=["plant_seq"], required=True, width=120),
    F("location", "위치", width=140),
    F("status", "상태", "code", major="1505", readonly=True, width=70),
    F("ip_cidr", "IP 대역", width=130),
    F("enroll_expires_at", "등록 코드 유효시각", "datetime", readonly=True, width=140),
    F("key_issued_at", "단말 키 발급일시", "datetime", readonly=True, width=140),
    F("key_expires_at", "단말 키 만료일", "date", readonly=True, width=100),
    F("last_seen_at", "마지막 접속", "datetime", readonly=True, width=140),
    F("last_ip", "마지막 IP", readonly=True, width=110),
    F("label_printer", "라벨 프린터", width=130),
    F("remark", "비고", width=160),
    *audit_cols(),
]
EDIT = {"term_name", "location", "ip_cidr", "label_printer", "remark"}


def _cidr(v) -> str | None:
    v = (v or "").strip() if isinstance(v, str) else v
    if not v:
        return None
    return str(ipaddress.ip_network(v, strict=False))


@screen(PID)
class PopTerminalScreen(Screen):
    module = "sy"
    name = "POP단말등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    actions = [
        Action(id="enroll_code", label="등록 코드 발급", need="rw", scope="rows", action_cd=FUNC,
               ask="고른 단말의 등록 코드를 발급합니다. 코드는 한 번만 보입니다. 사용 중인 단말이면 새 코드로 등록할 때 지금 키오스크의 등록이 풀립니다. 계속하시겠습니까?"),
        Action(id="stop", label="정지", need="rw", scope="rows", action_cd=FUNC,
               ask="고른 단말을 정지합니다. 로그인한 작업자의 세션이 끝나고 로그인할 수 없게 됩니다. 계속하시겠습니까?"),
        Action(id="resume", label="정지 해제", need="rw", scope="rows", action_cd=FUNC),
        Action(id="discard", label="폐기", need="rw", scope="rows", action_cd=FUNC,
               ask="고른 단말을 폐기합니다. 되돌릴 수 없고 단말 키가 무효가 됩니다. 계속하시겠습니까?"),
    ]
    cond = [
        plant_cond(),
        F("crew_seq", "작업반", "help", help="crew", help_ctx=["plant_seq"]),
        F("status", "상태", "code", major="1505"),
    ]
    sheets = [Sheet(id="term", label="POP 단말", key=["term_seq"], columns=COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        q = select(SyPopTerminal).where(SyPopTerminal.plant_seq == plant)
        if cond.get("crew_seq"):
            q = q.where(SyPopTerminal.crew_seq == cond["crew_seq"])
        if cond.get("status"):
            q = q.where(SyPopTerminal.status == cond["status"])
        terms = list(s.scalars(q.order_by(SyPopTerminal.term_no)))
        today = clock.today()
        rows = []
        for t in terms:
            days = (t.key_expires_at.date() - today).days if t.key_expires_at else None
            rows.append({
                "term_seq": t.term_seq, "plant_seq": t.plant_seq, "term_no": t.term_no, "term_name": t.term_name,
                "crew_seq": t.crew_seq, "location": t.location, "status": t.status, "ip_cidr": t.ip_cidr,
                "enroll_expires_at": t.enroll_expires_at, "key_issued_at": t.key_issued_at,
                "key_expires_at": t.key_expires_at.date() if t.key_expires_at else None, "last_seen_at": t.last_seen_at,
                "last_ip": t.last_ip, "label_printer": t.label_printer, "remark": t.remark, "key_expire_days": days,
                "expire_warn": days is not None and days <= KEY_WARN_DAYS and code_name(t.status) == "사용"})
        fill_help(s, rows, "crew_seq", "crew")
        return {"head": None, "sheets": {"term": {"rows": fill_audit(s, rows, terms)}}}

    # ---------- 저장 ----------
    def _crew(self, ctx: ScreenContext, crew_seq, plant_seq, errs: Errors, i: int) -> MdCrew | None:
        c = ctx.session.get(MdCrew, crew_seq) if crew_seq else None
        if c is None or not c.use_yn:
            errs.add("term", i, "crew_seq", "사용 중인 작업반을 고르십시오.")
            return None
        if plant_seq is not None and c.plant_seq != plant_seq:
            errs.add("term", i, "crew_seq", "단말의 공장에 있는 작업반을 고르십시오.")
            return None
        return c

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        adds, upds, dels = [], [], []
        for i, r in enumerate(sheets.get("term", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "D":
                t = s.get(SyPopTerminal, r.get("term_seq")) if r.get("term_seq") else None
                if t is None:
                    continue
                need_write_plant(ctx, t.plant_seq)
                used = s.scalar(select(func.count()).select_from(SyPopLoginLog).where(SyPopLoginLog.term_seq == t.term_seq))
                if code_name(t.status) != "등록대기" or t.last_seen_at is not None or used:
                    raise Conflict(f"{t.term_no}: 행삭제는 등록대기이고 접속 기록이 없는 단말만 됩니다. 정지나 폐기를 쓰십시오.")
                dels.append(t)
                continue
            if not str(r.get("term_name") or "").strip():
                errs.add("term", i, "term_name", "단말명은 필수입니다.")
            try:
                r["ip_cidr"] = _cidr(r.get("ip_cidr"))
            except ValueError:
                errs.add("term", i, "ip_cidr", "IP 대역은 CIDR 모양(예: 10.20.30.0/24)으로 넣으십시오.")
            if st == "A":
                c = self._crew(ctx, r.get("crew_seq"), r.get("plant_seq"), errs, i)
                if c is not None:
                    need_write_plant(ctx, c.plant_seq)
                    adds.append((r, c))
            else:
                t = s.get(SyPopTerminal, r.get("term_seq")) if r.get("term_seq") else None
                if t is None:
                    errs.add("term", i, "term_no", "없는 단말입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, t.plant_seq)
                if code_name(t.status) == "폐기":
                    raise Conflict(f"{t.term_no}은(는) 폐기된 단말이라 고칠 수 없습니다.")
                check_updated_at(t, r.get("updated_at"))
                c = self._crew(ctx, r.get("crew_seq"), t.plant_seq, errs, i)
                upds.append((t, r, c))
        errs.raise_if_any()
        by = ctx.user.user_seq
        ended = 0
        for r, c in adds:
            t = SyPopTerminal(term_no=self._new_no(ctx, c.plant_seq), plant_seq=c.plant_seq, crew_seq=c.crew_seq,
                              status=code("1505", "등록대기", session=s), term_name="")
            apply(t, r, [f for f in COLS if f.name in EDIT], is_new=True)
            s.add(t)
            s.flush()
            account_log(s, "단말등록", "단말", t.term_seq, {"term_no": t.term_no, "kind": "신규", "crew_seq": c.crew_seq})
        for t, r, c in upds:
            before = {k: getattr(t, k) for k in EDIT}
            apply(t, r, [f for f in COLS if f.name in EDIT], is_new=False)
            changes = {k: [before[k], getattr(t, k)] for k in EDIT if before[k] != getattr(t, k)}
            if c is not None and c.crew_seq != t.crew_seq:
                ended += term_change_crew(s, t, c.crew_seq, by=by)
            if changes:
                account_log(s, "단말등록", "단말", t.term_seq, {"term_no": t.term_no, "kind": "수정", "changes": changes})
        for t in dels:
            account_log(s, "단말등록", "단말", t.term_seq, {"term_no": t.term_no, "kind": "삭제"})
            s.delete(t)
        s.flush()
        msg = "저장했습니다."
        if ended:
            msg += f" 작업반을 바꾼 단말의 POP 세션 {ended}개를 끝냈습니다."
        return {"key": None, "message": msg}

    def _new_no(self, ctx: ScreenContext, plant_seq: int) -> str:
        """`SY_TERM` 채번. seed가 채번 없이 넣은 번호(POP-P1-001~011)와 겹치면 다음 번호를 받는다."""
        s = ctx.session
        for _ in range(1000):
            no = next_no("SY_TERM", plant_seq=plant_seq, session=s)
            if no is None:
                raise Conflict("단말번호 채번 규칙(SY_TERM)의 자동생성이 꺼져 있습니다.")
            if s.scalar(select(SyPopTerminal.term_seq).where(SyPopTerminal.term_no == no)) is None:
                return no
        raise Conflict("단말번호를 받지 못했습니다.")

    # ---------- 처리 ----------
    def _targets(self, ctx: ScreenContext, rows: list[dict]) -> list[SyPopTerminal]:
        seqs = [r.get("term_seq") for r in rows if r.get("term_seq")]
        if not seqs:
            raise Invalid("처리할 단말을 시트에서 고르십시오(새 행은 먼저 저장하십시오).")
        out = []
        for seq in dict.fromkeys(seqs):
            t = ctx.session.get(SyPopTerminal, seq)
            if t is None:
                raise Conflict("없는 단말입니다. 다시 조회하십시오.")
            need_write_plant(ctx, t.plant_seq, "단말 처리")
            out.append(t)
        return out

    def action_enroll_code(self, ctx: ScreenContext, key, rows, params) -> dict:
        shown = []
        for t in self._targets(ctx, rows):
            raw, exp = term_issue_code(ctx.session, t)
            shown.append({"label": f"{t.term_no} 등록 코드 (유효 {exp.strftime('%H:%M')}까지)", "value": raw, "copy": True})
        return {"message": f"등록 코드를 발급했습니다({len(shown)}대). 단말의 P01-01 화면에 넣으십시오. 이 창을 닫으면 다시 볼 수 없습니다.",
                "show": shown}

    def action_stop(self, ctx: ScreenContext, key, rows, params) -> dict:
        ts = self._targets(ctx, rows)
        for t in ts:
            term_stop(ctx.session, t, by=ctx.user.user_seq)
        return {"message": f"단말을 정지했습니다({len(ts)}대)."}

    def action_resume(self, ctx: ScreenContext, key, rows, params) -> dict:
        out = [f"{t.term_no} → {term_resume(ctx.session, t, by=ctx.user.user_seq)}" for t in self._targets(ctx, rows)]
        return {"message": "정지를 풀었습니다: " + ", ".join(out)}

    def action_discard(self, ctx: ScreenContext, key, rows, params) -> dict:
        ts = self._targets(ctx, rows)
        for t in ts:
            term_discard(ctx.session, t, by=ctx.user.user_seq)
        return {"message": f"단말을 폐기했습니다({len(ts)}대)."}
