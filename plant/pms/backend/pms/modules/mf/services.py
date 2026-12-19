"""05 제조확장이 다른 모듈에 제공하는 처리 (PMS 05 9.1절 표 전부).

모두 PMS 안의 함수 호출이고 **부른 쪽 트랜잭션 안에서** 돈다(커밋하지 않는다). 첫 인자는 SQLAlchemy 세션 `s`, 나머지는 이름 있는 인자(키워드 전용)다.
출력은 JSON으로 바꿀 수 있는 값(`dict`·`list`·`int`·`str`·`bool`·`None`)이고 날짜는 `date`, 일시는 `datetime`이다. 코드값은 `…_cd`(코드)와 `…`(이름) 한 쌍으로 준다.
출력 키 이름은 05 12절 표에도 모아 두었다.

본문을 쓴 처리: `save_units`, `list_units`, `count_refs`, `open_ncr_count`, `mat_summary`(바탕 묶음), `register_module`, `release_module`, `on_tasks_deleted`, `module_counts`,
`search_modules`, `task_blockers`, `list_ncr`, `mf_receive_pq`(2026-12-09 제조확장 앞 절반. 본문은 `module.py`·`ncr.py`·`quality_in.py`·`pq.py`에 있고 여기서는 그것을 부른다),
`list_mat`, `unit_due_status`, `otd_rate`, `mf_receive_delivery`, `mf_extract_mat_alert`, `mf_extract_due_soon`(2026-12-09 제조확장 뒤 절반. 본문은 `mat.py`·`due.py`·`delivery_in.py`·`mat_alert.py`).
`@pending`인 처리는 이제 없다(05 1차 끝).

화면 부품 05-06은 `list_ncr`, 05-14는 `screens/s0514.py`와 `codehelps/`에 있다. `@job`(`MF.DAILY`)은 `jobs/daily.py`, `@nt_extractor`는 `jobs/extractors.py`,
`@if_endpoint`는 `interfaces/procurement_quality.py`(IF-PMS-08)와 `interfaces/deliveries.py`(IF-PMS-09), `@search_provider`는 `module.py`다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ..sy.notify import nt_put
from .models import MfDelivItem, MfMat, MfMatAlert, MfMatLink, MfNcr, MfUnit, MfUnitHist, MfInsp, MfModule


# ---------------------------------------------------------------- 안쪽 도우미


def _d(v) -> date | None:
    """날짜 칸 값을 `date`로. ERP 본문은 `date` 또는 ISO 글(`2026-11-15`)로 온다. 비면 None."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _dec(v) -> Decimal | None:
    return None if v is None or v == "" else Decimal(str(v))


def _level(s: Session, grade_cd: str | None) -> int:
    from ..sy.models import SyCode

    if not grade_cd:
        return 0
    row = s.get(SyCode, grade_cd)
    return int(row.num_val or 0) if row else 0


def _by_num(s: Session, major: str, value, default_name: str) -> str:
    """ERP가 정수(등급 1~4, 출처 1~3)로 보내는 값을 코드로. 이미 7자리 코드이거나 이름이면 그대로·이름으로 찾는다.
    `num_val`이 있으면 그 값으로, 없으면(1009) 소분류 순서로 찾는다(05 12절)."""
    from ..sy.models import SyCode

    if value is None or value == "":
        return code(major, default_name, session=s)
    text = str(value).strip()
    rows = list(s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.sort_no, SyCode.code_cd)))
    if text in {r.code_cd for r in rows}:
        return text
    for r in rows:
        if r.code_name == text:
            return r.code_cd
    if text.isdigit():
        n = int(text)
        for r in rows:
            if r.num_val == n:
                return r.code_cd
        if not any(r.num_val is not None for r in rows) and 1 <= n <= len(rows):
            return rows[n - 1].code_cd
    raise ValueError(f"{major} 코드로 바꿀 수 없는 값입니다: {value!r}")


