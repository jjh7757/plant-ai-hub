"""05 검사가 다른 문서에 주는 처리 — MES 05 9.4절 "다른 문서에 주는 처리" 중 `qi`가 소유하는 것. 이 표가 원본이고 개요 7.1절의 05 행은 옮긴 것이다.

02·03·04·06은 `from mes.modules.qi.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).
부적합(`nc`)과 계측기(`cl`)의 처리는 각자의 `services.py`에 있다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `insp_seq | insp_no`처럼 `int | str`이면 `int`는 키, `str`은 번호로 찾는다. **찾지 못하면 예외 없이 `None`**(02 서비스와 같다).
- 행 묶음을 돌려주는 처리는 **dict**(목록이면 dict의 list)다. 키 이름은 6절의 컬럼 이름이다. 설계서가 출력의 키 이름을 정하지 않아
  이 파일이 정한 것은 docstring에 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다(`status` + `status_name`).
- 거절은 `QiReject(code, message)` 예외로 낸다(뒤 에이전트가 거절이 필요한 처리에 쓴다). 9.4절의 처리 가운데 `qi`의 것은 모두
  읽기 처리라 거절하지 않는다. 판정 처리(`hold_check`)는 거절하지 않고 `{waiting, …}`를 돌려준다.
- 읽기만 하는 처리는 대상 행에 등급으로 거르지 않는다(8.3절: 행은 등급으로 거르지 않는다. 첨부는 `attach_get`이 막는다).

## 상태

| 처리 | 상태 |
|---|---|
| `insp_get`, `trv_get` | 구현함(읽기만). `trv_get`의 `missing`에 이동표 서명 칸을 더함(2026-12-09, `trv_services`) |
| `hold_check`, `insp_points` | 구현함(2026-12-09, 본문은 `point_services.hold_check_impl`·`insp_points_impl`) |
| `insp_book_items` | 구현함(2026-12-09, 검사 기록 에이전트 — 본문은 `report_services.book_items_impl`) |
| `@pop_panel('QI_POINT')` | `qi/pop/point.py`가 등록(2026-12-09). `QI_NDE`·`QI_HYDRO`는 `qi/pop/nde.py`·`hydro.py`(본문 `nde_panel`·`hydro_panel`) |
| 검사 기록(작성·확정·정정·취소, 비파괴·수압, 입회확인 훅) | `insp_services`·`nde_services`·`hydro_services`, IF-MES-07(검사) `outbound` (2026-12-09) |

## 검사 기록·부적합 에이전트가 부르는 자리 (2026-12-09, 계획·흐름 구현)

| 처리 | 위치 | 하는 일 |
|---|---|---|
| `point_complete(*, run_seq | act_seq·insp_party·wo_seq, insp_seq, done_at, basis)` | `point_services` | 검사 기록 확정 → 포인트 실행 `완료`, 요청 갱신 |
| `point_uncomplete(insp_seq)` | `point_services` | 검사 기록 취소 → 그 기록이 완료시킨 행 되돌림 |
| `point_add_rework(plan_seq, wo_seq, consent_at=, consent_basis=)` | `point_services` | `ncr_rework_linked` 7.13절 7 |
| `req_mark_inspecting(req_seq)` | `request_services` | 첫 기록 작성 → 요청 `검사중` |
| `register_witness_confirm(fn)` | `request_services` | 입회확인 검사 기록(05-05·P05-08)을 만드는 훅 |
| `register_daily_step(order, name, fn)` | `jobs/daily.py` | `QI.DAILY`의 단계 더하기(부적합 결정 기한 등) |
| `trv_reopen_for_insp(insp_seq)` | `trv_services` | 정정 확정 → 확인한 이동표 풀기(`QI-TRV-REOPEN`) |

## 05가 부르는 다른 문서의 처리(9.5절, 구현할 때 이 모듈에서 부른다)

01 `mes.core`(`has_func`, `data_scope`, `next_no`, `code`, `env`, `nt_put`, `if_enqueue`, `attach_put`, …), 02 `mes.modules.wo.services`
(`wo_get`, `wo_plan_get`, `wo_siblings`, `wo_rework_of`), 03 `mes.modules.pp.services`(`pp_open_result`, `pp_result_get`, `pp_results_of_wo`)
·`mes.modules.mt.services`(`mt_tag_get`, `mt_piece_get`, `prod_lot_of`), 04 `mes.modules.wd.services`·`ht.services`(`joint_nde_targets`,
`joint_set_inspected`, `joint_start_repair`, `joint_cancel_repair`, `joint_get`), 06 `book_of_unit`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..md.models import MdDefectType, MdInspItem, MdProc, MdWorker
from ..sy import services as _sy
from ..wo.models import WoPlan, WoWorkorder
from .models import (
    QiInsp, QiInspGauge, QiInspItem, QiItp, QiItpAct, QiItpPointRun, QiHydro, QiHydroStep, QiNde, QiNdeJoint, QiTrv,
)

__all__ = ["QiReject", "hold_check", "insp_points", "insp_get", "insp_book_items", "trv_get"]


class QiReject(Exception):
    """검사 처리의 거절. `code` = 거절 코드, `message` = 사람이 읽을 문장, `detail` = 덧붙는 값. (정함)"""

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


def hold_check(wo_seq: int, *, session: Session | None = None) -> dict:
    """작업지시를 막는 H 포인트 판정(9.4절 `hold_check(wo_seq)`, 7.2절). 읽기만 하고 거절하지 않는다.

    출력(dict): `{waiting: bool, points: [{run_seq, act_no, act_name, point_kind, insp_party, proc_cd, wo_no, status, req_no, req_at}], message: str}`.
    키는 설계서 그대로다. 값(정함): `act_no` = `qi_itp_act.sort_no`, `point_kind`·`insp_party`·`status`는 7자리 코드값(이름이 필요하면
    `point_kind_name`·`insp_party_name`·`status_name`을 더한다), `wo_no` = 막는 작업지시가 아니라 **포인트가 걸린 작업지시**의 `erp_wo_no`,
    `req_no`·`req_at` = 그 실행 행의 검사 요청번호와 요청 일시(없으면 None).

    판정 순서(7.2절):
    1. 작업지시의 생산계획에 ITP가 없거나 확정 전이면 `waiting` = 참, `points` = [], `message` = "ITP 미확정 {ITP번호 또는 '없음'}".
    2. `block_wo_seq` = 이 작업지시이고, 포인트구분 `H`이며, 진행이 `완료`·`면제`가 아닌 `qi_itp_point_run`(주체는 가리지 않는다)을 모은다.
    3. 모은 행이 있으면 `waiting` = 참, `message` = "H 포인트 대기: {활동 이름}({주체})" 첫 줄 + "외 n건".
    4. 작업지시가 재작업지시면 `보수(발생 시)` 활동의 실행 행(7.13절)을 같은 방법으로 본다. 공인검사원 동의가 기록되면 그 행은 `완료`다.
    5. 막는 것이 없으면 `waiting` = 거짓, `points` = [], `message` = "".

    구현(2026-12-09): "확정 전"은 **확정된 Rev가 한 번도 없음**이다 — 확정 뒤 개정 중(개정중·검토 …)이면 앞 Rev가 유효하므로 막지 않는다(7.1절).
    실행 행이 아직 없는 작업지시(확정 뒤에 받은 다음 공정·재작업지시)는 있어야 할 행을 `미도래`로 보고 판정한다(`point_services` 머리말).
    더 주는 키: `itp_no`, 각 점의 `point_kind_name`·`insp_party_name`·`status_name`·`wo_seq`(행이 아직 없으면 `run_seq` = None).

    작업지시가 없으면 `QiReject("not_found")`를 낸다(정함 — 02 `wo_can_start`가 작업지시를 먼저 찾아 부르므로 일어나지 않는다).
    부르는 문서: 02 `wo_can_start`(순서 7)·02-02·02-03(02 7.9절), 03 POP ⑤ 비고, 06 품질검사 현황(06-13). 근거: 05 7.2절, 8.4절.
    """
    from .point_services import hold_check_impl

    return hold_check_impl(wo_seq, _s(session))


def insp_points(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """작업지시의 ITP 활동과 포인트(9.4절 `insp_points(wo_seq)`). 읽기만 한다.

    출력(목록의 dict, 활동 순서 `sort_no`대로): `{act_seq, sort_no, act_name, act_kind, insp_item_cd, block_target, points: [{insp_party, point_kind, status, insp_no}]}`.
    키는 설계서 그대로다. 값(정함): `act_kind`·`block_target`·`insp_party`·`point_kind`·`status`는 7자리 코드값(이름은 `…_name` 키를 더한다),
    `insp_item_cd` = 01 `md_insp_item.insp_item_cd`(검사항목이 없으면 None), `insp_no` = 그 실행 행을 완료시킨 검사 기록의 번호(없으면 None).
    무효(`is_void`)인 활동은 뺀다.

    "그 작업지시의 활동과, 앞·뒤 작업지시의 막는 H(표시용)": 그 작업지시의 공정에 매인 활동과 공정에 매지 않은 활동 외에, 같은 생산계획의
    앞·뒤 작업지시가 이 작업지시를 막는 H 포인트(`block_wo_seq` = 이 작업지시, 다른 작업지시의 활동)를 표시용으로 더한다. 더한 활동에는
    `shown_for`(`"before"`·`"after"`, 정함) 키를 달아 구분한다.
    ITP가 없거나 유효하지 않으면(확정된 Rev가 없음) 빈 목록(5.1절 규칙 ②).
    더 주는 키(2026-12-09): 활동 `act_kind_name`·`block_target_name`·`insp_item_seq`·`insp_item_name`·`std_ref`·`accept_text`·`hydro_factor`·`hold_min`,
    점 `insp_party_name`·`point_kind_name`·`status_name`·`run_seq`·`wo_seq`·`block_wo_seq`·`req_no`·`done_at`·`waive_reason`, 표시용 활동의 `wo_no`.
    원작업지시에서는 `보수(발생 시)` 활동을 `rework_only` = 참(점의 `status` None)으로 더 보인다(재작업지시에서 실행, 5.1절 그림).

    부르는 문서: 03 ⑦ 품질검사 패널(`QI_POINT`, 이 문서), 02-03, 06 현황. 근거: 05 5.1절, 7.2절, 9.4절.
    """
    from .point_services import insp_points_impl

    return insp_points_impl(wo_seq, _s(session))


def insp_book_items(scope: dict, *, session: Session | None = None) -> dict:
    """데이터북에 넣을 검사·부적합·교정 기록 묶음(9.4절 `insp_book_items(scope)`). 06 데이터북 조립이 부른다.

    입력: `scope` = `{unit_no | plan_seq | item_seq}` 중 하나(dict 한 키).
    출력(dict, 키는 설계서 그대로): `{nde_reports: [...], hydro_reports: [...], proc_reports: [...], ncr_reports: [...], calib_certs: [...], travelers: [...], itps: [...]}`.
    각 목록의 원소 키(정함, 설계서 문구를 컬럼 이름으로 옮긴 것):

    - `nde_reports`: `{insp_no, method, joint_range, print_attach_group_seq}` (`method` = 검사항목 이름, `joint_range` = 이음 범위 글)
    - `hydro_reports`: `{insp_no, witness_insp_nos: [입회확인 검사번호], signed_attach_group_seq, print_attach_group_seq}`
    - `proc_reports`: `{insp_no, proc_cd, print_attach_group_seq}`
    - `ncr_reports`: `{ncr_no, status, print_attach_group_seq}`
    - `calib_certs`: `{gauge_no, calib_date, cert_attach_group_seq}` (그 범위의 기록에 쓴 계측기의 **그때 유효했던** 교정)
    - `travelers`: `{itp_no, rev, trv_status, print_attach_group_seq}`
    - `itps`: `{itp_no, rev, signed_attach_group_seq}`

    "출력 묶음은 부를 때 없으면 만든다": 없는 출력 파일은 이 처리가 만들어 01 `attach_put`(출처 `시스템생성`)에 두고 묶음 키를 돌려준다.
    그래서 이 처리는 읽기 처리가 아니다(첨부를 만든다). 커밋하지 않는다. 확정된 기록만 넣는다. 범위가 없으면 모든 목록이 빈 dict.
    부르는 문서: 06 데이터북 조립(B-4-4의 6·8·9·11·12·13). 근거: 05 9.4절, 7.16·7.17절.

    구현(2026-12-09, 본문은 `report_services.book_items_impl`): 범위의 **확정** 검사 기록(입회확인 기록은 수압의 `witness_insp_nos`로만)을 05-17 양식별로 나눈다.
    더 주는 키: `hydro_reports[].signed_attach_group_seqs`(입회확인 기록마다의 서명본 묶음), `ncr_reports[].status_name`, `calib_certs[].cert_no`.
    출력 묶음은 01 첨부(`src_table` = `qi_insp_report`, 출처 `시스템생성`, 등급 = 기록 등급)에 같은 통지 순번이면 다시 만들지 않는다. 부적합 보고서 묶음은
    `nc.services.ncr_report_group(ncr_seq)`이 있으면 그것(부적합 에이전트), 없으면 None. `travelers[].print_attach_group_seq`는 이동표 확인 때의 출력본.
    """
    from .report_services import book_items_impl

    return book_items_impl(scope or {}, _s(session))


# ================================================================ 조회 (구현함)


def _by_key(s: Session, model, no_attr: str, key: int | str | None):
    if key is None or isinstance(key, bool):
        return None
    if isinstance(key, int):
        return s.get(model, key)
    return s.scalars(select(model).where(getattr(model, no_attr) == key)).first()


def insp_get(insp_seq: int | str, *, session: Session | None = None) -> dict | None:
    """검사 기록 하나(9.4절 `insp_get(insp_seq | insp_no)`). `int` = `insp_seq`, `str` = 검사번호(`insp_no`). 없으면 None.

    출력: "머리 + 항목 + 계측기 + NDE 머리·이음 + 수압 + 연결 기록 + 첨부 묶음". dict의 키(정함):

    - 머리: `qi_insp`의 모든 컬럼(`insp_seq`, `insp_no`, `plant_seq`, `insp_date`, `insp_form`, `mode`, `stage`, `wo_seq`, `plan_seq`, `proc_seq`, `act_seq`,
      `run_seq`, `req_seq`, `insp_party`, `witness_kind`, `inspector_seq`, `witness_seq`, `link_insp_seq`, `report_no`, `repair_rev`, `judge`,
      `status`, `confirmed_by`, `confirmed_at`, `correct_cnt`, `ncr_seq`, `pjt_no`, `unit_no`, `sec_grade`, `data_origin`, `attach_group_seq` …)
      + 이름 키 `insp_form_name`, `mode_name`, `stage_name`, `insp_party_name`, `judge_name`, `status_name`, `wo_no`(작업지시번호 `erp_wo_no`),
      `erp_plan_no`(생산계획번호), `proc_cd`, `proc_name`, `inspector_name`(검사자 성명).
    - `items`: `[{insp_item_seq, insp_item_cd, insp_item_name, sort_no, result_value, item_judge, item_judge_name, joint_pass, joint_fail, joint_exempt, note}]`
      (`sort_no` 순)
    - `gauges`: `[{gauge_seq, gauge_no, valid_at_use, due_date_at_use, use_role}]`
    - `nde`: `qi_nde`의 컬럼 + `media_kind_name`, `reader_level_name`. 비파괴검사가 아니면 None
    - `nde_joints`: `[{`qi_nde_joint`의 컬럼 …, judge_name, defect_type_name, stage_name}]`(이음번호 `joint_no`, 보수 차수 `repair_rev` 순). 없으면 빈 목록
    - `hydro`: `qi_hydro`의 컬럼. 수압시험이 아니면 None. `hydro_steps`: `[{step_no, at, pressure_mpa, gauge1_mpa, gauge2_mpa, note}]`
    - `linked`: 연결 기록 `[{relation, insp_seq, insp_no, insp_party, insp_party_name, status, status_name, judge, judge_name}]`. `relation`은 이 기록이
      입회확인이면 `자체검사`(연결 대상 = `link_insp_seq`의 기록), 자체 기록이면 `입회확인`(이 기록을 `link_insp_seq`로 가리키는 기록들)
    - `attach_group_seq`: 첨부 묶음 키(머리의 같은 이름 칸). 파일 목록은 01 `attach_list`로 읽는다.

    부르는 문서: 06 계보 색인(06 7.1절), 05-09·05-17. 근거: 05 9.4절, 6.5절.
    """
    s = _s(session)
    h = _by_key(s, QiInsp, "insp_no", insp_seq)
    if h is None:
        return None
    out = _row(h)
    wo, plan, proc = s.get(WoWorkorder, h.wo_seq), s.get(WoPlan, h.plan_seq), s.get(MdProc, h.proc_seq)
    inspector = s.get(MdWorker, h.inspector_seq) if h.inspector_seq else None
    out.update(
        insp_form_name=_name(h.insp_form, s), mode_name=_name(h.mode, s), stage_name=_name(h.stage, s),
        insp_party_name=_name(h.insp_party, s), judge_name=_name(h.judge, s), status_name=_name(h.status, s),
        wo_no=wo.erp_wo_no if wo else None, erp_plan_no=plan.erp_plan_no if plan else None,
        proc_cd=proc.proc_cd if proc else None, proc_name=proc.proc_name if proc else None,
        inspector_name=inspector.worker_name if inspector else None,
    )
    items = {i.insp_item_seq: i for i in s.scalars(select(MdInspItem))}
    out["items"] = []
    for it in s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == h.insp_seq).order_by(QiInspItem.sort_no)):
        m = items.get(it.insp_item_seq)
        d = _row(it)
        d.update(insp_item_cd=m.insp_item_cd if m else None, insp_item_name=m.insp_item_name if m else None,
                 item_judge_name=_name(it.item_judge, s))
        d.pop("insp_seq", None)
        out["items"].append(d)
    out["gauges"] = [{k: v for k, v in _row(g).items() if k != "insp_seq"}
                     for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == h.insp_seq).order_by(QiInspGauge.gauge_seq))]
    nde = s.get(QiNde, h.insp_seq)
    out["nde"] = None
    if nde is not None:
        out["nde"] = {**_row(nde), "media_kind_name": _name(nde.media_kind, s), "reader_level_name": _name(nde.reader_level, s)}
    defects = {d.defect_type_seq: d.defect_type_name for d in s.scalars(select(MdDefectType))}
    out["nde_joints"] = []
    for j in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == h.insp_seq).order_by(QiNdeJoint.joint_no, QiNdeJoint.repair_rev)):
        d = _row(j)
        d.update(judge_name=_name(j.judge, s), defect_type_name=defects.get(j.defect_type_seq), stage_name=_name(j.stage, s))
        out["nde_joints"].append(d)
    hy = s.get(QiHydro, h.insp_seq)
    out["hydro"] = _row(hy) if hy is not None else None
    out["hydro_steps"] = [{k: v for k, v in _row(st).items() if k != "insp_seq"}
                          for st in s.scalars(select(QiHydroStep).where(QiHydroStep.insp_seq == h.insp_seq).order_by(QiHydroStep.step_no))]
    linked: list[dict] = []

    def _link(relation: str, r: QiInsp) -> dict:
        return {"relation": relation, "insp_seq": r.insp_seq, "insp_no": r.insp_no, "insp_party": r.insp_party,
                "insp_party_name": _name(r.insp_party, s), "status": r.status, "status_name": _name(r.status, s),
                "judge": r.judge, "judge_name": _name(r.judge, s)}

    if h.link_insp_seq:
        target = s.get(QiInsp, h.link_insp_seq)
        if target is not None:
            linked.append(_link("자체검사", target))
    for r in s.scalars(select(QiInsp).where(QiInsp.link_insp_seq == h.insp_seq).order_by(QiInsp.insp_seq)):
        linked.append(_link("입회확인", r))
    out["linked"] = linked
    return out


def trv_get(plan_seq: int, *, session: Session | None = None) -> dict | None:
    """생산계획의 공정 이동표 상태(9.4절 `trv_get(plan_seq)`). 생산계획에 ITP가 없으면 None.

    출력(dict, 키는 설계서 그대로): `{itp_no, rev, trv_status, confirmed_at, print_attach_group_seq, missing: [...]}`.
    값(정함): `rev` = ITP의 지금 Rev(`qi_itp.rev_no`), `trv_status` = `qi_trv.trv_status`(`진행`·`확인완료`. 이동표 행이 아직 없으면 `진행`),
    `confirmed_at`·`print_attach_group_seq` = 이동표 행의 같은 이름 칸(확인 전이면 None). `confirmed_by`·`print_rev`는 더 준다.

    `missing` = "아직 서명·완료되지 않은 칸": 그 ITP의 무효가 아닌 활동에 걸린 포인트 실행 행 가운데 진행이 `완료`·`포기`·`면제`가 아닌 것.
    원소 `{run_seq, act_no, act_name, insp_party, insp_party_name, point_kind, point_kind_name, status, status_name, wo_no}`(정함, `act_no` = `sort_no`).
    손으로 쓰는 서명 칸(`qi_trv_sign`)은 2026-12-09 `trv_services.trv_missing`이 같은 키 + `sign_col`(서명칸 이름: 작업자·검사원·공인검사원·발주처)로
    더한다: 공정완료 실적이 없는 작업지시의 `작업자` 칸, 포인트가 있는데 기록·서명이 없는 칸(실행 행 원소와 겹치면 하나만). 모든 원소에 `sign_col`이 있다.

    부르는 문서: 06 데이터북 점검·수록(06-13). 근거: 05 9.4절, 7.17절, 6.3절.
    """
    s = _s(session)
    itp = s.scalars(select(QiItp).where(QiItp.plan_seq == plan_seq)).first()
    if itp is None:
        return None
    trv = s.get(QiTrv, itp.itp_seq)
    done = {_sy.code("5505", n, session=s) for n in ("완료", "포기", "면제")}
    from .itp_services import effective_acts

    acts = {a.act_seq: a for a in effective_acts(itp, s)}  # 개정 중에는 앞 Rev의 활동(7.1절)
    missing = []
    if acts:
        wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == plan_seq))}
        for r in s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq.in_(list(acts))).order_by(QiItpPointRun.run_seq)):
            if r.status in done:
                continue
            a = acts[r.act_seq]
            missing.append({"run_seq": r.run_seq, "act_no": a.sort_no, "act_name": a.act_name, "insp_party": r.insp_party,
                            "insp_party_name": _name(r.insp_party, s), "point_kind": r.point_kind,
                            "point_kind_name": _name(r.point_kind, s), "status": r.status, "status_name": _name(r.status, s),
                            "wo_no": wos.get(r.wo_seq)})
        missing.sort(key=lambda m: (m["act_no"], m["run_seq"]))
    if acts:  # 손으로 쓰는 서명 칸(작업자 칸·기록 없는 서명 칸, 7.17절). 원소에 `sign_col`이 있다(2026-12-09)
        from .trv_services import trv_missing

        have = {m["run_seq"] for m in missing if m["run_seq"]}
        for m in trv_missing(itp, s):
            if m["run_seq"] is None or m["run_seq"] not in have:
                missing.append(m)
        for m in missing:
            m.setdefault("sign_col", "검사원" if m.get("insp_party_name") == "자체" else m.get("insp_party_name"))
    return {"itp_no": itp.itp_no, "rev": itp.rev_no, "trv_status": trv.trv_status if trv else "진행",
            "confirmed_at": trv.confirmed_at if trv else None, "confirmed_by": trv.confirmed_by if trv else None,
            "print_attach_group_seq": trv.print_attach_group_seq if trv else None, "print_rev": trv.print_rev if trv else None,
            "missing": missing}
