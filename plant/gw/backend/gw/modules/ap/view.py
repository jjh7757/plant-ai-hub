"""열람 판정(7.6절), 열람 이력 쓰기(7.7절), 문서 보기 읽기 모델(5.4절), 수신 확인, 열람 거부 반복 알림(7.10절).

- **열람 판정은 이 파일의 `ap_can_view` 하나다.** 문서 내용을 돌려주는 모든 처리(문서 보기·첨부·댓글·열람이력·연동맵·참조문서 후보)가 이 함수를 거친다.
  권한그룹·`is_super`로 건너뛰는 길이 없다(8.4절 "관리 권한으로 문서 열기").
- **거부는 값으로 돌려준다.** `doc_open`은 거부도 `ap_view_log`에 남겨야 하므로(7.7절) 예외를 던지지 않고 `{ok: False, ...}`를 돌려준다.
  부른 쪽(라우터)이 **커밋한 뒤** `NotFound(DENY_MESSAGE)`(404 한 가지, 8.4절 "문서 ID를 넘겨짚어 열기")를 만든다. 예외를 먼저 던지면 요청의 트랜잭션이
  되돌려져 거부 기록이 사라진다.
- 처리에서 `commit()`하지 않는다(`gw/core.py` 머리 주석의 규약).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import NotFound

from gw.core import (
    attach_list, code, emp_get, emp_of_user, env, env_bool, env_int, grade_cleared, grade_level, group_members, nt_close, nt_put,
    user_of_emp,
)
from gw.modules.al.services import absence_of, can_final_approve, delegate_of
from gw.modules.fm.services import form_get
from gw.modules.sy.models import SyUser

from . import hooks
from .models import ApActionLog, ApComment, ApDoc, ApDocBody, ApLine, ApRecv, ApRecvMember, ApViewLog
from .util import (
    C, KIND_APPR, KIND_COOP, KIND_RECV, KIND_VIEW, LS_COOP_TURN, LS_END, LS_FINAL, LS_HOLD, LS_OK, LS_SKIP, LS_TURN, N, S, ST_DONE,
    ST_DRAFT, ST_RECALL, ST_REJECT, ST_RUN, comment_defaults, current_line, doc_key, lines_of, log_action, now, recv_of, today,
)

DENY_MESSAGE = "문서를 볼 수 없습니다."
BURST_COUNT = 20  # 10분 안에 이 건수를 넘으면 `AP-DENY-BURST`(7.6절)
BURST_MINUTES = 10

# 화면 주소의 `from` 값 → 열람경로(3506). 판정에는 쓰지 않고 기록에만 쓴다(7.6절). 모르는 값·없는 값은 `주소직접`.
FROM_PATHS = {"box": "결재함", "dash": "대시보드", "noti": "알림", "erp": "ERP결재상태", "map": "문서연동맵", "ref": "참조문서",
              "folder": "개인문서함"}
PATH_NAMES = ("결재함", "대시보드", "알림", "주소직접", "ERP결재상태", "문서연동맵", "참조문서", "개인문서함", "결재진행조회")
ENDED = (ST_DONE, ST_REJECT, ST_RECALL)


def view_path(value: str | None) -> str:
    """`from` 값 또는 열람경로 이름 → 열람경로 이름(3506)."""
    if value in PATH_NAMES:
        return value  # type: ignore[return-value]
    return FROM_PATHS.get(value or "", "주소직접")


# ---------------------------------------------------------------- 키로 문서 찾기


def resolve_doc(s: Session, key: Any) -> ApDoc | None:
    """`ApDoc`은 그대로, `int`는 내부 키(`doc_seq`, 다른 처리가 부르는 길), `str`은 화면 키: 결재 문서 ID, 또는 숫자뿐이면 **임시저장 문서의
    `doc_seq`**(4.8절. 상신된 문서를 내부 키로 여는 길은 없다)."""
    if key is None:
        return None
    if isinstance(key, ApDoc):
        return key
    if isinstance(key, int):
        return s.get(ApDoc, key)
    text = str(key).strip()
    if not text:
        return None
    if text.isdigit():
        d = s.get(ApDoc, int(text))
        return d if d is not None and d.status == C("3501", ST_DRAFT, s) else None
    return s.scalars(select(ApDoc).where(ApDoc.doc_id == text)).first()


def _who(s: Session, who: Any) -> tuple[str | None, int | None]:
    """`int`는 user_seq, `str`은 사번 → (사번, user_seq). 사원이 아닌 계정은 사번 None."""
    if isinstance(who, int):
        return emp_of_user(who, session=s), who
    emp = str(who) if who else None
    return emp, (user_of_emp(emp, session=s) if emp else None)


def _grade_level_env(s: Session, key: str, default: str) -> int:
    return grade_level(env(key, default, session=s) or default, session=s)


# ---------------------------------------------------------------- 7.6절 열람 판정


def ap_can_view(doc: Any, who: Any, at: date | datetime | None = None, *, session: Session | None = None) -> dict:
    """7.6절의 표를 위에서부터 처음 맞는 줄로 판정한다. 돌려주는 값:

    `{ok, relation, role, reason, watermark_yn, can_body, can_attach, can_opinion, can_comment, can_history, can_print, acted_as_delegate}`

    - `doc`: `ApDoc` · `int`(내부 `doc_seq`) · `str`(결재 문서 ID, 숫자뿐이면 임시저장의 `doc_seq`) · None. `who`: `int`(user_seq) · `str`(사번).
    - `relation`(= `role`): 기안자·결재·협조·대결·수신·열람·없음(3~7번의 관계, 거부는 없음 또는 9번의 그 관계).
    - `reason`: 거부 사유(3508), 보기면 None. 7-1번(수신 전)의 관계는 설계서가 `—`로 적었고 기록 칸이 관계 이름만 받아 `없음`으로 둔다.
    - 나머지 칸은 8.3절 표: 본문·첨부·결재의견·댓글 달기는 보기와 같다(통제기술 자격은 9번이 이미 거른다). `can_history`(열람이력 창)는 기안자·결재·협조의
      원 결재자와 칸을 대결로 처리한 사람. `can_print`는 보기이고 등급이 `ap.print_block_grade`(통제기술) 아래일 때.
    """
    s = S(session)
    emp, _uid = _who(s, who)
    d = resolve_doc(s, doc)
    day = at.date() if isinstance(at, datetime) else (at or today())
    return _judge(s, d, emp, day)


def view_ok(doc_seq: int, emp_no: str) -> bool:
    """`hooks.register_view_check`에 등록하는 얇은 껍데기(`draft_save`·`ap_submit`의 참조문서 거르기)."""
    from plant_common.db.engine import current_session

    return bool(ap_can_view(int(doc_seq), emp_no, session=current_session())["ok"])


def _res(ok: bool, relation: str, reason: str | None = None, **flags: Any) -> dict:
    base = {"ok": ok, "relation": relation, "role": relation, "reason": reason, "watermark_yn": False, "can_body": False,
            "can_attach": False, "can_opinion": False, "can_comment": False, "can_history": False, "can_print": False,
            "acted_as_delegate": False}
    base.update(flags)
    return base


def _judge(s: Session, doc: ApDoc | None, emp: str | None, day: date) -> dict:
    deny = lambda rel, reason: _res(False, rel, reason)  # noqa: E731
    if doc is None:  # 1
        return deny("없음", "없는 문서")
    st = N(doc.status, s)
    if st == ST_DRAFT and emp != doc.drafter_emp_no:  # 2
        return deny("없음", "임시저장 문서")
    if emp is None:  # 사원이 아닌 계정(설치 계정 등)은 어떤 관계도 없다
        return deny("없음", "관계 없음")
    lines = lines_of(s, doc.doc_seq)
    ended = st in ENDED
    rel: str | None = None
    acted_delegate = any(ln.line_no > 0 and ln.acting_yn and ln.actor_emp_no == emp for ln in lines)
    mine = [ln for ln in lines if ln.line_no > 0 and ln.emp_no == emp]
    if emp == doc.drafter_emp_no:  # 3
        rel = "기안자"
    if rel is None:  # 4
        for ln in mine:
            if st == ST_RUN or (ended and (ln.acted_at is not None or N(ln.status, s) == LS_SKIP)):
                rel = N(ln.line_kind, s)  # 결재 또는 협조
                break
    if rel is None:  # 5
        if acted_delegate:
            rel = "대결"
        elif st == ST_RUN:
            cur = current_line(s, doc, lines)
            if cur is not None and cur.line_no > 0:
                dd = delegate_of(cur.emp_no, day, doc.sec_grade, doc.drafter_emp_no, session=s)
                if not dd["none"] and dd["delegate_emp_no"] == emp:
                    rel = "대결"
    recv = recv_of(s, doc.doc_seq)
    if rel is None:  # 6
        view_kind = C("2506", KIND_VIEW, s)
        if any(r.recv_kind == view_kind and r.emp_no == emp for r in recv):
            rel = "열람"
    if rel is None:  # 7
        if st == ST_DONE:
            if s.get(ApRecvMember, (doc.doc_seq, emp)) is not None:
                rel = "수신"
        elif _in_recv_lines(s, recv, emp):  # 7-1
            return deny("없음", "수신 전")
    if rel is None:  # 8
        return deny("없음", "끝난 문서의 미처리 칸" if (ended and mine) else "관계 없음")
    if grade_level(doc.sec_grade, session=s) >= 4:  # 9
        if not grade_cleared(emp, doc.sec_grade, day, session=s)["ok"]:
            return deny(rel, "등급 자격 없음")
    # 10
    level = grade_level(doc.sec_grade, session=s)
    wm = level >= _grade_level_env(s, "ap.screen_watermark_grade", "대외비")
    can_print = level < _grade_level_env(s, "ap.print_block_grade", "통제기술")
    return _res(True, rel, None, watermark_yn=wm, can_body=True, can_attach=True, can_opinion=True, can_comment=True,
                can_history=rel in ("기안자", "결재", "협조") or (rel == "대결" and acted_delegate), can_print=can_print,
                acted_as_delegate=acted_delegate)


def _in_recv_lines(s: Session, recv: list[ApRecv], emp: str) -> bool:
    """수신 줄의 사람이거나 부서 수신의 구성원(7-1번). 완료 전이므로 `ap_recv_member`가 없어 줄에서 직접 본다."""
    kind = C("2506", KIND_RECV, s)
    from gw.core import dept_members

    sub = env_bool("ap.recv_dept_include_sub", False, session=s)
    for r in recv:
        if r.recv_kind != kind:
            continue
        if r.emp_no:
            if r.emp_no == emp:
                return True
        elif r.dept_cd and emp in dept_members(r.dept_cd, include_sub=sub, session=s):
            return True
    return False


# ---------------------------------------------------------------- 7.7절 열람 이력 쓰기


def _viewer_key(s: Session, user_seq: int, emp: str | None) -> str:
    if emp:
        return emp
    u = s.get(SyUser, user_seq)
    return (u.user_id if u is not None else str(user_seq))[:20]


def write_view_log(s: Session, *, doc: ApDoc | None, req_key: Any, emp: str | None, user_seq: int, relation: str, path: str,
                   allowed: bool, reason: str | None, client_ip: str | None = None) -> ApViewLog:
    """`ap_view_log` 한 줄. 같은 사람이 같은 문서를 1분 안에 다시 열어도 줄마다 남긴다(합치지 않는다, 7.7절)."""
    row = ApViewLog(viewed_at=clock.now_ms(), doc_seq=doc.doc_seq if doc is not None else None, req_key=str(req_key)[:30],
                    viewer_emp_no=_viewer_key(s, user_seq, emp), viewer_user_seq=user_seq, relation=relation,
                    path=C("3506", path, s), result=C("3507", "보기" if allowed else "거부", s),
                    deny_reason=C("3508", reason, s) if (not allowed and reason) else None,
                    client_ip=(client_ip if client_ip is not None else (ctxmod.current().client_ip or ""))[:45])
    s.add(row)
    s.flush()
    return row


def check_deny_burst(s: Session, user_seq: int, emp: str | None, client_ip: str | None) -> bool:
    """같은 사람의 거부가 10분 안에 20건을 넘으면 `AP-DENY-BURST`를 보안감사에 보낸다(7.6절). 10분 칸마다 한 번만. 보냈으면 참."""
    t = clock.now_ms()
    key = _viewer_key(s, user_seq, emp)
    since = t - timedelta(minutes=BURST_MINUTES)
    deny = C("3507", "거부", s)
    q = select(ApViewLog.req_key).where(ApViewLog.viewer_user_seq == user_seq, ApViewLog.result == deny, ApViewLog.viewed_at >= since)
    keys = list(s.scalars(q))
    if len(keys) <= BURST_COUNT:
        return False
    bucket = t.strftime("%Y%m%d%H") + str(t.minute // BURST_MINUTES)
    sn = emp_get(emp, session=s) if emp else None
    label = f"{sn['name']}({emp})" if sn else key
    ip = client_ip if client_ip is not None else (ctxmod.current().client_ip or "")
    made = nt_put("AP-DENY-BURST", [(u, "보안감사") for u in group_members("AUDIT", session=s)], {"ref_table": "ap_view_log"},
                  {"user_label": label, "deny_count": f"{len(keys)}건", "doc_count": f"{len(set(keys))}건", "ip": ip,
                   "doc_id": keys[-1]},  # 링크 틀(`/approval/docs/{doc_id}`)이 요구하는 값: 마지막으로 요청한 ID
                  f"DENY-BURST:{user_seq}:{bucket}", session=s)
    return bool(made)


# ---------------------------------------------------------------- 수신 확인 (7.3절)


def confirm_receive(s: Session, doc: ApDoc, emp: str, user_seq: int | None, client_ip: str | None = None) -> bool:
    """완료 문서의 수신자가 열면 그 사람의 `ap_recv_member`를 `확인`, 처리 이력 `수신확인`, `AP-RECEIVE` 닫기. 바꿨으면 참(이미 확인이면 거짓)."""
    if doc.status != C("3501", ST_DONE, s):
        return False
    m = s.get(ApRecvMember, (doc.doc_seq, emp))
    if m is None or m.status == C("3510", "확인", s):
        return False
    m.status, m.confirmed_at = C("3510", "확인", s), now()
    s.flush()
    log_action(s, doc, "수신확인", actor_emp_no=emp, line_no=None, client_ip=client_ip)
    if user_seq is not None:
        nt_close("AP-RECEIVE", doc_key(doc), user_seq, session=s)
    return True


# ---------------------------------------------------------------- 5.4절 문서 보기 읽기 모델


def doc_open(doc_key_: Any, user_seq: int, path: str | None = "주소직접", client_ip: str | None = None, *,
             session: Session | None = None) -> dict:
    """03-04를 연다. 판정(`ap_can_view`) → 열람 이력 한 줄(보기·거부, 거부 사유) → 거부가 몰리면 `AP-DENY-BURST` → 보기면 수신 확인 → 읽기 모델.

    거부: `{ok: False, reason, relation, message: DENY_MESSAGE}`(**예외가 아니다**, 모듈 머리 주석). 라우터가 커밋하고 404를 만든다.
    보기: `{ok: True, doc_seq, doc_id, relation, watermark_yn, watermark_text, head, tools, buttons, can_final_approve, final_approve, acting_notice,
    lines, recv, viewers, opinions, body, attachments, refs, erp, comments, row_ver, history_allowed, comment_defaults}`.
    `path`는 `from` 값 또는 열람경로 이름(`view_path`)."""
    s = S(session)
    emp, _ = _who(s, user_seq)
    d = resolve_doc(s, doc_key_)
    day = today()
    r = _judge(s, d, emp, day)
    write_view_log(s, doc=d, req_key=doc_key_ if not isinstance(doc_key_, ApDoc) else doc_key_.doc_id, emp=emp, user_seq=user_seq,
                   relation=r["relation"], path=view_path(path), allowed=r["ok"], reason=r["reason"], client_ip=client_ip)
    if not r["ok"]:
        check_deny_burst(s, user_seq, emp, client_ip)
        return {"ok": False, "reason": r["reason"], "relation": r["relation"], "message": DENY_MESSAGE}
    confirm_receive(s, d, emp, user_seq, client_ip)
    return {"ok": True, **_model(s, d, emp, user_seq, r, day)}


def _name_grade(ln: ApLine) -> str:
    return f"{ln.name_snap} {ln.grade_name_snap}".strip()


def _strip_dept(label: str) -> str:
    return label.split(" / ")[0]


def _stamp(status: str, opinion: str | None) -> str | None:
    if status in ("대기", "전결생략", "종료"):
        return None
    if status == "협조" and opinion == "반대 의견":
        return "협조(반대)"
    return status


def _model(s: Session, doc: ApDoc, emp: str, user_seq: int, r: dict, day: date) -> dict:
    from . import comments, relations

    st = N(doc.status, s)
    lines = lines_of(s, doc.doc_seq)
    cur = current_line(s, doc, lines)
    is_drafter = emp == doc.drafter_emp_no
    form = form_get(doc.form_seq, session=s) or {}
    # 결재선 (4.3절 칸 머리 `역할: 상태`)
    out_lines = []
    cur_delegate = None
    for ln in lines:
        status = N(ln.status, s)
        opinion = N(ln.coop_opinion, s)
        acting = None
        if ln.acting_yn and ln.actor_emp_no:
            acting = {"emp_no": ln.actor_emp_no, "name": f"{ln.actor_name_snap or ''} {ln.actor_grade_name_snap or ''}".strip(),
                      "absence_seq": ln.absence_seq, "text": f"대결 {ln.actor_name_snap} {ln.actor_grade_name_snap or ''}".strip()}
        will = None
        if cur is not None and ln.line_no == cur.line_no and ln.line_no > 0 and st == ST_RUN:
            dd = delegate_of(ln.emp_no, day, doc.sec_grade, doc.drafter_emp_no, session=s)
            if not dd["none"]:
                dn = (emp_get(dd["delegate_emp_no"], session=s) or {}).get("name", dd["delegate_emp_no"])
                will = {"emp_no": dd["delegate_emp_no"], "absence_seq": dd["absence_seq"], "from_date": dd["from_date"],
                        "to_date": dd["to_date"], "text": f"{ln.name_snap} (대결 {dn})"}
                cur_delegate = (ln, dd)
        out_lines.append({
            "line_no": ln.line_no, "line_kind": N(ln.line_kind, s), "status": status, "head": f"{N(ln.line_kind, s)}: {status}",
            "stamp": _stamp(status, opinion), "emp_no": ln.emp_no, "name": _name_grade(ln), "dept_name": ln.dept_name_snap,
            "duty_name": ln.duty_name_snap, "acted_at": ln.acted_at, "arrived_at": ln.arrived_at, "acting": acting,
            "delegate_pending": will, "coop_opinion": opinion, "is_current": cur is not None and ln.line_no == cur.line_no,
            "skipped": status == LS_SKIP, "ended": status == LS_END, "blocked_reason": ln.blocked_reason,
            "replaced_from_emp_no": ln.replaced_from_emp_no})
    # 수신·열람 줄 (4.4절 아래 표)
    recv_rows, view_rows = recv_of(s, doc.doc_seq), []
    members = {}
    for m in s.scalars(select(ApRecvMember).where(ApRecvMember.doc_seq == doc.doc_seq)):
        members.setdefault(m.recv_seq, []).append(m)
    recv_kind, confirmed = C("2506", KIND_RECV, s), C("3510", "확인", s)
    recv_items = []
    for rr in recv_rows:
        if rr.recv_kind != recv_kind:
            view_rows.append({"label": rr.label_snap, "emp_no": rr.emp_no})
            continue
        ms = members.get(rr.recv_seq, [])
        if st != ST_DONE:
            recv_items.append({"label": rr.label_snap, "status": None, "note": "완료되면 전달"})
        elif rr.emp_no:
            m = next((x for x in ms if x.emp_no == rr.emp_no), None)
            recv_items.append({"label": rr.label_snap, "status": N(m.status, s) if m else None,
                               "confirmed_at": m.confirmed_at if m else None})
        else:
            n_ok = sum(1 for x in ms if x.status == confirmed)
            recv_items.append({"label": f"{rr.label_snap} ({len(ms)}명 중 {n_ok}명 확인)", "status": None, "members": len(ms),
                               "confirmed": n_ok})
    # 결재의견: 처리 이력에서 처리 순서대로(보류 뒤 재처리도 한 줄씩)
    opinions = _opinions(s, doc, lines)
    # 본문·첨부·댓글·참조문서
    body_row = s.get(ApDocBody, doc.doc_seq)
    body = None
    if body_row is not None:
        try:
            body = json.loads(body_row.body_json)
        except ValueError:
            body = {"raw": body_row.body_json}
    atts = attach_list(doc.attach_group_seq, session=s) if doc.attach_group_seq else []
    # 처리 버튼
    buttons, fin, acting_notice = _buttons(s, doc, lines, cur, emp, day, is_drafter)
    reg = {"reg_rev": doc.reg_rev, "reg_row_no": doc.reg_row_no, "line_diff_cnt": doc.line_diff_cnt, "retain_until": doc.retain_until}
    wm_text = f"{emp} {(emp_get(emp, session=s) or {}).get('name', '')} {clock.now().strftime('%Y-%m-%d %H:%M')}".strip() \
        if r["watermark_yn"] else None
    can_copy = (is_drafter and st in ENDED and bool(form.get("allow_copy")) and N(doc.origin_kind, s) == "일반")
    return {
        "doc_seq": doc.doc_seq, "doc_id": doc.doc_id, "relation": r["relation"], "watermark_yn": r["watermark_yn"],
        "watermark_text": wm_text,
        "head": {"form_name": doc.form_name, "doc_no": doc.doc_no, "doc_no_label": f"문서번호 : {doc.doc_no or '미부여'}",
                 "title": doc.title, "status": st, "badge": N(doc.badge, s), "sec_grade": N(doc.sec_grade, s),
                 "data_origin": N(doc.data_origin, s), "doc_id": doc.doc_id, "origin_kind": N(doc.origin_kind, s),
                 "drafter_emp_no": doc.drafter_emp_no, "drafter_label": doc.drafter_label, "submitted_at": doc.submitted_at,
                 "ended_at": doc.ended_at, "pjt_no": doc.pjt_no, "amount": doc.amount, "submit_comment": doc.submit_comment,
                 "reg": reg},
        "tools": {"print": r["can_print"], "history": r["can_history"], "map": True, "copy": can_copy,
                  "folder": is_drafter and st != ST_DRAFT},
        "buttons": buttons, "can_final_approve": bool(fin and fin.get("ok")), "final_approve": fin, "acting_notice": acting_notice,
        "lines": out_lines, "recv": {"items": recv_items, "empty": not recv_items},
        "viewers": {"items": view_rows, "empty": not view_rows}, "opinions": opinions, "body": body,
        "body_hash": body_row.body_hash if body_row is not None else None, "attachments": atts,
        "refs": relations.refs_of_doc(s, doc, emp, day), "erp": _erp(s, doc, st),
        "comments": comments.comment_rows(s, doc, user_seq), "row_ver": doc.row_ver, "history_allowed": r["can_history"],
        "comment_defaults": comment_defaults(s),
    }


OPINION_ACTIONS = ("상신", "승인", "전결", "반려", "보류", "협조", "회수")


def _opinions(s: Session, doc: ApDoc, lines: list[ApLine]) -> list[dict]:
    by_no = {ln.line_no: ln for ln in lines}
    codes_ = [C("3504", n, s) for n in OPINION_ACTIONS]
    q = select(ApActionLog).where(ApActionLog.doc_seq == doc.doc_seq, ApActionLog.action.in_(codes_)).order_by(ApActionLog.act_seq)
    out = []
    for a in s.scalars(q):
        ln = by_no.get(a.line_no) if a.line_no is not None else None
        who = _strip_dept(a.actor_label)
        label = who
        if a.acting_yn and ln is not None:  # "조현우 과장 (임수빈 부장 대결)"
            label = f"{who} ({_name_grade(ln)} 대결)"
        detail = {}
        if a.detail_json:
            try:
                detail = json.loads(a.detail_json)
            except ValueError:
                detail = {}
        out.append({"line_no": a.line_no, "who": label, "actor_emp_no": a.actor_emp_no, "acting_yn": a.acting_yn,
                    "action": N(a.action, s), "acted_at": a.acted_at, "comment": a.comment,
                    "opposed": detail.get("coop_opinion") == "반대 의견"})
    return out


def _buttons(s: Session, doc: ApDoc, lines: list[ApLine], cur: ApLine | None, emp: str, day: date, is_drafter: bool):
    """차례인 결재 칸의 주인: 승인·전결(`can_final_approve`)·반려·보류(이미 보류면 숨김). 협조 칸의 주인: 협조 확인. 기안자: 회수(7.3절 조건일 때)."""
    buttons: list[str] = []
    fin = None
    notice = None
    if doc.status != C("3501", ST_RUN, s):
        return buttons, fin, notice
    if cur is not None and cur.line_no > 0:
        mine, acting = False, False
        if cur.emp_no == emp:
            mine = True
        else:
            dd = delegate_of(cur.emp_no, day, doc.sec_grade, doc.drafter_emp_no, session=s)
            if not dd["none"] and dd["delegate_emp_no"] == emp:
                mine, acting = True, True
                orig = emp_get(cur.emp_no, session=s) or {}
                notice = (f"{cur.name_snap} {cur.grade_name_snap}({cur.duty_name_snap})의 대결로 처리합니다 · 부재 "
                          f"{dd['from_date'].strftime('%Y-%m-%d')} ~ {dd['to_date'].strftime('%m-%d')}")
                notice = {"text": notice, "orig_emp_no": cur.emp_no, "orig_name": orig.get("name"),
                          "from_date": dd["from_date"], "to_date": dd["to_date"], "absence_seq": dd["absence_seq"]}
        status, kind = N(cur.status, s), N(cur.line_kind, s)
        if mine and kind == KIND_APPR and status in (LS_TURN, LS_HOLD):
            buttons += ["승인"]
            fin = can_final_approve(doc.form_seq, cur.emp_no, doc.amount, doc.reg_rev, "결재", doc.drafter_emp_no,
                                    emp if acting else None, day, session=s)
            if fin["ok"]:
                buttons.append("전결")
            buttons.append("반려")
            if status != LS_HOLD:
                buttons.append("보류")
        elif mine and kind == KIND_COOP and status == LS_COOP_TURN:
            buttons.append("협조 확인")
    if is_drafter:
        done = {C("3504", n, s) for n in ("승인", "협조", "보류", "전결")}
        acted = s.scalars(select(ApActionLog.act_seq).where(ApActionLog.doc_seq == doc.doc_seq, ApActionLog.action.in_(done))).first()
        if acted is None:
            buttons.append("회수")
    return buttons, fin, notice


def _erp(s: Session, doc: ApDoc, st: str) -> dict | None:
    """연동 문서만(5.4절 `ERP 처리 결과`). 04가 등록하지 않았으면 기본값(빈 회신)이다."""
    if N(doc.origin_kind, s) != "연동":
        return None
    results = hooks.call_ex("ex_result_of", doc.doc_seq) or []
    ns = hooks.call_ex("ex_notify_state", doc.doc_seq)
    text = None
    if ns:
        state = ns.get("state")
        if state == "대기":
            # 04 7.6절: 대기는 `ex.notify_warn_min`을 넘었을 때(`warn`)만 보인다. 그 안에는 정상 처리 중이라 아무것도 보이지 않는다
            if ns.get("warn"):
                text = f"ERP 통지 대기 ({ns.get('pending_count', 0)}건)"
        elif state == "실패":
            text = "ERP 통지 실패 — 시스템관리자가 확인 중입니다"
        elif state == "거절":
            text = "ERP가 이 상신을 받지 않았습니다 — 문서가 닫혔습니다"
        elif state == "취소":
            text = "ERP 통지 취소됨 — ERP 상태가 그룹웨어와 다릅니다"
    waiting = None
    if st == ST_DONE and not results:
        waiting = f"ERP 처리 결과를 기다리는 중(완료 {doc.ended_at.strftime('%Y-%m-%d %H:%M') if doc.ended_at else ''})"
    cancel = next((r for r in reversed(results) if r.get("kind") == "확정취소"), None)
    head = (f"ERP에서 확정취소됨 {cancel.get('canceled_at') or ''} {cancel.get('canceled_by_name') or ''}".strip()
            if cancel else None)
    return {"results": results, "last": results[-1] if results else None, "notify_state": ns, "notify_text": text,
            "waiting_text": waiting, "cancel_text": head, "reject_reason": (ns or {}).get("reject_reason")}


# ---------------------------------------------------------------- 문서 ID 대신 쓰는 얇은 도우미 (다른 처리가 판정만 필요할 때)


def require_view(s: Session, doc_key_: Any, user_seq: int, at: date | None = None) -> tuple[ApDoc, str, dict]:
    """판정만 필요한 처리(댓글·열람이력·연동맵·참조문서)용. 거부면 `NotFound(DENY_MESSAGE)`(기록 없음 — 7.7절은 03-04 열람만 기록한다).
    `(문서, 사번, 판정)`을 돌려준다."""
    emp, _ = _who(s, user_seq)
    d = resolve_doc(s, doc_key_)
    r = _judge(s, d, emp, at or today())
    if not r["ok"]:
        raise NotFound(DENY_MESSAGE)
    return d, emp, r  # type: ignore[return-value]


def ap_attach_get(doc_id: str, serl: int, user_seq: int, *, group_seq: int | None = None, page: int | None = None,
                  client_ip: str | None = None, session: Session | None = None) -> Any:
    """첨부 내려받기·화면 보기(5.4절 ④, 7.6절 "첨부"): **이 판정이 보기를 돌려준 뒤에만** 01 `attach_get(묶음, serl, user_seq, ctx=doc_id)`을 부른다.
    묶음 번호를 받는 주소가 없다 — 문서의 첨부 묶음(또는 그 문서 댓글의 첨부 묶음 `group_seq`)만 꺼낸다. 볼 수 없는 문서는 `NotFound`.
    돌려주는 값은 01 `attach_get`의 결과(HTTP 응답은 부른 쪽이 `attach_response`로 만든다)."""
    from gw.core import attach_get

    s = S(session)
    doc, _emp, r = require_view(s, doc_id, user_seq)
    if not r["can_attach"]:
        raise NotFound(DENY_MESSAGE)
    allowed = {doc.attach_group_seq} if doc.attach_group_seq else set()
    allowed |= {g for g in s.scalars(select(ApComment.attach_group_seq).where(ApComment.doc_seq == doc.doc_seq,
                                                                              ApComment.attach_group_seq.is_not(None)))}
    gseq = group_seq if group_seq is not None else doc.attach_group_seq
    if gseq is None or gseq not in allowed:
        raise NotFound("첨부 파일을 찾을 수 없습니다.")
    ip = client_ip if client_ip is not None else (ctxmod.current().client_ip or "")
    return attach_get(gseq, serl, user_seq, {"ref": doc.doc_id, "client_ip": ip, "page": page}, session=s)