def _pm_of(s: Session, pjt_seq: int) -> dict | None:
    """MF-05 수신자(PM)와 알림 문구에 쓸 프로젝트 이름. 02의 `pj_project`를 읽기만 한다. 02가 없거나 프로젝트가 없으면 None."""
    try:
        from ..pj.models import PjProject
    except ImportError:
        return None
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq)).first()
    if p is None:
        return None
    return {"pm_user_seq": p.pm_user_seq, "pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name}


def _unit_text(u: MfUnit) -> str:
    return u.unit_name or u.erp_unit_no


# ---------------------------------------------------------------- 호기·납품품목 (7.1절)


def save_units(s: Session, *, pjt_seq: int, rev: str | None, if_no: str, units: list[dict], deliv_items: list[dict] | None = None,
               sec_grade=None, data_origin=None, if_request_id: str | None = None) -> dict:
    """호기·납품품목 저장 (05 9.1절 `save_units`, 7.1절). 02가 IF-PMS-02(생성)·IF-PMS-03(변경)을 받아 프로젝트를 만들거나 바꾼 뒤
    같은 트랜잭션에서 부른다. 추가·갱신만 하고 호기는 지우지 않는다. 실패하면 예외를 던지고 02가 전체를 되돌린다.

    입력(키는 ERP가 실제로 보내는 이름이다. `erp/modules/pj/project_services.py`의 `units_payload`·`deliv_payload`):
    - `pjt_seq`: 02 프로젝트. `rev`: ERP 프로젝트 차수(char 2, 예 `"00"`). `if_no`: `IF-PMS-02` 또는 `IF-PMS-03`.
    - `units`: `[{"unit_no": 호기번호(`erp_unit_no`도 받는다), "unit_order": 순번, "unit_name": 호기품명, "spec": 규격(선택),
      "deliv_plan_date": 납품예정일(date 또는 ISO 글)}]`. 빈 값이 아닌 칸만 비교·반영한다. 호기번호가 없으면 `ValueError`.
    - `deliv_items`: `[{"serl": ERP 행 번호, "unit_no": 호기번호(없으면 호기 없는 품목), "item_no", "item_name", "spec", "qty", "deliv_plan_date",
      "non_sales_yn", "deliv_kind_name"(선택), "qty_unit"(선택)}]`. **None이면 납품품목을 건드리지 않는다**(IF-PMS-03이 호기만 보낼 때).
      목록이 있으면 거기 없는 기존 행은 `is_gone`을 켠다(빈 목록이면 모두).
    - `sec_grade`·`data_origin`: ERP가 보내는 정수(등급 1~4, 출처 1~3) 또는 코드값·이름. 정수는 `sy_code` 1008·1009의 `num_val`로(1009는 `num_val`이
      없으면 순서로) 코드를 찾는다. 비우면 `사내`·`자사`. 이미 저장된 호기 등급보다 낮으면 저장된 등급을 둔다(연동 계약 3절).
    - `if_request_id`: 01 `@if_endpoint`가 넘긴 요청ID(선택). 바꾼 행에 남긴다.

    출력(dict):
    - `units`: `[{"unit_seq", "erp_unit_no", "unit_no"(같은 값), "created": 이번에 새로 만들었는지}]` 받은 순서. 받은 목록에 없는 기존 호기는 넣지 않는다.
    - `changes`: 바뀐 호기 목록 `[{"unit_seq", "erp_unit_no", "change_kind", "label", "before", "after"}]`. `change_kind`는 `CREATE`·`DELIV_DATE`·
      `NAME`·`SPEC`(6.3절), `label`은 `호기 추가`·`납품예정일`·`호기품명`·`규격`, 값은 글. 02가 프로젝트 히스토리 `프로젝트 정보`에 쓴다.
    - `deliv_items`: `[{"deliv_seq", "erp_serl", "created"}]`(받았을 때만, 아니면 빈 목록), `gone_cnt`: 이번에 `is_gone`으로 바뀐 납품품목 수.
    - `recalc`: 02 `recalc_forecast`를 불렀으면 그 출력, 안 불렀으면 None. 미납품 호기의 납품예정일이 바뀌었거나 호기가 늘었을 때 처음 한 번 부른다(7.1절 5).
    - `notified`: 납품예정일 변경 알림 MF-05로 넣은 `item_seq` 목록(PM을 못 찾으면 빈 목록).
    부르는 쪽: 02 IF-PMS-02·03 수신.
    """
    now = clock.now()
    grade_in = _by_num(s, "1008", sec_grade, "사내")
    origin_in = _by_num(s, "1009", data_origin, "자사")
    existing = {u.erp_unit_no: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == pjt_seq))}
    out_units: list[dict] = []
    changes: list[dict] = []
    need_recalc = False
    notified: list[int] = []

    def hist(u: MfUnit, kind: str, before: str | None, after: str | None) -> None:
        s.add(MfUnitHist(unit_seq=u.unit_seq, pjt_rev=rev, change_kind=kind, before_val=before, after_val=after, if_no=if_no,
                         if_request_id=if_request_id, recv_at=now))
        label = {"CREATE": "호기 추가", "DELIV_DATE": "납품예정일", "NAME": "호기품명", "SPEC": "규격"}[kind]
        changes.append({"unit_seq": u.unit_seq, "erp_unit_no": u.erp_unit_no, "change_kind": kind, "label": label, "before": before,
                        "after": after})

    for raw in units:
        no = str(raw.get("unit_no") or raw.get("erp_unit_no") or "").strip()
        if not no:
            raise ValueError("호기번호가 없는 호기가 있습니다.")
        plan = _d(raw.get("deliv_plan_date"))
        u = existing.get(no)
        created = u is None
        if created:
            u = MfUnit(pjt_seq=pjt_seq, erp_unit_no=no, unit_order=raw.get("unit_order"), unit_name=raw.get("unit_name"),
                       spec=raw.get("spec"), orig_deliv_date=plan, deliv_plan_date=plan, ship_status="N", last_rev=rev,
                       sec_grade=grade_in, data_origin=origin_in, if_request_id=if_request_id)
            s.add(u)
            s.flush()
            existing[no] = u
            hist(u, "CREATE", None, no)
            need_recalc = True
        else:
            if plan is not None and plan != u.deliv_plan_date:
                before = u.deliv_plan_date
                u.deliv_plan_date = plan
                if u.orig_deliv_date is None:
                    u.orig_deliv_date = before or plan
                hist(u, "DELIV_DATE", before.isoformat() if before else None, plan.isoformat())
                if u.ship_status != "Y":  # 납품한 호기는 기록만 한다. 기준 납기(`base_due_date`)도 그대로다(7.1절 2)
                    need_recalc = True
                pm = _pm_of(s, pjt_seq)
                if pm and pm["pm_user_seq"]:
                    notified += nt_put(
                        "MF-05", [pm["pm_user_seq"]], {"pjt_seq": pjt_seq, "ref_table": "mf_unit", "ref_seq": u.unit_seq},
                        {"pjt_no": pm["pjt_no"], "pjt_name": pm["pjt_name"], "unit_text": _unit_text(u),
                         "before_date": before.isoformat() if before else "", "after_date": plan.isoformat(), "rev": rev or "",
                         "pjt_seq": pjt_seq, "unit_seq": u.unit_seq},
                        dedup_key=f"{u.unit_seq}:{rev}:{plan.isoformat()}", session=s)
            name = raw.get("unit_name")
            if name and name != u.unit_name:
                before_name, u.unit_name = u.unit_name, name
                hist(u, "NAME", before_name, name)
            spec = raw.get("spec")
            if spec and spec != u.spec:
                before_spec, u.spec = u.spec, spec
                hist(u, "SPEC", before_spec, spec)
            if raw.get("unit_order") is not None:
                u.unit_order = raw["unit_order"]
            u.last_rev = rev
            if _level(s, grade_in) >= _level(s, u.sec_grade):  # 받은 등급이 낮으면 지금 등급을 둔다
                u.sec_grade = grade_in
            u.data_origin = origin_in
            u.if_request_id = if_request_id
        out_units.append({"unit_seq": u.unit_seq, "erp_unit_no": no, "unit_no": no, "created": created})
    s.flush()

    out_items: list[dict] = []
    gone = 0
    if deliv_items is not None:
        # 호기 품목 행의 품번: 호기번호(ERP 02 3.2절 [호기생성]이 만드는 호기 품목 `프로젝트번호-NN`) 또는 프로젝트 품목의 품번. ERP가 실제로 보내는 납품품목은
        # 호기마다 한 행(수량 1, 그 호기 `unit_no`)이지만 품번은 프로젝트 품목 그대로라(`HRS-260202-001`), 호기번호와 같은 행만 호기 품목으로 보면 호기를 납품으로 바꾸지 못한다.
        proj_item_no = (_pm_of(s, pjt_seq) or {}).get("pjt_no")
        rows = {r.erp_serl: r for r in s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == pjt_seq))}
        seen: set[int] = set()
        for raw in deliv_items:
            serl = int(raw["serl"])
            seen.add(serl)
            unit = existing.get(str(raw.get("unit_no") or "").strip()) if raw.get("unit_no") else None
            item_no = raw.get("item_no")
            plan = _d(raw.get("deliv_plan_date"))
            r = rows.get(serl)
            created = r is None
            if created:
                r = MfDelivItem(pjt_seq=pjt_seq, erp_serl=serl, orig_deliv_date=plan, delivered_qty=0)
                s.add(r)
                rows[serl] = r
            r.unit_seq = unit.unit_seq if unit else None
            r.deliv_kind_name = raw.get("deliv_kind_name", r.deliv_kind_name)
            r.item_no, r.item_name, r.spec = item_no, raw.get("item_name"), raw.get("spec")
            r.qty_unit = raw.get("qty_unit", r.qty_unit)
            r.qty = _dec(raw.get("qty"))
            r.deliv_plan_date = plan
            r.non_sales_yn = bool(raw.get("non_sales_yn"))
            r.is_unit_item = bool(unit and item_no and item_no in (unit.erp_unit_no, proj_item_no))  # 호기가 달린 행 중 품번이 호기번호(또는 프로젝트 품목)와 같은 행
            r.is_gone = False
            s.flush()
            out_items.append({"deliv_seq": r.deliv_seq, "erp_serl": serl, "created": created})
        for serl, r in rows.items():
            if serl not in seen and not r.is_gone:
                r.is_gone = True
                gone += 1
        s.flush()

    recalc = None
    if need_recalc:
        from pms.modules.pj import services as pj  # 늦게 import: 02와 서로 부른다(7.1절 5, 조정 결정 D4)

        recalc = pj.recalc_forecast(s, pjt_seq=pjt_seq)
    return {"units": out_units, "changes": changes, "deliv_items": out_items, "gone_cnt": gone, "recalc": recalc, "notified": notified}


