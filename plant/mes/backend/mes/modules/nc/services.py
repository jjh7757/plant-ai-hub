"""05 부적합이 다른 문서에 주는 처리 — MES 05 9.4절 "다른 문서에 주는 처리" 중 `nc`가 소유하는 것. 이 표가 원본이고 개요 7.1절의 05 행은 옮긴 것이다.

02·03·04·06은 `from mes.modules.nc.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `ncr_seq | ncr_no`처럼 `int | str`이면 `int`는 키, `str`은 부적합번호로 찾는다. **찾지 못하면 예외 없이 `None`**(02 서비스와 같다).
  쓰는 처리(`ncr_create`, `ncr_rework_linked`)는 거절을 `NcReject(code, message)` 예외로 낸다.
- 행 묶음을 돌려주는 처리는 **dict**(목록이면 dict의 list)다. 키 이름은 6절의 컬럼 이름이다. 설계서가 출력의 키 이름을 정하지 않아
  이 파일이 정한 것은 docstring에 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다.
- 부적합의 상태(ERP `6036`)와 세부 진행(`5515`)을 바꾸는 주인은 05(이 모듈) 하나다(개요 4.5절).

## 상태

| 처리 | 상태 |
|---|---|
| `ncr_get` | 구현함(읽기만) |
| `open_ncr`, `ncr_create`, `ncr_rework_linked`, `ncr_repair_allowed` | 서명만(`NotImplementedError`). 뒤 에이전트가 구현하며 이 파일의 테스트를 바꾼다 |

## 05가 부르는 다른 문서의 처리(9.5절, 구현할 때 이 모듈에서 부른다)

01 `mes.core`(`has_func`, `next_no('NC_NCR')`, `nt_put`, `if_enqueue`, `if_next_seq`, `attach_put`, `group_members`, `crew_leader`, …), 02
`mes.modules.wo.services`(`wo_get`, `wo_rework_of`), 03 `mes.modules.mt.services`(`mt_piece_get`, `mt_tag_get`, `prod_lot_of`), 04
`mes.modules.wd.services`(`joint_get`, `joint_start_repair`, `joint_cancel_repair`), 06 `book_of_unit`(재개 경고).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..md.models import MdDefectCause, MdDefectType, MdProc
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .models import NcConsent, NcNcr, NcNcrHist, NcNcrTarget

__all__ = ["NcReject", "open_ncr", "ncr_create", "ncr_rework_linked", "ncr_repair_allowed", "ncr_get"]


class NcReject(Exception):
    """부적합 처리의 거절. `code` = 거절 코드, `message` = 사람이 읽을 문장, `detail` = 덧붙는 값. (정함)

    `ncr_rework_linked`의 코드(설계서 7.13절): `not_found`, `bad_state`(`detail["04_code"]`에 04의 거절 코드 `void_joint`·`repair_open`·`wo_mismatch`).
    `ncr_create`의 코드(7.11절 순서에서 정함): `no_permission`(1), `no_target`(2), `bad_target`(2, 무효 이음 등), `split_by_wo`(3, 대상의 작업지시가
    달라 나눠 발행), `missing_field`(5, 불량유형·내용·발견경로), `bad_act`(`act`가 `초안`·`발행`이 아님).
    """

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    """ORM 행 → dict(컬럼 이름이 키)."""
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


# ================================================================ 서명만 (뒤 에이전트가 구현)


def open_ncr(scope: dict, *, session: Session | None = None) -> list[dict]:
    """미결 부적합 목록(9.4절 `open_ncr(scope)`). 읽기만 한다.

    입력: `scope` = `{plan_seq | wo_seq | unit_no | pjt_no | item_seq | joint_seq}` 중 하나(dict 한 키).
    - `plan_seq`·`wo_seq`: 부적합의 `wo_seq`(결함을 만든 작업지시)가 그 생산계획·작업지시인 것(`found_wo_seq`도 같은 방법으로 센다, 7.11절 순서 4).
    - `unit_no`·`pjt_no`: 부적합 행의 같은 이름 칸. `item_seq`: 결함을 만든 작업지시의 품목. `joint_seq`: `nc_ncr_target.joint_seq`.

    출력(목록의 dict, 발행일 순·같으면 부적합 키 순): `[{ncr_seq, ncr_no, issue_date, status, detail_step, disp_kind, target_text, wo_no, days}]`.
    키는 설계서 그대로다. 값(정함): `status`·`detail_step`·`disp_kind`는 7자리 코드값(`status_name`·`detail_step_name`·`disp_kind_name`을 더한다),
    `wo_no` = 결함을 만든 작업지시의 `erp_wo_no`, `days` = 발행일부터 오늘까지의 달력 일수(`plant_common.clock`).
    상태가 `종결`이 아닌 것만, **초안(번호가 없는 것)은 뺀다.** 범위 키가 없거나 둘 이상이면 `NcReject("bad_scope")`(정함).

    부르는 문서: 06 데이터북 점검·현황(06 7.11·7.17절, `open_ncr({unit_no})`가 0건이어야 한다), 05-03 이동표 확인(`open_ncr({plan_seq})`),
    05-09 미결 부적합 수. 근거: 05 9.4절, 7.17절.
    """
    raise NotImplementedError("05 open_ncr: 아직 구현 전")


def ncr_create(ctx: dict, data: dict, act: str, *, session: Session | None = None) -> dict:
    """부적합 신고·발행(9.4절 `ncr_create(ctx, data, act)`, 7.11절). POP 창 P05-07과 관리 화면 창이 같은 처리를 부른다.

    입력:
    - `ctx`(설계서 7.11절 그대로): `{channel(`POP`·`관리화면`), wo_seq(발견한 작업지시), result_seq 또는 None, worker_seq, term_seq, user_seq,
      targets: [...], found_insp_seq, src(`QI`·`MT_TAG`·`HT_CHARGE`·`MANUAL`), src_seq}`.
      `targets[]`의 원소 모양(정함, `nc_ncr_target`의 컬럼 이름): `{target_kind(5516 코드값 또는 이름), joint_seq | piece_seq | tag_seq | prod_lot_seq |
      item_seq | charge_seq 중 하나, target_no, defect_rev(이음의 결함 차수, 없으면 None), qty}`.
    - `data`(정함, `nc_ncr`의 컬럼 이름): `{defect_type_seq★, defect_cause_seq, content★, found_via★(5517), proposed_disp(ERP 6035), lot_no, qty, scrap_note}`.
      ★는 필수(7.11절 순서 5).
    - `act`: `초안` 또는 `발행`.

    출력(dict): `{ncr_seq, ncr_no, status, detail_step}`. 초안이면 `ncr_no` = None, `status` = None(ERP에 보내지 않는 상태), `detail_step` = `초안`(코드값).
    발행이면 `ncr_no` = `next_no('NC_NCR', 발행일)`, `status` = `발행`, `detail_step` = `결정대기`. 상태 코드는 7자리 코드값이다.
    **거절은 `NcReject(code)` 예외**다(코드는 `NcReject`의 docstring). 부적합 번호를 맥락의 원천(03 식별표, 04 차지)에 남기는 것은 부른 쪽의 일이다(7.11절 순서 9).
    저장·번호·이력·IF-MES-07 쌓기·알림은 부른 쪽 트랜잭션 안에서 하고 커밋하지 않는다.

    부르는 문서: 03 ⑤ [부적합관리](⑥ 패널 `selection`의 대상·검사번호), 03-07 [부적합관리](관리 화면 창, src `MT_TAG`), 04-14 차지 불합격(src `HT_CHARGE`),
    06-04 추적조사 [부적합 발행]. 근거: 05 7.11절, 9.4절.
    """
    raise NotImplementedError("05 ncr_create: 아직 구현 전")


def ncr_rework_linked(ncr_no: str, wo_seq: int, *, session: Session | None = None) -> dict:
    """ERP 재작업지시를 부적합에 연결(9.4절 `ncr_rework_linked(ncr_no, wo_seq)`, 7.13절).

    입력: `ncr_no` = 부적합번호, `wo_seq` = 02가 방금 만든 재작업지시의 작업지시 키.
    출력(dict): `{ncr_seq}`(키는 설계서 그대로). **오류는 `NcReject` 예외**: `not_found`(부적합이 없음), `bad_state`(상태·처리유형·세부 진행이 맞지 않거나
    재작업지시의 작업구분·원작업지시가 맞지 않거나 04가 거절함. 04의 거절 코드는 `detail["04_code"]`에 담는다).
    02의 IF-MES-08 수신 트랜잭션 안에서 불리고 **커밋하지 않는다**. 02는 예외를 받으면 422 `ncr_state`로 답하고 전체를 되돌린다.

    하는 일(7.13절 순서): 이음 대상마다 04 `joint_start_repair(joint_seq, ncr_seq, ncr_no, wo_seq)`, 대상 행에 `rework_wo_seq`·`repair_seq`·`defect_rev`,
    부적합의 `rework_wo_seq`와 세부 진행 `보수대기`, `nc_ncr_hist`(재작업지시연결), 생산계획 ITP의 `보수(발생 시)` 활동 실행 행(공인검사원 동의가
    이미 `동의`면 H 행은 바로 `완료`). ERP 상태는 `처리중` 그대로라 IF-MES-07을 쌓지 않는다.

    부르는 문서: 02 IF-MES-08 수신(02 7.4절). 근거: 05 7.13절, 9.4절.
    """
    raise NotImplementedError("05 ncr_rework_linked: 아직 구현 전")


def ncr_repair_allowed(ncr_seq: int, *, session: Session | None = None) -> dict:
    """보수를 시작해도 되는지(9.4절 `ncr_repair_allowed(ncr_seq)`, 7.13절). 읽기만 하고 거절하지 않는다.

    출력(dict, 키는 설계서 그대로): `{ok, message, ncr_no, defect_text, disposition, consent_required, consent_at}`.
    값(정함): `ok` = bool. `defect_text` = 불량유형 이름 + 지시 위치·크기(발견 검사의 이음 판독 값 `ind_location`·`ind_size_mm`).
    `disposition` = 처리유형 이름(`disp_kind`의 이름, 결정 전이면 None). `consent_required` = 회부·동의가 필요한 처리유형이면 참
    (`nc.ai_consent_kinds`·`nc.owner_approval_kinds`). `consent_at` = 마지막 동의 일시(없으면 None).
    `ok` 조건(모두 만족, 7.13절 표): 상태 `처리중`·처리유형 `보수`·`재작업`·세부 진행 `보수대기`·`보수중` / 공인검사원 회부가 필요하면 그 동의가
    `동의`·`조건부동의` / 발주처 동의가 필요하면 그 응답도 동의. 거짓이면 `message`에 빠진 것을 적는다(예 "공인검사원 동의 대기 — NCR-2027-0031").
    부적합이 없으면 `ok` = 거짓, `message` = "부적합 없음"(정함).

    부르는 문서: 04 P04-05 보수 준비(04 7.11절). 근거: 05 7.13절, 9.4절.
    """
    raise NotImplementedError("05 ncr_repair_allowed: 아직 구현 전")


# ================================================================ 조회 (구현함)


def ncr_get(ncr_seq: int | str, *, session: Session | None = None) -> dict | None:
    """부적합 하나(9.4절 `ncr_get(ncr_seq | ncr_no)`). `int` = `ncr_seq`, `str` = 부적합번호(`ncr_no`). 없으면 None. 초안(번호 없음)은 키로만 찾는다.

    출력: "머리 + 대상 + 동의 + 이력 + 첨부". dict의 키(정함):

    - 머리: `nc_ncr`의 모든 컬럼(`ncr_seq`, `ncr_no`, `plant_seq`, `status`, `detail_step`, `issue_date`, `issued_by`, `drafted_by`, `drafted_at`, `wo_seq`,
      `proc_seq`, `found_wo_seq`, `found_insp_seq`, `found_via`, `target_text`, `content`, `defect_type_seq`, `defect_cause_seq`, `proposed_disp`,
      `disp_kind`, `disp_basis`, `decided_by`, `decided_at`, `repair_rev`, `lot_no`, `qty`, `rework_wo_seq`, `scrap_note`, `close_kind`, `closed_date`,
      `closed_by`, `pjt_no`, `unit_no`, `sec_grade`, `data_origin`, `attach_group_seq` …)
      + 이름 키 `status_name`, `detail_step_name`, `found_via_name`, `proposed_disp_name`, `disp_kind_name`, `close_kind_name`, `defect_type_name`,
      `defect_cause_name`, `wo_no`(결함을 만든 작업지시번호), `found_wo_no`, `rework_wo_no`, `proc_cd`, `proc_name`.
    - `targets`: `[{`nc_ncr_target`의 컬럼(`serl`, `target_kind`, `joint_seq`, `piece_seq`, `tag_seq`, `prod_lot_seq`, `item_seq`, `charge_seq`, `target_no`,
      `defect_rev`, `qty`, `rework_wo_seq`, `repair_seq`, `retest_insp_seq`, `retest_judge`), target_kind_name, retest_judge_name}]`(`serl` 순)
    - `consents`: `[{`nc_consent`의 컬럼, kind_name, answer_name, disp_kind_name, ask_method_name}]`(`consent_seq` 순)
    - `hist`: `[{`nc_ncr_hist`의 컬럼, event_name}]`(`hist_seq` 순)
    - `attach_group_seq`: 첨부 묶음 키(머리의 같은 이름 칸). 파일 목록은 01 `attach_list`로 읽는다.

    부르는 문서: 06 계보 색인(06 7.1절), 05-10·05-12. 근거: 05 9.4절, 6.6절.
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
    out = _row(n)
    proc = s.get(MdProc, n.proc_seq)
    wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(
        WoWorkorder.wo_seq.in_([x for x in (n.wo_seq, n.found_wo_seq, n.rework_wo_seq) if x])))}
    dt, dc = s.get(MdDefectType, n.defect_type_seq), (s.get(MdDefectCause, n.defect_cause_seq) if n.defect_cause_seq else None)
    out.update(
        status_name=_name(n.status, s), detail_step_name=_name(n.detail_step, s), found_via_name=_name(n.found_via, s),
        proposed_disp_name=_name(n.proposed_disp, s), disp_kind_name=_name(n.disp_kind, s), close_kind_name=_name(n.close_kind, s),
        defect_type_name=dt.defect_type_name if dt else None, defect_cause_name=dc.defect_cause_name if dc else None,
        wo_no=wos.get(n.wo_seq), found_wo_no=wos.get(n.found_wo_seq), rework_wo_no=wos.get(n.rework_wo_seq),
        proc_cd=proc.proc_cd if proc else None, proc_name=proc.proc_name if proc else None,
    )
    out["targets"] = [{**_row(t), "target_kind_name": _name(t.target_kind, s), "retest_judge_name": _name(t.retest_judge, s)}
                      for t in s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq).order_by(NcNcrTarget.serl))]
    out["consents"] = [{**_row(c), "kind_name": _name(c.kind, s), "answer_name": _name(c.answer, s),
                        "disp_kind_name": _name(c.disp_kind, s), "ask_method_name": _name(c.ask_method, s)}
                       for c in s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq).order_by(NcConsent.consent_seq))]
    out["hist"] = [{**_row(h), "event_name": _name(h.event, s)}
                   for h in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq))]
    return out


def _none_key(key: Any) -> bool:
    return key is None or isinstance(key, bool)
