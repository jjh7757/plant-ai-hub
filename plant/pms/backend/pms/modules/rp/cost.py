"""IF-PMS-07 비용 현황 수신 (PMS 06 7.5절, 4.2절, 3.3절 `CT_LOW_BAL`).

`services.ct_receive_cost`가 이 파일의 `receive_cost`를 부른다. 01 `@if_endpoint("IF-PMS-07")`(`interfaces/costs.py`)가 서명·중복 요청 검사를 끝낸 본문을 넘긴다.

본문(키는 PMS가 먼저 정했고 ERP 송신 `co/interfaces/pms_budget.py`가 그대로 따랐다. 06 12절, `plant/pms/연동-요청.md`):
`{"erp_pjt_no": 프로젝트번호, "send_seq": 송신 순번, "ym", "is_confirmed", "sec_grade", "data_origin", "rows": [{"pjt_no", "ym", "acct_cd",
"acct_name", "acct_sort_no", "group_cd", "group_name", "send_no", "budget_amt", "budget_degree", "appro_amt", "cost_amt", "is_confirmed"}]}`.
머리의 `erp_pjt_no`(또는 `pjt_no`)·`send_seq`(또는 `send_no`)는 행에 같은 키가 없을 때의 기본값이다(ERP가 프로젝트마다 한 건씩 보내는 모양과
행마다 싣는 모양을 모두 받는다). 행의 `ym`은 `YYYYMM`(또는 `YYYY-MM`), `is_confirmed`는 참거짓·`Y`/`N`·`1`/`0`을 받는다.
머리의 `sec_grade`·`data_origin`과 모르는 머리 키는 읽지 않는다(`ct_` 표에는 등급 칸이 없다).

- 프로젝트가 아직 없으면 요청 전체를 보류한다(`result` `hold`, 7.5절 1). 01이 02의 `release_hold` 뒤 같은 요청을 다시 넘기며, 덮어쓰기라 결과가 같다.
- 한 행이 잘못되면 그 행만 `errors[]`(`level` `error`)로 돌리고 나머지는 처리한다.
- 예산 차수는 숫자면 두 자리로 맞춘다(ERP는 `0`·`1`·`2`처럼 보낸다. 06-06이 차수를 글자로 견주므로 `2`와 `10`이 뒤바뀌지 않게 한다). 없으면 `00`.
- **머리에 `ym`이 있으면 그 프로젝트·연월의 예산과목 행 전부로 본다**(ERP가 보내는 모양, 7.5절 9). 본문에 없는 그 달의 과목은 ERP에서 행이 없어진 것이므로
  집행액과 예산을 0으로 맞춘다(`_clear_missing`). 머리에 `ym`이 없는 본문(행마다 싣는 모양)은 예전처럼 받은 행만 덮어쓴다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from .models import CtBudgetAcct, CtCostMonth, CtPjtBudget

STATE_OK, STATE_LOW, STATE_OVER = 0, 1, 2
STATE_TEXT = {STATE_LOW: "문턱 미만", STATE_OVER: "초과"}


class RowError(Exception):
    """행 하나가 틀렸다. `errors[]`의 한 줄이 된다."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _int(v: Any, name: str, *, default: int | None = None) -> int:
    if v is None or v == "":
        if default is not None:
            return default
        raise RowError("invalid", f"{name}가 없습니다.")
    try:
        if isinstance(v, bool):
            raise ValueError
        d = float(str(v).replace(",", ""))
    except ValueError:
        raise RowError("invalid", f"{name}가 숫자가 아닙니다: {v}") from None
    if d != int(d):
        raise RowError("invalid", f"{name}는 정수(원)여야 합니다: {v}")
    return int(d)


def to_bool(v: Any) -> bool:
    """확정 여부: 참거짓·`Y`/`N`·`1`/`0`·`확정`."""
    if isinstance(v, str):
        return v.strip().upper() in ("Y", "1", "TRUE", "확정")
    return bool(v)