def list_units(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None) -> list[dict]:
    """호기 목록 조회 (05 9.1절 `list_units`). 02(작업의 호기 선택 상자, 템플릿 호기 펼침, 02-01 `호기`·`납기일`, 02-08), 03, 04, 06이 부른다.

    입력: `pjt_seq` 하나 또는 `pjt_seqs` 목록(둘 다 비면 빈 목록). 호출 쪽이 `visible_projects`로 거른 목록을 넘긴다.
    출력: 프로젝트·순번 순의 목록. 한 줄 = `{"unit_seq", "pjt_seq", "erp_unit_no", "unit_no"(같은 값), "unit_order", "unit_name", "spec",
    "due_date"(현재 납품예정일), "deliv_plan_date"(같은 값), "orig_deliv_date", "ship_status"(`N` 미납품·`Y` 납품), "shipped"(bool),
    "deliv_date"(납품일), "due_judge_cd", "due_judge"(납기 판정 이름, 아직 없으면 None)}`.
    """
    ids = [pjt_seq] if pjt_seq is not None else list(pjt_seqs or [])
    if not ids:
        return []
    rows = s.scalars(select(MfUnit).where(MfUnit.pjt_seq.in_(ids)).order_by(MfUnit.pjt_seq, MfUnit.unit_order, MfUnit.unit_seq))
    return [{"unit_seq": u.unit_seq, "pjt_seq": u.pjt_seq, "erp_unit_no": u.erp_unit_no, "unit_no": u.erp_unit_no,
             "unit_order": u.unit_order, "unit_name": u.unit_name, "spec": u.spec, "due_date": u.deliv_plan_date,
             "deliv_plan_date": u.deliv_plan_date, "orig_deliv_date": u.orig_deliv_date, "ship_status": u.ship_status,
             "shipped": u.ship_status == "Y", "deliv_date": u.deliv_date, "due_judge_cd": u.due_judge_cd,
             "due_judge": code_name(u.due_judge_cd, session=s)} for u in rows]


