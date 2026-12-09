"""권한그룹(3.5절)과 프로세스 메뉴 권한·화면 예외(8.1절), 기능(8.2절), 데이터 권한(8.3절 중 공장 행이 필요 없는 것).

권한 값: `RW` = 읽고쓰기·읽기·엑셀·출력, `R` = 읽기·엑셀, `r` = 읽기만, `-` = 모두 끔(8.1절 머리말).
02~06은 자기 seed에서 `grant`(폴더), `grant_except`(화면 예외, 각 문서 8.1절), `add_func`·`grant_func`(8.2절)를 부른다.
8.3절의 `P1` 공장 행은 공장이 생긴 뒤(200대 seed)에 `s299_plant_auth.py`가 넣는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyDataAuth, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProgExcept, SyUserGroup
from .s100_codes import _set, seed_helper
from .s110_menus import proc_menu, program

ORDER = 120

# (그룹코드, 그룹명, 외부직원 허용, POP 그룹, 시스템, 하는 일) — 3.5절. 시스템 그룹은 5.8절(SYSADMIN, AUDIT)
GROUPS = [
    ("SYSADMIN", "시스템관리자", False, False, True, "사용자·권한·단말·코드·연동 관리"),
    ("PRODCTL", "생산관리", False, False, False, "작업지시 배분·관리, 실적 조회, 작업반·조업시간·작업자 POP 설정, 작업표준서·도면 등록"),
    ("FOREMAN", "현장반장", False, True, False, "자기 작업반의 작업 순서, 실적 확인, 관리자호출 응답, 공정완료, PIN 잠금 해제, 발췌본 열기"),
    ("WORKER", "작업자", True, True, False, "POP만. 자기 작업반의 작업지시. 공정완료는 켜지 못한다"),
    ("WELDENG", "용접관리", False, False, False, "WPS·PQR·용접사 자격, 이음 일람표, 용접재료 기준, 용접 공정 작업표준서"),
    ("INSPECTOR", "검사원", False, True, False, "검사 입력, 부적합 발행, 검사 공정의 공정완료"),
    ("QAMGR", "품질책임자", False, False, False, "부적합 처리유형 결정·종결, 특채 승인, 검사 기록 취소, 자격 취소, 데이터북 발행, 검사기준서 승인"),
    ("VIEWER", "조회", False, False, False, "읽기만(PM 등)"),
    ("AUDIT", "보안감사", False, False, True, "감사 기록·문서 열람 기록 조회. 바꾸는 화면은 열지 못한다"),
]

COLS = ["SYSADMIN", "PRODCTL", "FOREMAN", "WORKER", "WELDENG", "INSPECTOR", "QAMGR", "VIEWER", "AUDIT"]
# 8.1절 표 (— 는 빈칸)
MATRIX = {
    "[MES] 기본정보": ["RW", "R", "r", "", "R", "r", "R", "r", "r"],
    "[MES] 현장공정": ["R", "RW", "RW", "", "R", "r", "R", "r", ""],
    "[MES] 자재식별": ["R", "RW", "RW", "", "R", "r", "R", "r", ""],
    "[MES] 용접관리": ["R", "R", "r", "", "RW", "R", "RW", "r", ""],
    "[MES] 현장검사": ["R", "R", "r", "", "R", "RW", "RW", "r", ""],
    "[MES] 추적·데이터북": ["R", "R", "r", "", "R", "R", "RW", "r", ""],
    "[MES] 연동관리": ["RW", "r", "", "", "", "", "", "", "r"],
}

# 8.1절 `[MES] 기본정보`·`[MES] 연동관리` 안의 화면 예외: (화면들, {그룹: 값}, 다른 그룹은 끔)
EXCEPTIONS = [
    (["01-07", "01-08", "01-09", "01-10", "01-11", "01-29", "01-30"], {}, True),  # SYSADMIN만
    (["01-12", "01-13", "01-14", "01-24", "01-26"], {"SYSADMIN": "RW"}, True),
    (["01-02", "01-03", "01-04", "01-05"], {"PRODCTL": "RW"}, False),
    (["01-06"], {"SYSADMIN": "RW", "PRODCTL": "r"}, False),
    (["01-19"], {"PRODCTL": "RW", "WELDENG": "RW", "QAMGR": "RW"}, False),
    (["01-20"], {"PRODCTL": "RW"}, False),
    (["01-21"], {"AUDIT": "R", "SYSADMIN": "r", "QAMGR": "r"}, True),
    (["01-22", "01-25"], {"AUDIT": "R", "SYSADMIN": "r"}, True),
]

# 8.2절 01 몫: (기능코드, 기능명, 구분, 화면, [부여 그룹])
FUNCS = [
    ("SY.PIN.ISSUE", "PIN 발급·초기화·잠금 해제(관리 화면)", "SCR", "01-05", ["PRODCTL", "FOREMAN"],
     "FOREMAN은 자기 작업반 명단만"),
    ("SY.TERM.ENROLL", "단말 등록 코드 발급·정지·폐기", "SCR", "01-06", ["SYSADMIN"], None),
    ("IF.RESEND", "연동 재전송·보류·취소", "SCR", "01-32", ["SYSADMIN"], None),
    ("MD.DOC.APPROVE.WI", "작업표준서 승인", "SCR", "01-19", ["PRODCTL", "WELDENG"], "작성자 아님"),
    ("MD.DOC.APPROVE.IS", "검사기준서 승인", "SCR", "01-19", ["QAMGR"], "작성자 아님"),
    ("MD.DWG.APPROVE", "도면 승인", "SCR", "01-20", ["PRODCTL"], "등록자 아님"),
    ("POP.LOGIN", "POP 로그인", "POP", "P01-02", ["FOREMAN", "WORKER", "INSPECTOR"], None),
    ("POP.DOC.EXTRACT", "외부직원 발췌본 열기 확인", "POP", "P01-04", ["FOREMAN"], "그 단말 작업반의 반장"),
    ("POP.PIN.UNLOCK", "POP에서 작업자 PIN 잠금 해제", "POP", "P01-02", ["FOREMAN"], "자기 작업반 명단만"),
]

LEVELS = {  # (읽고쓰기, 읽기, 엑셀, 출력)
    "RW": (True, True, True, True),
    "R": (False, True, True, False),
    "r": (False, True, False, False),
    "-": (False, False, False, False),
}


def group(s, group_cd: str) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        raise LookupError(f"권한그룹 '{group_cd}'이 없습니다.")
    return g


@seed_helper
def add_group(s, group_cd: str, name: str, *, allow_ext: bool = False, pop_group: bool = False, is_system: bool = False,
              sort_order: int | None = None, remark: str | None = None) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        g = SyUserGroup(group_cd=group_cd)
        s.add(g)
    _set(g, group_name=name, allow_ext=allow_ext, pop_group=pop_group, is_system=is_system,
         sort_order=sort_order or 0, remark=remark)
    s.flush()
    return g


def _bits(level: str) -> tuple[bool, bool, bool, bool]:
    try:
        return LEVELS[level]
    except KeyError:
        raise ValueError(f"권한 값은 RW·R·r·- 중 하나입니다: {level!r}") from None


@seed_helper
def grant(s, group_cd: str, proc_menu_ref: str, level: str) -> None:
    """그룹 × 프로세스 메뉴(폴더) 권한. `level` `RW`·`R`·`r`, `-`나 빈 값이면 행을 지운다(부여 안 함)."""
    g = group(s, group_cd)
    m = proc_menu(s, proc_menu_ref)
    row = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
    if not level or level == "-":
        if row is not None:
            s.delete(row)
            s.flush()
        return
    rw, rd, xl, pr = _bits(level)
    if row is None:
        row = SyGroupMenuAuth(group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq)
        s.add(row)
    _set(row, can_rw=rw, can_read=rd, can_excel=xl, can_print=pr)
    s.flush()


@seed_helper
def grant_except(s, program_id: str, level: str, *, group_cd: str | None = None, worker_seq: int | None = None) -> None:
    """화면 예외(`sy_prog_except`). 그룹 예외는 `group_cd`, 사용자 예외는 `worker_seq`(둘 중 하나).
    `level` `RW`·`R`·`r`·`-`(모두 끔). 빈 값이나 None이면 예외 행을 지운다(폴더 값으로 돌아감)."""
    if (group_cd is None) == (worker_seq is None):
        raise ValueError("group_cd와 worker_seq 중 하나만 줍니다.")
    p = program(s, program_id)
    gseq = group(s, group_cd).group_seq if group_cd else None
    q = select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq)
    q = q.where(SyProgExcept.group_seq == gseq) if gseq else q.where(SyProgExcept.worker_seq == worker_seq)
    row = s.scalars(q).first()
    if not level:
        if row is not None:
            s.delete(row)
            s.flush()
        return
    rw, rd, xl, pr = _bits(level)
    if row is None:
        row = SyProgExcept(program_seq=p.program_seq, group_seq=gseq, worker_seq=worker_seq)
        s.add(row)
    _set(row, can_rw=rw, can_read=rd, can_excel=xl, can_print=pr)
    s.flush()


@seed_helper
def add_func(s, func_cd: str, name: str, kind: str, owner_doc: str, *, program_id: str | None = None,
             use_yn: bool = True, remark: str | None = None) -> SyFunc:
    """기능(8.2절). `kind` `SCR`(관리 화면 버튼)·`POP`. 관리 화면 버튼의 `Action(action_cd=기능코드)`가 이 행을 본다."""
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        f = SyFunc(func_cd=func_cd)
        s.add(f)
    _set(f, func_name=name, func_kind=kind, owner_doc=owner_doc,
         program_seq=program(s, program_id).program_seq if program_id else None, use_yn=use_yn, remark=remark)
    s.flush()
    return f


@seed_helper
def grant_func(s, group_cd: str, func_cd: str) -> None:
    """그룹 × 기능 권한. 이미 있으면 그대로."""
    g = group(s, group_cd)
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        raise LookupError(f"기능 '{func_cd}'이 없습니다(add_func 먼저).")
    if s.get(SyGroupFuncAuth, (g.group_seq, f.func_seq)) is None:
        s.add(SyGroupFuncAuth(group_seq=g.group_seq, func_seq=f.func_seq))
        s.flush()


@seed_helper
def add_data_auth(s, kind: str, *, group_cd: str | None = None, worker_seq: int | None = None,
                  plant_seq: int | None = None, read: bool = True, write: bool = False, max_grade: str | None = None,
                  remark: str | None = None) -> SyDataAuth:
    """데이터 권한 한 줄(8.3절). `kind` `공장`·`등급`. 공장 종류: `plant_seq` None = 모든 공장, `read`·`write`.
    등급 종류: `max_grade`(1511 이름이나 코드). 대상은 `group_cd`·`worker_seq` 중 하나.
    같은 (종류, 대상, 공장) 행이 있으면 고친다."""
    if (group_cd is None) == (worker_seq is None):
        raise ValueError("group_cd와 worker_seq 중 하나만 줍니다.")
    kcd = code("1527", kind, session=s)
    gseq = group(s, group_cd).group_seq if group_cd else None
    q = select(SyDataAuth).where(SyDataAuth.auth_kind == kcd, SyDataAuth.group_seq.is_(None) if gseq is None
                                 else SyDataAuth.group_seq == gseq,
                                 SyDataAuth.worker_seq.is_(None) if worker_seq is None
                                 else SyDataAuth.worker_seq == worker_seq)
    if kind == "공장":
        q = q.where(SyDataAuth.plant_seq.is_(None) if plant_seq is None else SyDataAuth.plant_seq == plant_seq)
    row = s.scalars(q).first()
    if row is None:
        row = SyDataAuth(auth_kind=kcd, group_seq=gseq, worker_seq=worker_seq)
        s.add(row)
    grade = None
    if max_grade:
        grade = max_grade if (len(max_grade) == 7 and max_grade.isdigit()) else code("1511", max_grade, session=s)
    if kind == "공장":
        _set(row, plant_seq=plant_seq, can_read=read or write, can_write=write, max_grade=None, remark=remark)
    else:
        _set(row, plant_seq=None, can_read=False, can_write=False, max_grade=grade, remark=remark)
    s.flush()
    return row


def _folder_groups(s, program_id: str) -> list[str]:
    """그 화면의 폴더에 권한이 있는 그룹코드."""
    p = program(s, program_id)
    if p.proc_menu_seq is None:
        return []
    for name, levels in MATRIX.items():
        if proc_menu(s, name).proc_menu_seq == p.proc_menu_seq:
            return [g for g, lv in zip(COLS, levels) if lv]
    return []


def run(s):
    for i, (cd, name, ext, pop, system, remark) in enumerate(GROUPS, start=1):
        add_group(s, cd, name, allow_ext=ext, pop_group=pop, is_system=system, sort_order=i, remark=remark)
    for menu, levels in MATRIX.items():
        for g, lv in zip(COLS, levels):
            if lv:
                grant(s, g, menu, lv)
    for pids, explicit, others_off in EXCEPTIONS:
        for pid in pids:
            for g, lv in explicit.items():
                grant_except(s, pid, lv, group_cd=g)
            if others_off:
                for g in _folder_groups(s, pid):
                    if g not in explicit and g != "SYSADMIN":
                        grant_except(s, pid, "-", group_cd=g)
    for cd, name, kind, pid, groups, remark in FUNCS:
        add_func(s, cd, name, kind, "01", program_id=pid, remark=remark)
        for g in groups:
            grant_func(s, g, cd)
    # 8.3절: 공장 — SYSADMIN·AUDIT·VIEWER 전체 읽기, 등급 — QAMGR·WELDENG 통제기술(그 밖은 행 없음 = 기본값)
    for g in ("SYSADMIN", "AUDIT", "VIEWER"):
        add_data_auth(s, "공장", group_cd=g, plant_seq=None, read=True, write=False, remark="8.3 전체 읽기")
    for g in ("QAMGR", "WELDENG"):
        add_data_auth(s, "등급", group_cd=g, max_grade="통제기술", remark="8.3")

