"""05 부적합이 다른 문서에 주는 처리 — MES 05 9.4절 "다른 문서에 주는 처리" 중 `nc`가 소유하는 것. 이 표가 원본이고 개요 7.1절의 05 행은 옮긴 것이다.

02·03·04·05(검사)·06은 `from mes.modules.nc.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).
처리의 본문은 `ncr_services.py`(발행·결정·동의·재작업 연결·재검사·종결), IF-MES-07 부적합 갈래는 `outbound.py`, 출력은 `print_api.py`다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `ncr_seq | ncr_no`처럼 `int | str`이면 `int`는 키, `str`은 부적합번호로 찾는다. 읽는 처리는 **찾지 못하면 예외 없이 `None`**(02 서비스와 같다).
  쓰는 처리(`ncr_create`, `ncr_rework_linked`)는 거절을 `NcReject(code, message, detail)` 예외로 낸다. `NcReject`는 `plant_common.errors.AppError`를
  이어받아 잡지 않아도 화면·POP의 오류 본문 `{code, message, detail}`이 된다(2026-12-10).
- 행 묶음을 돌려주는 처리는 **dict**(목록이면 dict의 list)다. 키 이름은 6절의 컬럼 이름이다. 설계서가 출력의 키 이름을 정하지 않아
  이 파일이 정한 것은 docstring에 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다.
- 부적합의 상태(ERP `6036`)와 세부 진행(`5515`)을 바꾸는 주인은 05(이 모듈) 하나다(개요 4.5절).

## 처리 목록

| 처리 | 부르는 곳 |
|---|---|
| `open_ncr(scope)` | 06 데이터북 점검, 05-03 이동표 확인, 05-09 |
| `ncr_create(ctx, data, act)` | 03 ⑤ [부적합관리]·03-07, 04-14, 05 검사 자동 초안, 06-04, P05-07, 05-10 |
| `ncr_rework_linked(ncr_no, wo_seq)` | 02 IF-MES-08 수신 |
| `ncr_repair_allowed(ncr_seq)` | 04 P04-05 보수 준비 |
| `ncr_get(ncr_seq \\| ncr_no)` | 06 계보, 05 검사(`ncr_state`), 05-10·05-12 |
| `ncr_report_group(ncr_seq)` | 05 `insp_book_items`(06 데이터북의 부적합 보고서 묶음) |
| `ncr_on_inspected(insp_seq)` | 05 검사 확정(재검사 판정 즉시 반영 — 부르지 않아도 `NC.WATCH`가 10분마다 한다) |
| `ncr_on_insp_corrected(insp_seq, who=)` | 05 검사 정정 확정·취소(재검사 기록이 바뀐 부적합 재판정, 발견 검사가 불합격이 아니게 된 초안은 `부적합아님`으로 닫고 발행된 것은 품질책임자 알림) |
| `ncr_open_for_insp(insp_seq)` | 05 검사 취소의 가드(그 검사를 발견 검사로 가진 발행된 미결 부적합 전부) |
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..md.models import MdDefectCause, MdDefectType, MdProc
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .common import NO_WO_MSG, NcReject  # noqa: F401
from .models import NcConsent, NcNcr, NcNcrHist, NcNcrTarget

__all__ = ["NcReject", "open_ncr", "ncr_create", "ncr_rework_linked", "ncr_repair_allowed", "ncr_get", "ncr_report_group",
           "ncr_on_inspected", "ncr_on_insp_corrected", "ncr_open_for_insp"]


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    """ORM 행 → dict(컬럼 이름이 키)."""
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def open_ncr(scope: dict, *, session: Session | None = None) -> list[dict]:
    """미결 부적합 목록(9.4절 `open_ncr(scope)`). 읽기만 한다.

    입력: `scope` = `{plan_seq | wo_seq | unit_no | pjt_no | item_seq | joint_seq}` 중 하나(dict 한 키).
    - `plan_seq`·`wo_seq`: 부적합의 `wo_seq`(결함을 만든 작업지시) **또는 `found_wo_seq`(발견한 작업지시)**가 그 생산계획·작업지시인 것(9.2절 ERP 7.6절 대조:
      발견 검사의 공정도 센다).
    - `unit_no`·`pjt_no`: 부적합 행의 같은 이름 칸. `item_seq`: 결함을 만든 작업지시의 품목. `joint_seq`: `nc_ncr_target.joint_seq`.

    출력(목록의 dict, 발행일 순·같으면 부적합 키 순): `[{ncr_seq, ncr_no, issue_date, status, detail_step, disp_kind, target_text, wo_no, days}]`.
    키는 설계서 그대로다. 값(정함): `status`·`detail_step`·`disp_kind`는 7자리 코드값(`status_name`·`detail_step_name`·`disp_kind_name`을 더한다),
    `wo_no` = 결함을 만든 작업지시의 `erp_wo_no`, `days` = 발행일부터 오늘까지의 달력 일수(`plant_common.clock`).
    상태가 `종결`이 아닌 것만, **초안(번호가 없는 것)은 뺀다.** 범위 키가 없거나 둘 이상이면 `NcReject("bad_scope")`(정함).
    """
    from .ncr_services import open_ncr as impl

    return impl(scope, session=_s(session))


def ncr_create(ctx: dict, data: dict, act: str, *, session: Session | None = None) -> dict:
    """부적합 신고·발행(9.4절 `ncr_create(ctx, data, act)`, 7.11절). POP 창 P05-07과 관리 화면 창이 같은 처리를 부른다.

    입력:
    - `ctx`(설계서 7.11절 그대로): `{channel(`POP`·`관리화면`), wo_seq(발견한 작업지시), result_seq 또는 None, worker_seq, term_seq, user_seq,
      targets: [...], found_insp_seq, src(`QI`·`MT_TAG`·`HT_CHARGE`·`MANUAL`), src_seq}`. 더한 키(정함): `who`(권한 판정에 쓸 사람 — 관리 화면 `ctx.user`.
      없으면 `worker_seq`, 둘 다 없으면 시스템), `actor`(05 `Actor`).
      `targets[]`의 원소 모양(정함, `nc_ncr_target`의 컬럼 이름): `{target_kind(5516 코드값 또는 이름), joint_seq | piece_seq | tag_seq | prod_lot_seq |
      item_seq | charge_seq 중 하나(또는 `target_no` 번호), target_no, defect_rev(이음의 결함 차수, 없으면 이음의 지금 차수), qty}`. 04 패널의 `stamps[]` 등 다른 키는 무시한다.
    - `data`(정함, `nc_ncr`의 컬럼 이름): `{defect_type_seq★(또는 defect_type_cd), defect_cause_seq, content★, found_via★(5517 코드값·이름. 발견 검사가 있으면
      기본 `검사`), proposed_disp(ERP 6035), lot_no, qty, scrap_note, wo_seq(결함을 만든 작업지시를 사람이 고를 때), attach_group_seq 또는 files[{name, data_b64}]}`.
    - `act`: `초안` 또는 `발행`.

    출력(dict): `{ncr_seq, ncr_no, status, detail_step, status_name, detail_step_name, target_text, existing}`. 초안이면 `ncr_no` = None, `status` = None,
    `detail_step` = `초안`(코드값). 발행이면 `ncr_no` = `next_no('NC_NCR', 발행일)`, `status` = `발행`, `detail_step` = `결정대기`. `existing` = 같은 발견 검사·
    같은 대상의 미결 부적합을 돌려줬는지(자동 초안 뒤 POP [발행]은 그 초안을 발행한다).
    **거절은 `NcReject(code)` 예외**다(코드는 `NcReject`의 docstring). 검사 불합격의 자동 초안(`src` = `QI`, `초안`)은 기능 권한을 보지 않는다.
    부적합 번호를 맥락의 원천에 남기는 것은 부른 쪽의 일이다(7.11절 순서 9). 저장·번호·이력·IF-MES-07·알림은 부른 쪽 트랜잭션 안에서 하고 커밋하지 않는다.
    """
    from .ncr_services import ncr_create as impl

    return impl(ctx, data, act, session=_s(session))


def ncr_rework_linked(ncr_no: str, wo_seq: int, *, session: Session | None = None) -> dict:
    """ERP 재작업지시를 부적합에 연결(9.4절 `ncr_rework_linked(ncr_no, wo_seq)`, 7.13절).

    출력(dict): `{ncr_seq}` + (정함) `repair: [{joint_no, repair_seq, repair_rev, over_limit}]`, `warnings[]`. **오류는 `NcReject` 예외**: `not_found`,
    `bad_state`(상태·처리유형·세부 진행이 맞지 않거나 재작업지시의 작업구분·원작업지시가 맞지 않거나 04가 거절함. 04의 거절 코드는 `detail["04_code"]`).
    02의 IF-MES-08 수신 트랜잭션 안에서 불리고 **커밋하지 않는다**. 02는 예외를 받으면 422 `ncr_state`로 답하고 전체를 되돌린다.
    하는 일: 이음 대상마다 04 `joint_start_repair`, 대상 행에 `rework_wo_seq`·`repair_seq`, 부적합의 `rework_wo_seq`와 세부 진행 `보수대기`, 이력(재작업지시연결),
    ITP의 `보수(발생 시)` 실행 행(공인검사원 동의가 있으면 H 행은 바로 `완료`). ERP 상태는 `처리중` 그대로라 IF-MES-07을 쌓지 않는다.
    """
    from .ncr_services import ncr_rework_linked as impl

    return impl(ncr_no, wo_seq, session=_s(session))


def ncr_repair_allowed(ncr_seq: int, *, session: Session | None = None) -> dict:
    """보수를 시작해도 되는지(9.4절, 7.13절). 읽기만 하고 거절하지 않는다.

    출력(dict, 키는 설계서 그대로): `{ok, message, ncr_no, defect_text, disposition, consent_required, consent_at}`.
    `ok` 조건(모두 만족): 상태 `처리중`·처리유형 `보수`·`재작업`·세부 진행 `보수대기`·`보수중` / 공인검사원 회부가 필요하면(`nc.ai_consent_kinds`) 지금 처리유형·차수의
    그 응답이 `동의`·`조건부동의` / 발주처 동의가 필요하면(`nc.owner_approval_kinds`, ITP 보수 활동의 발주처 포인트) 그 응답도 동의.
    거짓이면 `message`에 빠진 것(예 "공인검사원 동의 대기 — NCR-2027-0031"). 부적합이 없으면 `ok` 거짓, `message` = "부적합 없음".
    """
    from .ncr_services import ncr_repair_allowed as impl

    return impl(ncr_seq, session=_s(session))


def ncr_report_group(ncr_seq: int, *, session: Session | None = None) -> int | None:
    """부적합 보고서(05-12) PDF의 출력 묶음(01 첨부, 출처 `시스템생성`, 등급 = 부적합 등급). 마지막 통지 순번과 종결 여부가 같으면 다시 만들지 않는다.
    초안(번호 없음)·없는 부적합이면 None. 06 데이터북 조립이 05 `insp_book_items`를 거쳐 부른다(5.20절)."""
    from .print_api import report_group

    return report_group(ncr_seq, session=_s(session))


def ncr_on_inspected(insp_seq: int, *, session: Session | None = None) -> list[dict]:
    """검사 확정(재검사) → 부적합(7.14절 "재검사"): `[{ncr_seq, ncr_no, result(close_ready·retest_fail·None)}]`. `NC.WATCH`도 같은 판정을 한다."""
    from .ncr_services import ncr_on_inspected as impl

    return impl(insp_seq, session=_s(session))


def ncr_on_insp_corrected(insp_seq: int, *, session: Session | None = None, who: Any = None) -> list[dict]:
    """검사 정정 확정·취소가 부른다(7.14절). `who` = 정정·취소한 사람(05 `Actor`, 이력의 행위자).
    (1) 이 검사를 재검사로 걸어 둔 재검사대기·종결대기 부적합을 다시 판정한다. (2) 이 검사를 발견 검사로 가진 미결 부적합이 불합격이 아니게 되면 — **초안**은
    `부적합아님`으로 자동 종결, **발행된 것**은 자동으로 닫지 않고 이력·품질책임자 알림(`review`)으로 [종결(부적합아님)]을 누르게 한다.
    반환 `[{ncr_seq, ncr_no, result(closed·review·retest_reopened·retest_fail …), message}]`."""
    from .ncr_services import ncr_on_insp_corrected as impl

    return impl(insp_seq, session=_s(session), who=who)


def ncr_open_for_insp(insp_seq: int, *, session: Session | None = None) -> list[dict]:
    """이 검사를 **발견 검사**로 가진 발행된(번호 있음) 미결(종결 아님) 부적합 전부 `[{ncr_seq, ncr_no, status_name, detail_step_name}]` — 05 검사 취소의
    가드(`ncr_open`)가 본다(검사 기록의 `ncr_seq` 하나만이 아니다)."""
    s = _s(session)
    closed = _sy.code("5515", "종결", session=s)
    return [{"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "status_name": _name(n.status, s), "detail_step_name": _name(n.detail_step, s)}
            for n in s.scalars(select(NcNcr).where(NcNcr.found_insp_seq == insp_seq, NcNcr.ncr_no.is_not(None), NcNcr.detail_step != closed)
                               .order_by(NcNcr.ncr_seq))]


def ncr_get(ncr_seq: int | str, *, session: Session | None = None) -> dict | None:
    """부적합 하나(9.4절 `ncr_get(ncr_seq | ncr_no)`). `int` = `ncr_seq`, `str` = 부적합번호(`ncr_no`). 없으면 None. 초안(번호 없음)은 키로만 찾는다.

    출력: "머리 + 대상 + 동의 + 이력 + 첨부". dict의 키(정함):

    - 머리: `nc_ncr`의 모든 컬럼 + 이름 키 `status_name`, `detail_step_name`, `found_via_name`, `proposed_disp_name`, `disp_kind_name`, `close_kind_name`,
      `defect_type_cd`, `defect_type_name`, `defect_cause_cd`, `defect_cause_name`, `wo_no`(결함을 만든 작업지시번호), `found_wo_no`, `rework_wo_no`,
      `found_insp_no`, `proc_cd`, `proc_name`, `plan_seq`, `open`(발행됐고 종결이 아님), `disp_confirmed`(IF-MES-07에 싣는 값).
    - `targets`: `[{nc_ncr_target 컬럼, target_kind_name, retest_judge_name, retest_insp_no, repair_rev(04 보수 차수), repair_status_name}]`(`serl` 순)
    - `consents`: `[{nc_consent 컬럼, kind_name, answer_name, disp_kind_name, ask_method_name, witness_name}]`(`consent_seq` 순)
    - `hist`: `[{nc_ncr_hist 컬럼, event_name}]`(`hist_seq` 순)
    - `attach_group_seq`: 첨부 묶음 키(머리의 같은 이름 칸). 파일 목록은 01 `attach_list`로 읽는다.
    """
    s = _s(session)
    if _none_key(ncr_seq):
        return None
    if isinstance(ncr_seq, int):
        n = s.get(NcNcr, ncr_seq)
    else:
        n = s.scalars(select(NcNcr).where(NcNcr.ncr_no == ncr_seq)).first()
    if n is None:
        return None
    from ..qi.models import QiInsp, QiWitness
    from ..wd.models import WdRepair
    from .outbound import disp_confirmed

    out = _row(n)
    proc = s.get(MdProc, n.proc_seq)
    wo_rows = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(
        WoWorkorder.wo_seq.in_([x for x in (n.wo_seq, n.found_wo_seq, n.rework_wo_seq) if x])))}
    wos = {k: w.erp_wo_no for k, w in wo_rows.items()}
    dt, dc = s.get(MdDefectType, n.defect_type_seq), (s.get(MdDefectCause, n.defect_cause_seq) if n.defect_cause_seq else None)
    fi = s.get(QiInsp, n.found_insp_seq) if n.found_insp_seq else None
    st = _name(n.status, s)
    out.update(
        status_name=st, detail_step_name=_name(n.detail_step, s), found_via_name=_name(n.found_via, s),
        proposed_disp_name=_name(n.proposed_disp, s), disp_kind_name=_name(n.disp_kind, s), close_kind_name=_name(n.close_kind, s),
        defect_type_cd=dt.defect_type_cd if dt else None, defect_type_name=dt.defect_type_name if dt else None,
        defect_cause_cd=dc.defect_cause_cd if dc else None, defect_cause_name=dc.defect_cause_name if dc else None,
        wo_no=wos.get(n.wo_seq), found_wo_no=wos.get(n.found_wo_seq), rework_wo_no=wos.get(n.rework_wo_seq), found_insp_no=fi.insp_no if fi else None,
        proc_cd=proc.proc_cd if proc else None, proc_name=proc.proc_name if proc else None,
        plan_seq=wo_rows[n.wo_seq].plan_seq if n.wo_seq in wo_rows else None, open=bool(n.ncr_no) and st not in (None, "종결"),
        disp_confirmed=disp_confirmed(n, s),
    )
    targets = []
    for t in s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq).order_by(NcNcrTarget.serl)):
        r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
        ri = s.get(QiInsp, t.retest_insp_seq) if t.retest_insp_seq else None
        targets.append({**_row(t), "target_kind_name": _name(t.target_kind, s), "retest_judge_name": _name(t.retest_judge, s),
                        "retest_insp_no": ri.insp_no if ri else None, "repair_rev": r.repair_rev if r else None,
                        "repair_status_name": _name(r.status, s) if r else None})
    out["targets"] = targets
    out["consents"] = []
    for c in s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq).order_by(NcConsent.consent_seq)):
        w = s.get(QiWitness, c.witness_seq)
        out["consents"].append({**_row(c), "kind_name": _name(c.kind, s), "answer_name": _name(c.answer, s), "disp_kind_name": _name(c.disp_kind, s),
                                "ask_method_name": _name(c.ask_method, s), "witness_name": w.witness_name if w else None})
    out["hist"] = [{**_row(h), "event_name": _name(h.event, s)}
                   for h in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq))]
    return out


def _none_key(key: Any) -> bool:
    return key is None or isinstance(key, bool)