# ---------------------------------------------------------------- 모듈 (7.2절)


def register_module(s: Session, *, pjt_seq: int, task_seq: int, task_key: str, unit_seq: int | None, task_name: str | None = None) -> dict:
    """모듈 등록 (05 9.1절 `register_module`, 7.2절). 02가 모듈 작업을 저장할 때(템플릿 적용은 작업순서대로) 부른다.

    입력: `pjt_seq`, `task_seq`, `task_key`, `unit_seq`(02 `wb_task.unit_seq`, 비어 있을 수 있다), `task_name`(작업명. `[n호기] ` 머리는 떼어 보인다).
    출력: `{"ok": bool, "module_seq": int | None, "module_no": 모듈 번호(`MOD-01`) | None, "reason": 거부 사유 코드 | None,
    "message": 거부 문구 | None}`. 호기가 비면 `ok` False, `reason` `unit_required`, `message` "모듈 작업에는 호기를 지정해야 합니다"(02가 저장을 막고 그대로 보인다).
    이미 있는 모듈이면 호기만 맞추고(바뀌면 새 호기 안에서 번호를 새로 붙인다) 같은 모양으로 돌려준다.
    """
    from . import module

    return module.register(s, pjt_seq=pjt_seq, task_seq=task_seq, task_key=task_key, unit_seq=unit_seq, task_name=task_name)


def release_module(s: Session, *, task_key: str) -> dict:
    """모듈 해제 (05 9.1절 `release_module`, 7.2절). 02가 모듈 작업을 지우거나 작업유형을 모듈에서 다른 것으로 바꿀 때 부른다.

    입력: `task_key`. 동작: 그 모듈 행에 지움 표시(`is_deleted`, `deleted_at`)를 붙인다(번호를 다시 쓰지 않으려고 행은 남긴다).
    출력: `{"released": 지움 표시를 새로 붙였는지}`. 모듈 행이 없거나 이미 지움 표시면 False.
    """
    from . import module

    return module.release(s, task_key=task_key)


def on_tasks_deleted(s: Session, *, task_keys: list[str]) -> dict:
    """작업 삭제 뒤 정리 (05 9.1절 `on_tasks_deleted`, 7.2절 표). 02가 작업을 지운 뒤 같은 트랜잭션에서 부른다.

    입력: 지운 작업의 `task_key` 목록. 동작: 그 작업을 조달·소요 작업으로 가진 `mf_mat_link` 칸을 비우고 연결자(`linked_by`)에게 화면 알림을 보낸다.
    출력: `{"unlinked_cnt": 비운 연결 수, "notified_cnt": 넣은 알림 수}`.
    설계서 어긋남: 7.8절 알림 규칙 표에 이 알림의 규칙이 없다(05 12절). 본문을 만들 때 규칙을 정해야 한다.
    """
    from . import module

    return module.tasks_deleted(s, task_keys=task_keys)


def module_counts(s: Session, *, pjt_seq: int | None = None, unit_seq: int | None = None, task_key: str | None = None) -> dict:
    """모듈 완료 수 조회 (05 9.1절 `module_counts`, 7.2절 "완료 수"). 02(WBS 모듈 줄 `n/m`), 06(`모듈` 열, 스냅샷)이 부른다.

    입력: `pjt_seq`, `unit_seq`, `task_key` 중 하나.
    - `task_key`(모듈 작업): 그 아래 말단 작업 중 작업 상태가 `완료`인 수 / 말단 작업 수.
    - `unit_seq`·`pjt_seq`: 지움 표시가 없는 모듈 중 작업 상태가 `완료`인 수 / 모듈 수.
    출력: `{"done_cnt": 완료 수, "total_cnt": 전체 수, "text": "3/5" 모양의 글. 전체가 0이면 "—"}`. 작업 상태는 02 `wb_task`를 읽는다.
    """
    from . import module

    return module.counts(s, pjt_seq=pjt_seq, unit_seq=unit_seq, task_key=task_key)


def search_modules(s: Session, *, query: str, user_seq: int) -> list[dict]:
    """모듈 검색 (05 9.1절 `search_modules`). 01 `@search_provider`로 통합 검색(01-19)에 붙는다. 최대 20건, `visible_projects(user_seq)`의 프로젝트만.

    입력: `query`(검색어. 모듈 번호·모듈명·호기번호·프로젝트 이름에 걸린다), `user_seq`.
    출력: `[{"module_seq", "module_no", "module_name", "unit_seq", "erp_unit_no", "pjt_seq", "pjt_no", "pjt_name", "link"(05-03 주소)}]`.
    """
    from . import module

    return module.search(s, query=query, user_seq=user_seq)


