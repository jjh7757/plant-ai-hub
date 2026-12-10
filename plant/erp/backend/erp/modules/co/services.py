"""원가(co)가 다른 모듈에 내주는 처리 — ERP 06 4.5절.

다른 모듈(01 부서, 02 프로젝트, 03 외주정산, 04 워크센터·수불, 05 월마감)은 이 파일의 함수만 부른다. 06의 테이블을 직접 쓰지 않는다.
이름은 설계서의 처리 이름이다(코스트센터 생성·변경·삭제·사용중지·찾기, 원가 마감 상태 조회, 진행률 값).

공통 약속
- 첫 인자 `s`는 부른 쪽의 세션이다. 이 파일은 `commit()`하지 않는다. 부른 쪽 요청 트랜잭션 안에서 일하고, 예외를 던지면
  부른 쪽 저장도 함께 되돌아간다(01 부서 테스트의 "처리 함수가 예외를 던지면 부서 저장도 되돌아간다").
- 실패는 값이 아니라 예외다(`plant_common.errors`: `Invalid` 422, `Conflict` 409, `NotFound` 404). 설계서의 "성공·실패"는 예외 없음·있음이다.
- 이 파일은 다른 02~05 모듈을 import하지 않는다. 그 모듈의 테이블이 필요하면 `Base.metadata`에서 이름으로 찾아 읽기만 하고,
  테이블이 없으면 없는 대로 동작한다(그 모듈이 아직 없는 개발 단계).

`PENDING`은 본문을 아직 만들지 않은 처리의 이름이다(`NotImplementedError`). 다음 단계가 끝나면 비어야 한다.
`PHASE2`는 설계서가 2차로 정한 처리라 1차가 끝나도 만들지 않는다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name, code_or_none
from plant_common.errors import Conflict, Invalid, NotFound

from ...db import Base
from ..da.models import DaBizUnit, DaDept
from .models import CoClose, CoCloseRun, CoCostCenter, CoCcCost

PENDING: list[str] = ["progress_values"]  # 2차 처리. 1차 처리는 모두 아래에 본문이 있다
PHASE2: list[str] = ["progress_values"]

# 원천 종류(코스트센터유형 `8002`의 값 가운데 원천이 있는 셋)
SOURCE_KINDS = ("부서", "WorkCenter", "프로젝트")
ACTIONS = ("생성", "변경", "삭제", "사용중지")

_UNSET: Any = object()  # "값을 주지 않음"과 "비움(None)"을 가르는 표시


# ------------------------------------------------------------------ 안쪽 도우미


def _src_column(source_kind: str):
    if source_kind == "부서":
        return CoCostCenter.src_dept_seq
    if source_kind == "WorkCenter":
        return CoCostCenter.src_wc_seq
    if source_kind == "프로젝트":
        return CoCostCenter.src_pjt_seq
    raise Invalid(f"코스트센터의 원천 종류는 {'·'.join(SOURCE_KINDS)} 중 하나여야 합니다: {source_kind}")


def _find(s: Session, source_kind: str, source_key: int) -> CoCostCenter | None:
    col = _src_column(source_kind)
    return s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == code("8002", source_kind, session=s),
                                                col == source_key)).first()


def _as_code(s: Session, major: str, value: str | None, default_name: str | None = None) -> str | None:
    """코드값(7자리) 또는 소분류 이름을 코드값으로. 비면 기본 이름의 코드값."""
    if value is None or value == "":
        return code_or_none(major, default_name, session=s)
    if len(value) == 7 and value.isdigit():
        if code_name(value, session=s) is None or not value.startswith(major):
            raise Invalid(f"코드 {value}은(는) 대분류 {major}의 값이 아닙니다.")
        return value
    try:
        return code(major, value, session=s)
    except LookupError as e:
        raise Invalid(str(e)) from e


def _acc_unit_of_biz_unit(s: Session, biz_unit_seq: int | None) -> int | None:
    if not biz_unit_seq:
        return None
    bu = s.get(DaBizUnit, biz_unit_seq)
    return bu.acc_unit_seq if bu else None


def _co_env(s: Session, key: str, default: str | None = None) -> str | None:
    from .models import CoEnv

    row = s.scalars(select(CoEnv).where(CoEnv.env_key == key)).first()
    return default if row is None or row.env_value in (None, "") else row.env_value


def _other_table(name: str):
    """다른 모듈의 테이블(읽기 전용). 그 모듈이 아직 없으면 None."""
    return Base.metadata.tables.get(name)


def _project_source(s: Session, pjt_seq: int) -> dict[str, Any]:
    """02 `pj_project`에서 프로젝트번호·프로젝트명을 읽는다(칸 이름은 02 설계서 6절: `pjt_no`, `pjt_name`)."""
    t = _other_table("pj_project")
    if t is None or "pjt_no" not in t.c or "pjt_name" not in t.c:
        return {}
    row = s.execute(select(t.c.pjt_no, t.c.pjt_name).where(t.c.pjt_seq == pjt_seq)).first()
    return {"pjt_no": row.pjt_no, "pjt_name": row.pjt_name} if row else {}


_CC_REF_COLUMNS = ("cc_seq", "from_cc_seq", "to_cc_seq", "counter_cc_seq", "src_cc_seq")


def _is_used(s: Session, cc_seq: int) -> bool:
    """전표 행(`ac_slip_row.cc_seq`)·원가 집계·배부방법·배부기준값 등 06 테이블 어디에든 한 번이라도 쓰였는가(4.5절 삭제 규칙, 5.3절 규칙 ②).

    외부(04 워크센터 삭제·02 프로젝트 삭제)가 부르는 `cost_center_process("삭제")`와 코스트센터 화면의 삭제가 같은 판정을 쓴다.
    """
    t = _other_table("ac_slip_row")
    if t is not None and "cc_seq" in t.c and s.scalar(select(func.count()).select_from(t).where(t.c.cc_seq == cc_seq)):
        return True
    for tbl in Base.metadata.tables.values():
        if not tbl.name.startswith("co_") or tbl.name == "co_cost_center":
            continue
        for col in _CC_REF_COLUMNS:
            if col in tbl.c and s.scalar(select(func.count()).select_from(tbl).where(tbl.c[col] == cc_seq)):
                return True
    return False


# ------------------------------------------------------------------ 코스트센터 처리 (4.5절, 이번 단계에 본문까지)


def cost_center_process(s: Session, *, source_kind: str, source_key: int, action: str, name: str | None = _UNSET,
                        code_value: str | None = None, biz_unit_seq: int | None = _UNSET, acc_unit_seq: int | None = None,
                        cc_class: str | None = None, cost_type: str | None = None,
                        resp_emp_seq: int | None = _UNSET, resp_dept_seq: int | None = _UNSET,
                        use_yn: bool | None = None, cc_unused: bool = False) -> Any:
    """코스트센터 처리의 한 입구(06 4.5절). 동작(`action`)이 생성·변경·삭제·사용중지다.

    01(부서 저장·종료), 04(워크센터), 02(프로젝트)가 부른다. 동작별 함수(`create_cost_center` …)는 이 함수를 부르는 얇은 겹이다.

    인자
    - `source_kind`: 원천 종류 `부서` · `WorkCenter` · `프로젝트`(코스트센터유형 `8002`의 이름).
    - `source_key`: 원천 키(`dept_seq` · `wc_seq` · `pjt_seq`).
    - `action`: `생성` · `변경` · `삭제` · `사용중지`.
    - `name`: 부서명·워크센터명. 프로젝트는 비우면 환경설정 `CC_NAME_BASIS`(프로젝트번호/프로젝트명)에 따라 06이 만든다.
    - `code_value`: 코스트센터 코드(`cc_code`). 부서는 부서코드, 프로젝트는 프로젝트번호로 06이 채운다. 워크센터는 04가 준다(없으면 `WC{키}`).
    - `biz_unit_seq`, `acc_unit_seq`: 원천의 사업단위. 회계단위는 비우면 사업단위가 속한 회계단위(01).
    - `cc_class`, `cost_type`: 분류(`8001`)·비용구분(`3001`). 코드값 또는 이름. 생성에서만 쓰고 비우면 3.3절 기본값
      (부서 일반관리·판관, WorkCenter 프로젝트간접·제조). 변경은 원가 담당이 바꾼 값을 지켜 덮어쓰지 않는다.
    - `resp_emp_seq`, `resp_dept_seq`: 책임자, 책임부서. 주지 않으면 건드리지 않고, `None`을 주면 비운다.
    - `use_yn`: 변경에서 사용 켬·끔(04 워크센터의 미사용 해제). 부서는 01 부서 행의 사용여부·종료일을 따라간다.
    - `cc_unused`: 프로젝트유형이 코스트센터 미사용이면 참. 생성하지 않고 `None`을 돌려준다(4.5절 "미사용").

    반환: 생성·변경은 `cc_seq`(없으면 `None`), 사용중지는 `cc_seq`, 삭제는 `"삭제"` 또는 `"사용중지"`(쓰인 코스트센터).
    오류: `Invalid`(원천 종류·동작·코드값 오류, 이름 없음), `Conflict`(같은 코드의 다른 코스트센터), `NotFound`(사용중지할 코스트센터 없음).
    같은 트랜잭션에서 하는 일: `co_cost_center` 한 행을 만들거나 고친다(변경 이력 `sy_data_change_log`는 공용 훅이 쓴다).
    규칙(4.5절): 같은 원천 키에는 코스트센터가 하나다(생성을 두 번 부르면 있는 것을 돌려준다). 변경인데 없으면 만든다(이 처리를
    붙이기 전에 저장된 부서·워크센터를 따라잡는다). 삭제는 전표 행이나 원가 집계에 쓰인 적이 없을 때만 지운다.
    """
    if action not in ACTIONS:
        raise Invalid(f"코스트센터 처리의 동작은 {'·'.join(ACTIONS)} 중 하나여야 합니다: {action}")
    _src_column(source_kind)  # 원천 종류 검사
    cc = _find(s, source_kind, source_key)

    if action == "생성":
        if cc is not None:
            return cc.cc_seq
        if cc_unused:
            return None
        return _create(s, source_kind, source_key, name, code_value, biz_unit_seq, acc_unit_seq, cc_class, cost_type,
                       resp_emp_seq, resp_dept_seq)

    if action == "변경":
        if cc is None:
            if cc_unused:
                return None
            return _create(s, source_kind, source_key, name, code_value, biz_unit_seq, acc_unit_seq, cc_class, cost_type,
                           resp_emp_seq, resp_dept_seq)
        if name is not _UNSET and name:
            cc.cc_name = name
        if biz_unit_seq is not _UNSET:
            cc.biz_unit_seq = biz_unit_seq
            cc.acc_unit_seq = acc_unit_seq or _acc_unit_of_biz_unit(s, biz_unit_seq) or cc.acc_unit_seq
        elif acc_unit_seq:
            cc.acc_unit_seq = acc_unit_seq
        if resp_emp_seq is not _UNSET:
            cc.resp_emp_seq = resp_emp_seq
        if resp_dept_seq is not _UNSET:
            cc.resp_dept_seq = resp_dept_seq
        if source_kind == "부서":
            d = s.get(DaDept, source_key)
            if d is not None:
                cc.use_yn = bool(d.use_yn and d.end_date is None)
        elif use_yn is not None:
            cc.use_yn = use_yn
        s.flush()
        return cc.cc_seq

    if action == "사용중지":
        if cc is None:
            raise NotFound(f"{source_kind} {source_key}의 코스트센터가 없습니다.")
        cc.use_yn = False
        s.flush()
        return cc.cc_seq

    # 삭제
    if cc is None:
        return None
    if _is_used(s, cc.cc_seq):
        cc.use_yn = False
        s.flush()
        return "사용중지"
    s.delete(cc)
    s.flush()
    return "삭제"


def _create(s: Session, source_kind: str, source_key: int, name, code_value, biz_unit_seq, acc_unit_seq, cc_class,
            cost_type, resp_emp_seq, resp_dept_seq) -> int:
    name = None if name is _UNSET else name
    biz_unit_seq = None if biz_unit_seq is _UNSET else biz_unit_seq
    resp_emp_seq = None if resp_emp_seq is _UNSET else resp_emp_seq
    resp_dept_seq = None if resp_dept_seq is _UNSET else resp_dept_seq
    cc_code = code_value
    if source_kind == "부서":
        d = s.get(DaDept, source_key)
        if d is not None:
            cc_code = cc_code or d.dept_cd
            name = name or d.dept_name
            biz_unit_seq = biz_unit_seq or d.biz_unit_seq
    elif source_kind == "프로젝트":
        p = _project_source(s, source_key)
        if p:
            cc_code = cc_code or p["pjt_no"]
            if not name:
                name = p["pjt_name"] if _co_env(s, "CC_NAME_BASIS", "프로젝트번호") == "프로젝트명" else p["pjt_no"]
    else:
        cc_code = cc_code or f"WC{source_key}"
    if not name:
        raise Invalid("코스트센터 이름을 정할 수 없습니다. 이름을 주십시오.")
    cc_code = cc_code or f"{source_kind[:2]}{source_key}"
    if s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cc_code)).first() is not None:
        raise Conflict(f"코스트센터 코드 {cc_code}이(가) 이미 있습니다.")
    default_class, default_cost = ("일반관리", "판관") if source_kind == "부서" else ("프로젝트간접", "제조")
    if source_kind == "프로젝트":
        default_class = "프로젝트직접"
    cc = CoCostCenter(
        cc_code=cc_code, cc_name=name, cc_class=_as_code(s, "8001", cc_class, default_class),
        cc_kind=code("8002", source_kind, session=s), cost_type=_as_code(s, "3001", cost_type, default_cost),
        biz_unit_seq=biz_unit_seq, acc_unit_seq=acc_unit_seq or _acc_unit_of_biz_unit(s, biz_unit_seq),
        resp_emp_seq=resp_emp_seq, resp_dept_seq=resp_dept_seq, use_yn=True)
    setattr(cc, {"부서": "src_dept_seq", "WorkCenter": "src_wc_seq", "프로젝트": "src_pjt_seq"}[source_kind], source_key)
    s.add(cc)
    s.flush()
    return cc.cc_seq


def create_cost_center(s: Session, source_kind: str, source_key: int, **kw: Any) -> int | None:
    """코스트센터 생성 처리(06 4.5절). 01 부서 첫 저장, 04 워크센터 첫 저장, 02 프로젝트 첫 저장이 부른다.

    인자는 `cost_center_process`와 같다(동작 `생성`). 반환: `cc_seq`. 프로젝트유형이 미사용(`cc_unused=True`)이면 `None`.
    오류: `Invalid`, `Conflict`. 같은 원천 키로 두 번 부르면 있는 코스트센터의 `cc_seq`를 돌려준다.
    """
    return cost_center_process(s, source_kind=source_kind, source_key=source_key, action="생성", **kw)


def update_cost_center(s: Session, source_kind: str, source_key: int, **kw: Any) -> int | None:
    """코스트센터 변경 처리(06 4.5절). 01 부서명·부서장 변경, 04 워크센터 저장(미사용 해제는 `use_yn=True`), 02 프로젝트 저장이 부른다.

    인자는 `cost_center_process`와 같다(동작 `변경`). 반환: `cc_seq`. 오류: `Invalid`.
    분류·비용구분은 덮어쓰지 않는다. 코스트센터가 없으면 만든다.
    """
    return cost_center_process(s, source_kind=source_kind, source_key=source_key, action="변경", **kw)


def delete_cost_center(s: Session, source_kind: str, source_key: int) -> str | None:
    """코스트센터 삭제 처리(06 4.5절). 04 워크센터 삭제, 02 프로젝트 삭제가 부른다.

    반환: `"삭제"`(지움) 또는 `"사용중지"`(전표 행·원가 집계에 쓰여 지우지 않고 사용중지로 바꿈). 코스트센터가 없으면 `None`.
    오류: `Invalid`(원천 종류).
    """
    return cost_center_process(s, source_kind=source_kind, source_key=source_key, action="삭제")


def stop_cost_center(s: Session, source_kind: str, source_key: int) -> int:
    """코스트센터 사용중지 처리(06 4.5절). 01 부서 종료, 04 워크센터 미사용이 부른다.

    반환: `cc_seq`. 오류: `NotFound`(코스트센터가 없음), `Invalid`(원천 종류).
    프로젝트 활동센터는 02가 부르지 않는다. 06의 결산 단계 1-3)이 완료·중단 프로젝트를 스스로 사용중지한다(4.5절).
    미사용을 풀 때는 `update_cost_center(..., use_yn=True)`를 부른다.
    """
    return cost_center_process(s, source_kind=source_kind, source_key=source_key, action="사용중지")


def find_cost_center(s: Session, source_kind: str, source_key: int) -> dict[str, Any] | None:
    """코스트센터 찾기 처리(06 4.5절). 03이 외주정산 행의 코스트센터(프로젝트 활동센터)를 채울 때 부른다.

    인자: `source_kind`(`부서`·`WorkCenter`·`프로젝트`), `source_key`(`dept_seq`·`wc_seq`·`pjt_seq`).
    반환: `{"cc_seq": int, "use_yn": bool}` 또는 없으면 `None`(프로젝트유형이 코스트센터 미사용인 경우 등).
    부른 쪽은 `None`이면 코스트센터를 비워 두거나 저장을 막는다. 만들지 않는다(만드는 것은 생성 처리). 오류: `Invalid`(원천 종류).
    """
    cc = _find(s, source_kind, source_key)
    return None if cc is None else {"cc_seq": cc.cc_seq, "use_yn": bool(cc.use_yn)}


def cost_center_class_locked(s: Session, cc_seq: int) -> bool:
    """원가 마감된 달에 쓰인 코스트센터는 분류를 바꿀 수 없다(06 4.5절 "마감", 5.3절). 코스트센터등록 저장이 부른다.

    반환: 마감된 달(`co_close.is_closed`)의 결산 실행(`co_cc_cost`)에 쓰였으면 참.
    """
    q = (select(func.count()).select_from(CoCcCost).join(CoCloseRun, CoCloseRun.run_seq == CoCcCost.run_seq)
         .join(CoClose, (CoClose.acc_unit_seq == CoCloseRun.acc_unit_seq) & (CoClose.yyyymm == CoCloseRun.yyyymm)
               & (CoClose.close_kind == CoCloseRun.close_kind))
         .where(CoCcCost.cc_seq == cc_seq, CoClose.is_closed == True))  # noqa: E712
    return bool(s.scalar(q))


# ------------------------------------------------------------------ 원가 마감 상태 조회 (4.5절)


def cost_close_status(s: Session, *, yyyymm: str, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None,
                      close_kind: str = "PJT") -> dict[str, Any]:
    """원가 마감 상태 조회(06 4.5절). 02(프로젝트마감 취소), 04(수불마감 취소), 05(회계SuperUser 월마감)가 부른다.

    인자: `yyyymm`(원가연월 `YYYYMM`), 회계단위 `acc_unit_seq` 또는 사업단위 `biz_unit_seq`(사업단위는 그것이 속한 회계단위로 바꾼다),
    `close_kind`(원가결산구분 `PJT`·`MFG`·`SGA`, 기본 `PJT` = 프로젝트 제조원가).
    반환: `{"acc_unit_seq", "yyyymm", "close_kind", "run_status", "is_closed"}`.
    `run_status`는 결산 실행 상태 이름(`미실행`·`진행중`·`완료`·`마감`, 실행이 없으면 `미실행`), `is_closed`는 프로젝트 제조원가마감 여부다.
    마감된 달이면 부른 쪽이 취소를 막는다(7.11절). 읽기만 한다. 오류: `Invalid`(회계단위를 알 수 없음, 연월 형식).
    """
    if len(yyyymm) != 6 or not yyyymm.isdigit():
        raise Invalid(f"원가연월은 YYYYMM 여섯 자리여야 합니다: {yyyymm}")
    acc = acc_unit_seq or _acc_unit_of_biz_unit(s, biz_unit_seq)
    if not acc:
        raise Invalid("회계단위 또는 회계단위가 있는 사업단위를 주십시오.")
    kind = code("8004", close_kind, session=s)
    run = s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc, CoCloseRun.yyyymm == yyyymm,
                                             CoCloseRun.close_kind == kind)).first()
    closed = s.get(CoClose, (acc, yyyymm, kind))
    return {"acc_unit_seq": acc, "yyyymm": yyyymm, "close_kind": close_kind,
            "run_status": code_name(run.status, session=s) if run else "미실행",
            "is_closed": bool(closed and closed.is_closed)}


def is_cost_closed(s: Session, *, yyyymm: str, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None) -> bool:
    """`cost_close_status`의 `is_closed`만. 프로젝트 제조원가마감이 된 달이면 참(날짜의 달로 물을 때는 `d.strftime('%Y%m')`)."""
    return cost_close_status(s, yyyymm=yyyymm, acc_unit_seq=acc_unit_seq, biz_unit_seq=biz_unit_seq)["is_closed"]


def mark_stale(s: Session, *, yyyymm: str, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None, reason: str) -> bool:
    """결산 중 선행 마감 취소 알림(06 7.11절 마지막 항목). 04 수불마감 취소(`lg.reopen_ledger`), 02 프로젝트마감 취소(`set_project_close`)가 부른다.

    그 달 결산 실행이 진행중·완료면 미실행으로 되돌리지 않고, 결산 전 데이터 체크부터 모든 단계의 완료를 끄고 처리결과에 사유를 남긴다
    (결산 결과·결산 전표는 지우지 않는다. 다시 돌릴 때 결산 전표가 있으면 7.11절대로 [결산처리취소]가 먼저다). 실행이 없으면 아무것도 하지 않는다.
    반환: 표시했으면 참. 회계단위를 못 찾으면(사업단위에 회계단위가 없음) 거짓. 마감된 달은 부르는 쪽이 이미 막는다.
    """
    from .close_engine import mark_stale as _mark

    acc = acc_unit_seq or _acc_unit_of_biz_unit(s, biz_unit_seq)
    if not acc:
        return False
    return _mark(s, acc, yyyymm, reason)


# ------------------------------------------------------------------ 진행률 값 (4.5절·7.8절, 2차)


def progress_values(s: Session, *, acc_unit_seq: int, yyyymm: str, pjt_seqs: list[int]) -> list[dict[str, Any]]:
    """진행률 값(06 4.5절·7.8절, 2차). 02의 프로젝트예산진행률매출처리 [대상조회]가 부른다.

    인자: 회계단위 `acc_unit_seq`, 매출계상월 `yyyymm`, 프로젝트 목록 `pjt_seqs`(그 달 원가가 처리된 프로젝트는 02가 필수로 넣는다).
    반환: 프로젝트마다 한 dict — `pjt_seq`, `budget_amt`(예산금액, 확정 최종 차수 중 진행률매출여부가 켜진 과목 합),
    `prev_cost_cum`(전월원가누계), `prev_progress`(전월누계진행률 = 전월원가누계 ÷ 예산금액), `cost_amt`(당월원가),
    `cost_cum`(당월원가누계), `progress`(진행률 = 당월원가누계 ÷ 예산금액, 100%를 넘으면 100%), `items`(예산과목별
    `budget_acct_seq`, `cost_amt`, `cost_cum`). 금액은 원화 정수, 진행률은 소수 5자리까지의 비율.
    그 달 결산 실행(`co_close_run`, 프로젝트 제조)이 완료 이상일 때만 값을 주고 아니면 `Conflict`("원가 결산이 완료되지 않았습니다").
    오류: `Conflict`. 읽기만 한다(02의 `pj_budget_*`와 06의 `co_pjt_cost`를 읽는다).
    """
    raise NotImplementedError("진행률 값 — 2차 처리, 다음 단계에서도 구현하지 않음")