def norm_ym(v: Any) -> str:
    s = str(v or "").strip().replace("-", "")
    if len(s) != 6 or not s.isdigit() or not 1 <= int(s[4:]) <= 12:
        raise RowError("invalid", f"연월(ym)은 YYYYMM 형식이어야 합니다: {v}")
    return s


def _norm_rows(body: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """본문 → 행 목록(머리의 기본값을 채운 것). 형식이 틀리면 `(빈 목록, 문구)`."""
    if not isinstance(body, dict) or not isinstance(body.get("rows"), list):
        return [], "본문에 rows 목록이 없습니다."
    head_no = body.get("erp_pjt_no") or body.get("pjt_no")
    head_seq = body.get("send_seq", body.get("send_no"))
    rows = []
    for r in body["rows"]:
        r = dict(r) if isinstance(r, dict) else {}
        r.setdefault("pjt_no", head_no)
        if r.get("send_no") in (None, ""):
            r["send_no"] = head_seq
        rows.append(r)
    return rows, None


def norm_degree(v: Any) -> str:
    """예산 차수 → 2자리 글자. 숫자면 앞을 0으로 채운다(`2` → `02`). 없으면 `00`."""
    d = "" if v is None else str(v).strip()
    if d.isdigit():
        d = d.zfill(2)
    return d[:2] or "00"


def _month_scope(body: Any) -> tuple[str, str, int] | None:
    """머리에 프로젝트번호·연월·송신 순번이 모두 있으면 `(프로젝트번호, 연월, 순번)`. 그 프로젝트·연월의 행 전부를 실은 본문(ERP의 모양)이다."""
    if not isinstance(body, dict) or body.get("ym") in (None, ""):
        return None
    no = str(body.get("erp_pjt_no") or body.get("pjt_no") or "").strip()
    seq = body.get("send_seq", body.get("send_no"))
    try:
        return (no, norm_ym(body["ym"]), int(seq)) if no and seq not in (None, "") and not isinstance(seq, bool) else None
    except (RowError, TypeError, ValueError):
        return None


def key_of(body: Any) -> str | None:
    """연동 키. 연동 기록과 보류에 쓴다. 머리에 연월이 있으면 ERP 대기열의 키와 같은 `프로젝트번호:연월`, 없으면 첫 행의 `프로젝트번호|연월|예산과목`."""
    scope = _month_scope(body)
    if scope:
        return f"{scope[0]}:{scope[1]}"
    rows, _ = _norm_rows(body if isinstance(body, dict) else {})
    if not rows:
        return None
    r = rows[0]
    if not r.get("pjt_no"):
        return None
    return f"{r['pjt_no']}|{r.get('ym')}|{r.get('acct_cd')}"


def receive_cost(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    """7.5절 수신 처리. 출력 `{"result": "ok"|"hold", "processed", "errors": [{key, level, code, message}], "notes": [...]}`
    (`hold`이면 `hold_reason`이 더 있다)."""
    from ..pj.models import PjProject

    out: dict[str, Any] = {"result": "ok", "processed": 0, "errors": [], "notes": []}
    rows, bad = _norm_rows(body)
    if bad:
        out["errors"].append({"key": None, "level": "error", "code": "invalid", "message": bad})
        return out
    scope = _month_scope(body)
    # 1. 프로젝트 찾기: 하나라도 없으면 요청 전체를 보류한다
    numbers = [str(r["pjt_no"]).strip() for r in rows if r.get("pjt_no")] + ([scope[0]] if scope else [])
    projects = {p.erp_pjt_no: p for p in s.scalars(select(PjProject).where(PjProject.erp_pjt_no.in_(numbers or [""])))}
    for no in dict.fromkeys(numbers):
        if no not in projects:
            return {**out, "result": "hold", "hold_reason": f"프로젝트 없음 {no}"}
    now = clock.now()
    touched: dict[tuple[int, int], int] = {}  # (pjt_seq, budget_acct_seq) → 이 요청이 만진 현재 예산 행 번호
    accts: dict[str, CtBudgetAcct] = {}
    for i, r in enumerate(rows):
        key = f"{r.get('pjt_no')}/{r.get('ym')}/{r.get('acct_cd')}"
        try:
            with s.begin_nested():
                res = _one(s, r, projects, accts, if_request_id, now, touched)
        except RowError as e:
            out["errors"].append({"key": key, "level": "error", "code": e.code, "message": e.message})
            continue
        out["processed"] += 1
        if res.get("stale"):
            out["errors"].append({"key": key, "level": "warn", "code": "stale_send_no", "message": "늦게 도착한 옛 값"})
        if res.get("reopened"):
            out["notes"].append(f"{key}: 마감취소로 잠정 복귀")
    # 9. 그 달의 행 전부를 실은 본문이면 본문에 없는 과목을 0으로 맞춘다. 처리하지 못한 행이 있으면 어느 과목이 빠졌는지 믿을 수 없어 하지 않는다
    if scope:
        if any(e["level"] == "error" for e in out["errors"]):
            out["notes"].append("처리하지 못한 행이 있어 본문에 없는 예산과목을 0으로 맞추지 않았습니다")
        elif all(str(r.get("pjt_no") or "").strip() == scope[0] and _same_ym(r.get("ym"), scope[1]) for r in rows):
            cleared = _clear_missing(s, projects[scope[0]], scope[1], scope[2], {str(r.get("acct_cd") or "").strip() for r in rows},
                                     body.get("is_confirmed"), if_request_id, now, touched)
            if cleared:
                out["notes"].append(f"{scope[0]}/{scope[1]}: 본문에 없는 예산과목 {cleared}건을 0으로 맞춤")
    s.flush()
    alert_low_balance(s, touched, projects)
    return out


def _same_ym(v: Any, ym: str) -> bool:
    try:
        return norm_ym(v) == ym
    except RowError:
        return False


def _clear_missing(s: Session, p: Any, ym: str, seq: int, sent: set[str], confirmed: Any, rid: str, now: datetime, touched: dict) -> int:
    """그 프로젝트·연월에 저장돼 있으나 본문에 없는 예산과목의 행을 0으로 맞춘다(7.5절 9). 0으로 바꾼 행 수.

    ERP는 예산도 당월·누계 집행도 없는 과목의 행을 지우고 그 달 본문에서 뺀다(잘못 잡힌 원가가 다른 과목으로 옮겨진 경우 등). 그대로 두면 PMS에만
    옛 집행액이 남아 프로젝트 합계가 ERP와 어긋난다. 행을 지우지 않고 0으로 두는 이유: 송신 순번이 남아야 늦게 온 옛 본문이 되살리지 못한다.
    저장된 순번이 이 본문의 순번 이상인 행은 더 새 값이므로 두고, 현재 예산(`ct_pjt_budget`)도 순번이 더 클 때만 0으로 고친다."""
    q = (select(CtCostMonth, CtBudgetAcct).join(CtBudgetAcct, CtBudgetAcct.budget_acct_seq == CtCostMonth.budget_acct_seq)
         .where(CtCostMonth.pjt_seq == p.pjt_seq, CtCostMonth.ym == ym, CtCostMonth.send_no < seq))
    n = 0
    for row, acct in s.execute(q).all():
        if acct.erp_acct_cd in sent:
            continue
        if row.appro_amt or row.cost_amt or row.budget_amt:
            n += 1
        row.appro_amt = row.cost_amt = row.budget_amt = 0
        if confirmed is not None:  # 머리의 확정 여부를 따른다(그 달 전체가 같은 상태다)
            conf = to_bool(confirmed)
            if conf and not row.is_confirmed:
                row.confirmed_at = now
            elif not conf:
                row.confirmed_at = None
            row.is_confirmed = conf
        row.send_no, row.if_request_id, row.received_at = seq, rid, now
        pb = s.scalars(select(CtPjtBudget).where(CtPjtBudget.pjt_seq == p.pjt_seq, CtPjtBudget.budget_acct_seq == acct.budget_acct_seq)).first()
        if pb is not None:
            if seq > pb.src_send_no:
                pb.budget_amt, pb.src_send_no = 0, seq
            touched[(p.pjt_seq, acct.budget_acct_seq)] = pb.pjt_budget_seq
    s.flush()
    return n


def _one(s: Session, r: dict, projects: dict, accts: dict, rid: str, now: datetime, touched: dict) -> dict:
    if not r.get("pjt_no"):
        raise RowError("invalid", "프로젝트번호(pjt_no)가 없습니다.")
    ym = norm_ym(r.get("ym"))
    cd = str(r.get("acct_cd") or "").strip()
    if not cd:
        raise RowError("invalid", "예산과목 키(acct_cd)가 없습니다.")
    send_no = _int(r.get("send_no"), "송신 순번(send_no)")
    budget = _int(r.get("budget_amt"), "예산금액(budget_amt)", default=0)
    degree = norm_degree(r.get("budget_degree"))
    appro = _int(r.get("appro_amt"), "품의 단계 집행액(appro_amt)", default=0)
    cost = _int(r.get("cost_amt"), "원가 단계 집행액(cost_amt)", default=0)
    confirmed = to_bool(r.get("is_confirmed"))
    p = projects[str(r["pjt_no"]).strip()]
    acct = accts.get(cd) or s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == cd)).first()
    row = None
    if acct is not None:
        row = s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq == p.pjt_seq, CtCostMonth.ym == ym,
                                                  CtCostMonth.budget_acct_seq == acct.budget_acct_seq)).first()
    # 3. 순서 검사: 저장된 순번이 더 크면 늦게 도착한 옛 값이다(같은 순번은 다시 보낸 것이라 덮어쓴다)
    if row is not None and row.send_no > send_no:
        return {"stale": True}
    # 2. 예산과목 찾기·덮어쓰기
    name = str(r.get("acct_name") or cd).strip()[:50]
    group_cd = str(r.get("group_cd") or "").strip()[:20] or cd
    group_name = str(r.get("group_name") or group_cd).strip()[:50]
    sort_no = _int(r.get("acct_sort_no"), "과목 순서(acct_sort_no)", default=0)
    if acct is None:
        acct = CtBudgetAcct(erp_acct_cd=cd, acct_name=name, group_cd=group_cd, group_name=group_name, sort_no=sort_no, last_recv_at=now)
        s.add(acct)
        s.flush()
    else:
        acct.acct_name, acct.group_cd, acct.group_name, acct.sort_no, acct.last_recv_at = name, group_cd, group_name, sort_no, now
    accts[cd] = acct
    # 4. 덮어쓰기. 확정 → 잠정은 마감취소이므로 받아들이고 확정 시각을 비운다
    reopened = False
    if row is None:
        row = CtCostMonth(pjt_seq=p.pjt_seq, ym=ym, budget_acct_seq=acct.budget_acct_seq, budget_amt=budget, budget_degree=degree,
                          appro_amt=appro, cost_amt=cost, is_confirmed=confirmed, confirmed_at=now if confirmed else None, send_no=send_no,
                          if_request_id=rid, received_at=now)
        s.add(row)
    else:
        reopened = bool(row.is_confirmed) and not confirmed
        if confirmed and not row.is_confirmed:
            row.confirmed_at = now
        elif not confirmed:
            row.confirmed_at = None
        row.budget_amt, row.budget_degree, row.appro_amt, row.cost_amt = budget, degree, appro, cost
        row.is_confirmed, row.send_no, row.if_request_id, row.received_at = confirmed, send_no, rid, now
    # 5. 현재 예산: 받은 순번이 저장된 순번보다 클 때만 고친다
    pb = s.scalars(select(CtPjtBudget).where(CtPjtBudget.pjt_seq == p.pjt_seq, CtPjtBudget.budget_acct_seq == acct.budget_acct_seq)).first()
    if pb is None:
        pb = CtPjtBudget(pjt_seq=p.pjt_seq, budget_acct_seq=acct.budget_acct_seq, budget_amt=budget, budget_degree=degree, src_send_no=send_no,
                         low_bal_state=STATE_OK)
        s.add(pb)
    elif send_no > pb.src_send_no:
        pb.budget_amt, pb.budget_degree, pb.src_send_no = budget, degree, send_no
    s.flush()
    touched[(p.pjt_seq, acct.budget_acct_seq)] = pb.pjt_budget_seq
    return {"reopened": reopened}