# ---------------------------------------------------------------- 걸린 건수 (7.2절 표)


def count_refs(s: Session, *, task_keys: list[str] | None = None, task_seqs: list[int] | None = None) -> dict:
    """걸린 건수 조회 (05 9.1절 `count_refs`, 7.2절 "작업을 지울 수 있는가"). 02가 작업 삭제 전과 02-07 `연결` 칸에서 부른다.

    입력: `task_keys`(02가 부르는 방식, 02 7.12절) 또는 `task_seqs`(받아 주되 02 `wb_task`를 읽어 키로 바꾼다. 02가 없으면 모듈 행으로만 바꾼다).
    출력: `{키: {"task_key", "task_seq"(모르면 None), "ncr_cnt": 그 작업에 연결된 NCR 수(모든 상태), "insp_cnt": 검사 결과 수,
    "mat_link_cnt": 조달·소요 작업으로 건 자재 연결 수, "is_module": 모듈 작업이면 1(지움 표시 포함 안 함) 아니면 0, "removable": bool}}`.
    키는 넘긴 값이다(`task_keys`로 불렀으면 task_key 글, `task_seqs`로 불렀으면 task_seq 정수). 넘긴 모든 키가 들어 있다(없으면 0).
    `removable`은 `ncr_cnt`와 `insp_cnt`가 모두 0일 때만 True다(자재 연결·모듈은 지운 뒤 `on_tasks_deleted`·`release_module`이 정리한다).
    """
    pairs: list[tuple[Any, str | None, int | None]] = []  # (돌려줄 키, task_key, task_seq)
    if task_keys:
        pairs += [(k, k, None) for k in dict.fromkeys(task_keys)]
    if task_seqs:
        seq_key: dict[int, str] = {}
        try:
            from ..pj.models import WbTask

            seq_key = {r.task_seq: r.task_key for r in s.scalars(select(WbTask).where(WbTask.task_seq.in_(list(task_seqs))))}
        except ImportError:
            pass
        for m in s.scalars(select(MfModule).where(MfModule.task_seq.in_(list(task_seqs)))):
            seq_key.setdefault(m.task_seq, m.task_key)
        pairs += [(q, seq_key.get(q), q) for q in dict.fromkeys(task_seqs)]
    keys = sorted({k for _, k, _ in pairs if k})

    def tally(model, col) -> dict[str, int]:
        if not keys:
            return {}
        return dict(s.execute(select(col, func.count()).where(col.in_(keys)).group_by(col)).all())

    ncr, insp = tally(MfNcr, MfNcr.task_key), tally(MfInsp, MfInsp.task_key)
    proc, use = tally(MfMatLink, MfMatLink.proc_task_key), tally(MfMatLink, MfMatLink.use_task_key)
    mods = set(s.scalars(select(MfModule.task_key).where(MfModule.task_key.in_(keys), MfModule.is_deleted.is_(False)))) if keys else set()
    out: dict = {}
    for ret, key, seq in pairs:
        n, i = (ncr.get(key, 0), insp.get(key, 0)) if key else (0, 0)
        links = (proc.get(key, 0) + use.get(key, 0)) if key else 0
        out[ret] = {"task_key": key, "task_seq": seq, "ncr_cnt": n, "insp_cnt": i, "mat_link_cnt": links,
                    "is_module": 1 if key in mods else 0, "removable": n == 0 and i == 0}
    return out


def task_blockers(s: Session, *, task_keys: list[str], include_children: bool = False) -> dict:
    """작업 품질·조달 막힘 조회 (05 9.1절 `task_blockers`, 7.3절 "100% 막기", 조정 결정 D6).
    03(승인 요청 검사, 승인 처리, IF-PMS-06 승인, Over-run·Catch-Up 창, 지연 관리), 04(게이트 점검 기준), 06(지연 작업 리포트)이 부른다.

    입력: `task_keys`, `include_children`(True면 모듈 작업·STAGE 같은 요약 행 아래 말단 작업의 것을 모아 그 행의 값으로 돌려준다).
    출력: `{task_key: {"ncrs": [{"ncr_seq", "ncr_no", "status_cd", "status", "disp_kind_cd", "disp_kind", "age_days"(발행일부터 오늘까지)}] (미결만),
    "mats": [{"mat_seq", "item_name", "alert_kind_cd", "alert_kind", "days"}] (열린 경고만, 연결된 조달·소요 작업),
    "block_100": 미결 NCR이 하나라도 있으면 True}}`. 넘긴 모든 키가 들어 있고 막힘이 없으면 빈 목록과 False.
    `mats`는 `mat.mats_by_task`가 채운다(열린 경고가 있는 연결 자재, 한 자재는 가장 심한 경고 하나). 조달 경고는 100%를 막지 않는다. 부르는 쪽은 `result.get(task_key)`가 None이어도 막힘 없음으로 읽는다.
    """
    from . import ncr

    return ncr.blockers(s, task_keys=task_keys, include_children=include_children)


# ---------------------------------------------------------------- NCR·조달 조회 (읽기)


def list_ncr(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None, status: str = "open", stage_seq: int | None = None,
             task_key: str | None = None, unit_seq: int | None = None) -> list[dict]:
    """NCR 목록 조회 (05 9.1절 `list_ncr`). 04(04-08 아래 05-06 부품, 게이트 점검), 03(지연 관리 원인 탭, 05-14), 06(미결 NCR 조회)이 부른다.

    입력: 범위 `pjt_seq` 또는 `pjt_seqs`(부르는 쪽이 `visible_projects`로 거른 목록), `status`(`open` 미결(기본) · `all` · 5004 상태 코드값), 선택 `stage_seq`, `task_key`, `unit_seq`.
    출력: 발행일 내림차순. 한 줄 = `{"ncr_seq", "pjt_seq", "ncr_no", "proc_name", "task_key"(없으면 None), "link_src"(`A`·`M`·`N`), "unit_seq", "module_seq",
    "disp_kind_cd", "disp_kind", "status_cd", "status"(받은 글자 `status_raw`가 코드에 없으면 그 글), "is_open", "issue_date", "age_days", "content",
    "closed_date", "issue_seq", "gr_blocker", "action_dept_seq"(연결 작업의 담당 부서 `wb_task.dept_seq`, 미연결이면 PM의 부서)}`.
    """
    from . import ncr

    return ncr.list_ncr(s, pjt_seq=pjt_seq, pjt_seqs=pjt_seqs, status=status, stage_seq=stage_seq, task_key=task_key, unit_seq=unit_seq)


def list_mat(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None, alert: str = "alert", unit_seq: int | None = None,
             task_key: str | None = None) -> list[dict]:
    """조달 목록 조회 (05 9.1절 `list_mat`). 03(지연 관리 원인 탭, 05-14), 06(조달 지연 조회)이 부른다. `ERP에서 없어짐` 행은 넣지 않는다.

    입력: 범위 `pjt_seq` 또는 `pjt_seqs`, `alert`(`alert` 경고·주의만(기본) · `all`), 선택 `unit_seq`, `task_key`(조달·소요 작업 어느 쪽이든).
    출력: 한 줄 = `{"mat_seq", "pjt_seq", "item_no", "item_name", "unit_seq", "erp_unit_no", "stage_cd", "stage"(진행 단계 이름), "orig_due_date", "cur_due_date",
    "erp_delay_days", "last_po_no", "alert_level"(0·1·2·9), "alert_kind_cd", "alert_kind"(가장 심한 열린 경고), "alert_days", "proc_task_key", "use_task_key",
    "action_dept_seq"(조달 작업의 담당 부서, 없으면 소요 작업의 담당 부서)}`.
    키를 더했다(05 12절): 05-07 열 전부(`pjt_no`·`pjt_name`·`unit_text`·`supply_kind`·`need_qty`·단계별 수량·`vendor_name`·`due_shift_days`·`proc_text`·`use_text`·
    `plan_over_days`·`overrun_text` 등)와 06 경보 6001003이 쓰는 `impact_days`(열린 `제작 영향` 일수, 없으면 0)·`use_plan_from`(소요 작업 계획시작)·`alerts`(열린 경고 목록).
    """
    from . import mat

    return mat.list_mat(s, pjt_seq=pjt_seq, pjt_seqs=pjt_seqs, alert=alert, unit_seq=unit_seq, task_key=task_key)


def open_ncr_count(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None, group_by: str = "project") -> dict:
    """미결 NCR 수 조회 (05 9.1절 `open_ncr_count`). 04(게이트 점검 참고값), 06(조기 경보 띠 `미결 NCR`, 스냅샷)이 부른다.

    입력: 범위 `pjt_seq` 또는 `pjt_seqs`(부르는 쪽이 `visible_projects`로 거른 목록), `group_by`(`project`·`unit`·`module`·`task`).
    출력: `{"group_by": 넘긴 값, "counts": {키: 미결 NCR 수}, "total": 범위의 미결 NCR 총수}`. 키는 `project`면 `pjt_seq`, `unit`이면 `unit_seq`,
    `module`이면 `module_seq`, `task`면 `task_key`다. 미결 NCR이 없는 키는 넣지 않는다. 호기·모듈·작업이 없는 NCR은 `total`에만 센다.
    미결 = `mf_ncr.is_open`.
    """
    cols = {"project": MfNcr.pjt_seq, "unit": MfNcr.unit_seq, "module": MfNcr.module_seq, "task": MfNcr.task_key}
    if group_by not in cols:
        raise ValueError(f"묶는 단위는 project·unit·module·task 중 하나여야 합니다: {group_by}")
    ids = [pjt_seq] if pjt_seq is not None else list(pjt_seqs or [])
    if not ids:
        return {"group_by": group_by, "counts": {}, "total": 0}
    where = (MfNcr.pjt_seq.in_(ids), MfNcr.is_open.is_(True))
    total = s.scalar(select(func.count()).select_from(MfNcr).where(*where)) or 0
    col = cols[group_by]
    counts = {k: n for k, n in s.execute(select(col, func.count()).where(*where, col.is_not(None)).group_by(col)).all()}
    return {"group_by": group_by, "counts": counts, "total": total}