# ---------------------------------------------------------------- 잔액 경고 (7.5절 7, 3.3절)


def balance_state(budget: int, appro_cum: int, cost_cum: int, threshold: float) -> tuple[int, int, float | None]:
    """과목 하나의 `(잔액 상태, 잔액, 잔액 비율)`. 잔액 = 예산 − max(품의 누계, 원가 누계)(7.4절).
    잔액 < 0이면 초과(2), 비율이 문턱 미만이면 문턱 미만(1). 예산이 0이면 비율이 없고, 집행이 있으면 초과, 없으면 정상이다."""
    balance = budget - max(appro_cum, cost_cum)
    rate = None if budget == 0 else balance / budget * 100
    if balance < 0:
        return STATE_OVER, balance, rate
    if rate is not None and rate < threshold:
        return STATE_LOW, balance, rate
    return STATE_OK, balance, rate


def alert_low_balance(s: Session, touched: dict[tuple[int, int], int], projects: dict) -> list[int]:
    """요청이 만진 (프로젝트, 과목)의 `low_bal_state`를 다시 계산하고 나빠졌으면 PM에게 `CT_LOW_BAL`을 넣는다. 좋아지는 쪽은 알리지 않는다.
    알림은 같은 트랜잭션 안에서 넣는다(부르는 쪽이 커밋한다. 업무가 되돌려지면 알림도 생기지 않는다)."""
    if not touched:
        return []
    from ..sy.notify import nt_put
    from ..sy.services import config

    threshold = float(config("CT_LOW_BAL_RATE", 10, session=s))
    by_seq = {p.pjt_seq: p for p in projects.values()}
    made: list[int] = []
    for (pjt_seq, acct_seq), pb_seq in touched.items():
        pb = s.get(CtPjtBudget, pb_seq)
        acct = s.get(CtBudgetAcct, acct_seq)
        sums = s.execute(select(func.coalesce(func.sum(CtCostMonth.appro_amt), 0), func.coalesce(func.sum(CtCostMonth.cost_amt), 0))
                         .where(CtCostMonth.pjt_seq == pjt_seq, CtCostMonth.budget_acct_seq == acct_seq)).one()
        state, balance, rate = balance_state(int(pb.budget_amt), int(sums[0]), int(sums[1]), threshold)
        before, pb.low_bal_state = pb.low_bal_state or STATE_OK, state
        if state <= before:
            continue
        p = by_seq[pjt_seq]
        if p.pm_user_seq is None:
            continue
        made += nt_put("CT_LOW_BAL", [p.pm_user_seq], {"pjt_seq": pjt_seq, "ref_table": "ct_pjt_budget", "ref_seq": pb_seq},
                       {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "acct_name": acct.acct_name,
                        "bal_rate": "-" if rate is None else f"{rate:.1f}", "state_text": STATE_TEXT[state], "bal_amt": f"{balance:,}",
                        "pjt_seq": pjt_seq, "budget_acct_seq": acct_seq},
                       dedup_key=f"CT_LOW_BAL:{pjt_seq}:{acct_seq}:{state}", session=s)
    s.flush()
    return made