def mat_summary(s: Session, *, pjt_seq: int, unit_seq: int | None = None) -> dict:
    """조달 현황 요약 (05 9.1절 `mat_summary`). 04가 GR3 조달 점검의 참고값으로 부른다.

    입력: `pjt_seq`, 선택 `unit_seq`(주면 그 호기의 자재 행만). `ERP에서 없어짐` 행은 세지 않는다.
    출력: `{"linked_cnt": 작업에 연결된 행 수(조달·소요 작업 중 하나라도 있는 행), "in_done_cnt": 그중 입고수량이 필요수량 이상인 행 수,
    "max_erp_delay_days": 최대 ERP 지연 일수(없으면 0), "max_impact_days": 열린 `제작 영향` 경고의 최대 일수(없으면 0),
    "alert_cnt": 경고 상태가 주의(1)·경고(2)인 행 수}`. `확인함`(9)인 행은 `alert_cnt`에 세지 않는다.
    """
    where = [MfMat.pjt_seq == pjt_seq, MfMat.is_gone.is_(False)]
    if unit_seq is not None:
        where.append(MfMat.unit_seq == unit_seq)
    mats = list(s.scalars(select(MfMat).where(*where)))
    ids = [m.mat_seq for m in mats]
    linked = {r.mat_seq for r in s.scalars(select(MfMatLink).where(MfMatLink.mat_seq.in_(ids))) if r.proc_task_key or r.use_task_key} if ids else set()
    impact = 0
    if ids:
        impact = s.scalar(select(func.max(MfMatAlert.cur_days)).where(
            MfMatAlert.mat_seq.in_(ids), MfMatAlert.closed_at.is_(None), MfMatAlert.alert_kind_cd == code("5007", "제작 영향", session=s))) or 0
    return {
        "linked_cnt": len(linked),
        "in_done_cnt": sum(1 for m in mats if m.mat_seq in linked and m.need_qty is not None and (m.in_qty or 0) >= m.need_qty),
        "max_erp_delay_days": max([m.erp_delay_days or 0 for m in mats], default=0),
        "max_impact_days": int(impact),
        "alert_cnt": sum(1 for m in mats if m.alert_level in (1, 2)),
    }


# ---------------------------------------------------------------- 납기 (7.6·7.7절)


def unit_due_status(s: Session, *, pjt_seqs: list[int], base_date: date | None = None) -> dict:
    """호기별 납기 예측 조회 (05 9.1절 `unit_due_status`, 7.6절). 06(프로젝트 대시보드 구역 G, 조기 경보 `호기 납기 위험`, 전체 프로젝트 현황 `납기일`, 스냅샷)이 부른다.

    입력: `pjt_seqs`(범위. 전사·사업부·프로젝트 중 어느 것이든 06이 `list_projects`·`visible_projects`로 골라 넘긴다), `base_date`(기준일, 기본 오늘).
    출력: `{"units": [호기 줄], "projects": [프로젝트 줄]}`.
    - 호기 줄: `{"unit_seq", "pjt_seq", "erp_unit_no", "unit_name", "due_date"(현재 납품예정일), "ship_ms_key"(출하 마일스톤 task_key), "fc_ship_date"(예상 출하일, 02
      `unit_forecast`의 지금 값), "float_days"(출하 여유), "judge_cd", "judge"(5008 이름), "judged_at", "deliv_date"(납품일), "causes": [지연 원인]}`.
      지연 원인 = `{"kind": "NCR"·"조달"·"Over-run"·"작업 지연", "ref_key": 근거 번호(ncr_seq·mat_seq·overrun_seq·task_key), "task_key", "action_dept_seq"}`.
    - 프로젝트 줄: `{"pjt_seq", "latest_due_date": 가장 늦은 납품예정일, "caution_cnt": 주의 호기 수, "risk_cnt": 위험, "delay_cnt": 지연}`.
    키를 더했다(05 12절): 호기 줄 `ship_status`·`orig_due_date`·`unit_order`·`forecast_at`, 프로젝트 줄 `unit_cnt`·`shipped_cnt`. 모든 호기(납품한 것 포함)가 들어간다(06이 미납품만 고른다).
    지연 원인은 미납품 호기에만 채운다. 판정은 매일 배치(`MF.DAILY`)가 정한 값이고 예상 출하일·출하 여유는 02 `unit_forecast`의 지금 값이다.
    """
    from . import due

    return due.unit_due_status(s, pjt_seqs=pjt_seqs, base_date=base_date)


def otd_rate(s: Session, *, date_from: date, date_to: date, base_date: date | None = None, pjt_seqs: list[int] | None = None,
             biz_unit_cd: str | None = None, cust_cd: str | None = None, due_base: str | None = None, monthly: bool = False) -> dict:
    """납기 준수율 계산 (05 9.1절 `otd_rate`, 7.7절). 05-10, 05-13, 06(대시보드 카드·월별 선, 스냅샷)이 부른다. 05와 06은 이 처리만 쓰고 식을 따로 두지 않는다.

    입력: 기간 `date_from`~`date_to`(기준 납기가 속한 기간), `base_date`(기준일, 기본 min(`date_to`, 오늘)), 범위 `pjt_seqs`(비우면 전사) 또는 `biz_unit_cd`(사업부)·`cust_cd`(매출처),
    `due_base`(`현재`·`최초`, 비우면 설정 `MF_OTD_BASE`), `monthly`(달마다 나눠 같은 식으로 계산).
    출력: `{"target_cnt": 대상 수, "ok_cnt": 준수 수, "late_cnt": 지연납품 수, "unshipped_late_cnt": 기준일에 미납품인 지연 수, "rate": 준수율(소수 첫째 자리 반올림 float,
    대상이 0이면 None), "target_rate": 설정 `MF_OTD_TARGET`, "months": [{"ym": "YYYYMM", "target_cnt", "ok_cnt", "late_cnt", "unshipped_late_cnt", "rate"}]}`.
    `months`는 `monthly`가 True일 때만 채운다(아니면 빈 목록). 월 값은 그 달(첫날~끝날, 기간과 겹치는 부분)과 기준일 min(그 달 말일, `base_date`)로 같은 식을 쓴 값이다.
    범위: `pjt_seqs`가 None이면 전사, **빈 목록이면 아무것도 보지 않는다**(보이는 프로젝트가 없는 사람에게 전사 값을 주지 않으려고). 홀드 프로젝트의 미납품 호기는 대상에서 뺀다.
    """
    from . import due

    return due.otd_rate(s, date_from=date_from, date_to=date_to, base_date=base_date, pjt_seqs=pjt_seqs, biz_unit_cd=biz_unit_cd, cust_cd=cust_cd,
                        due_base=due_base, monthly=monthly)


# ---------------------------------------------------------------- 수신 (7.3·7.4·7.6절)


def mf_receive_pq(s: Session, *, body: dict, if_request_id: str | None = None) -> dict:
    """IF-PMS-08 수신 (05 9.1절 `mf_receive_pq`, 7.1·7.3·7.4절). 01 `@if_endpoint`(`POST /if/v1/pms/procurement-quality`)가 서명·순서·기록을 처리한 뒤 부른다.

    입력: `body`(받은 본문. 키 이름은 ERP가 아직 구현하지 않아 05 9.3절과 연동 계약 4.2절을 영문 스네이크로 옮겨 정한다. `plant/pms/연동-요청.md`),
    `if_request_id`(01이 넘긴 요청ID, 만든·바꾼 행에 남긴다).
    출력: `{"result": "ok"(모두 처리) · "partial"(일부 행 실패), "processed": 처리한 행 수, "errors": [{"key": 실패한 행의 연동 키, "message": 사유}]}`.
    프로젝트가 아직 없으면 01의 `hold_inbound("프로젝트 없음 " + 프로젝트번호)`가 돌려주는 값을 그대로 돌려준다(그때는 위 모양이 아니다).
    행 하나가 실패해도 나머지는 처리하고 `errors`에 담는다.
    """
    from . import pq

    return pq.dispatch(s, body=body, if_request_id=if_request_id)


def mf_receive_delivery(s: Session, *, body: dict, if_request_id: str | None = None) -> dict:
    """IF-PMS-09 수신 (05 9.1절 `mf_receive_delivery`, 7.6절). 01 `@if_endpoint`(`POST /if/v1/pms/deliveries`)가 서명·순서·기록을 처리한 뒤 부른다.

    입력·출력은 `mf_receive_pq`와 같다(`body` 키는 `delivery_in.py` 머리 주석과 `plant/pms/연동-요청.md`: `{erp_pjt_no, sec_grade, data_origin, rows}`). 같은 연동 키
    (거래명세서번호 + 행 + 구분 순번)가 다시 오면 무시하고 `processed`에 세지 않고 `skipped`에 센다. 프로젝트가 없으면 `hold_inbound`가 돌려주는 값을 그대로 돌려준다.
    """
    from . import delivery_in

    return delivery_in.dispatch(s, body=body, if_request_id=if_request_id)


# ---------------------------------------------------------------- 알림 대상 추출 (7.8절, 09:00 NT.DAILY가 부른다)


def mf_extract_mat_alert(s: Session, *, base_date: date) -> list[tuple]:
    """MF-02 조달 경고의 대상 추출 (05 9.1절 `mf_extract_mat_alert`). `jobs/extractors.py`가 01 `@nt_extractor("mf_extract_mat_alert")`로 등록한다.

    입력: 기준일. 출력: `[(recipients, target, params, dedup_key, importance, merge_key)]`(01 `@nt_extractor` 모양). 새로 열린 경고, 또는 알린 값보다 7일 넘게 나빠진 경고(7.8절).
    수신자 = PM, 연결된 조달 작업·소요 작업의 담당자. `params`는 `s520_rules.py`의 MF-02 `param_desc`. 알린 값(`notified_at`·`notified_days`)을 이 처리가 남긴다.
    """
    from . import mat_alert

    return mat_alert.extract_mat_alert(s, base_date=base_date)


def mf_extract_due_soon(s: Session, *, base_date: date) -> list[tuple]:
    """MF-04 납품 예정의 대상 추출 (05 9.1절 `mf_extract_due_soon`). `jobs/extractors.py`가 01 `@nt_extractor("mf_extract_due_soon")`로 등록한다.

    입력: 기준일. 출력: 위와 같은 모양. 미납품 호기의 현재 납품예정일이 기준일의 D-n(`MF_DUE_SOON_DAYS`)인 호기마다 PM에게. `params`는 MF-04 `param_desc`.
    """
    from . import due

    return due.extract_due_soon(s, base_date=base_date)
