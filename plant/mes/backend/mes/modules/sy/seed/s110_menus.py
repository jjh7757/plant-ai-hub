"""프로세스 메뉴(= 업무 메뉴의 폴더)와 01의 화면, 프로세스 메뉴 그림 (MES 개요 2.2절, 01 2절·4.1절).

- 프로세스메뉴ID는 설계서가 정하지 않아 `MES-…`로 정했다(01 12절). 다른 문서는 ID나 이름(`[MES] 현장공정`)으로 가리킨다.
- `sy_program.api_prefix` = `{주소 약칭}/{화면 ID}`(화면 틀이 `/api/v1/mes` 뒤에 붙인다). POP 화면은 비운다.
- 업무 메뉴의 화면 목록은 `sy_program.proc_menu_seq`로 만든다(MES `sy_proc_menu_item`에는 ERP의 `업무메뉴표시` 칸이 없다).
  `sy_proc_menu_item`은 프로세스 메뉴 그림 요소만 담는다(6.2절). 요소 종류는 `화면`·`판단`·`연결`.

다른 문서는 자기 seed에서 `add_program(s, "02-03", "작업지시관리", "[MES] 현장공정", "입력", 1, module="wo")`,
`add_menu_item(s, "[MES] 현장공정", "02-03 작업지시관리", program_id="02-03", x=…, y=…, links=[…])`로 더한다.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select

from plant_common.codes import code

from ..models import SyProcMenu, SyProcMenuItem, SyProgram
from .s100_codes import _set, seed_helper

ORDER = 110

# (ID, 이름, 담당 문서) — 개요 2.2절 순서
PROC_MENUS = [
    ("MES-BAS", "[MES] 기본정보", "01"),
    ("MES-WO", "[MES] 현장공정", "02"),
    ("MES-MAT", "[MES] 자재식별", "03"),
    ("MES-WELD", "[MES] 용접관리", "04"),
    ("MES-QI", "[MES] 현장검사", "05"),
    ("MES-TRACE", "[MES] 추적·데이터북", "06"),
    ("MES-IF", "[MES] 연동관리", "01"),
]

BAS, IFM = "[MES] 기본정보", "[MES] 연동관리"

# 01 2절 표: (화면 ID, 화면 이름, 폴더, 종류(1528), 차수, 주소 약칭). 약칭은 9.4절·구현 안내 2절(01 12절)
PROGRAMS = [
    ("01-01", "로그인", None, "처리", 1, "sy"),
    ("01-02", "공장정보", BAS, "입력", 1, "md"),
    ("01-03", "작업반등록", BAS, "입력", 1, "md"),
    ("01-04", "조업시간등록", BAS, "입력", 1, "md"),
    ("01-05", "작업자등록", BAS, "입력", 1, "md"),
    ("01-06", "POP단말등록", BAS, "입력", 1, "sy"),
    ("01-07", "사용자등록", BAS, "입력", 1, "sy"),
    ("01-08", "사용자그룹등록", BAS, "입력", 1, "sy"),
    ("01-09", "그룹별권한등록", BAS, "입력", 1, "sy"),
    ("01-10", "데이터권한등록", BAS, "입력", 1, "sy"),
    ("01-11", "사용자로그인정책", BAS, "설정", 1, "sy"),
    ("01-12", "코드관리", BAS, "입력", 1, "sy"),
    ("01-13", "업무별외부키생성정의등록", BAS, "입력", 1, "sy"),
    ("01-14", "환경설정", BAS, "설정", 1, "sy"),
    ("01-15", "품목정보조회", BAS, "조회", 1, "md"),
    ("01-16", "공정정보조회", BAS, "조회", 1, "md"),
    ("01-17", "품질정보조회", BAS, "조회", 1, "md"),
    ("01-18", "조직·거래처·창고조회", BAS, "조회", 1, "md"),
    ("01-19", "표준류등록", BAS, "입력", 1, "md"),
    ("01-20", "도면등록", BAS, "입력", 1, "md"),
    ("01-21", "문서열람기록조회", BAS, "조회", 1, "sy"),
    ("01-22", "첨부파일조회", BAS, "조회", 1, "sy"),
    ("01-23", "알림함", None, "조회", 1, "nt"),
    ("01-24", "알림설정", BAS, "설정", 1, "nt"),
    ("01-25", "감사기록조회", BAS, "조회", 1, "sy"),
    ("01-26", "예약작업등록", BAS, "설정", 1, "sy"),
    ("01-27", "기준정보엑셀업로드", BAS, "처리", 2, "sy"),
    ("01-28", "사용자별권한조회", BAS, "조회", 2, "sy"),
    ("01-29", "프로세스메뉴등록", BAS, "설정", 2, "sy"),
    ("01-30", "연동계정등록", IFM, "입력", 1, "if"),
    ("01-31", "작업처리결과모니터링", IFM, "조회", 1, "if"),
    ("01-32", "연동대기열조회", IFM, "처리", 1, "if"),
    ("01-33", "연동내역조회", IFM, "조회", 1, "if"),
    ("01-34", "기준정보수신현황", IFM, "조회", 1, "md"),
    ("P01-01", "단말 시작", None, "POP", 1, None),
    ("P01-02", "작업자 로그인", None, "POP", 1, None),
    ("P01-03", "PIN 변경", None, "POP", 1, None),
    ("P01-04", "문서 뷰어", None, "POP", 1, None),
]

# 4.1절 그림. (표시명, 종류, 화면 ID, 대상 프로세스 메뉴, x, y, 화살표가 가는 요소들의 표시명)
FIG_BAS = [
    ("ERP 기준정보 수신(IF-MES-01)", "연결", None, None, 0, 160,
     ["01-15 품목정보조회", "01-16 공정정보조회", "01-17 품질정보조회", "01-18 조직·거래처·창고조회", "01-02 공장정보",
      "01-03 작업반등록", "01-05 작업자등록"]),
    ("01-15 품목정보조회", "화면", "01-15", None, 260, 0, []),
    ("01-16 공정정보조회", "화면", "01-16", None, 420, 0, []),
    ("01-17 품질정보조회", "화면", "01-17", None, 580, 0, []),
    ("01-18 조직·거래처·창고조회", "화면", "01-18", None, 740, 0, []),
    ("01-02 공장정보", "화면", "01-02", None, 260, 100, ["01-04 조업시간등록"]),
    ("01-04 조업시간등록", "화면", "01-04", None, 420, 100, []),
    ("01-03 작업반등록", "화면", "01-03", None, 260, 180, ["01-06 POP단말등록"]),
    ("01-06 POP단말등록", "화면", "01-06", None, 420, 180, ["P01-01 단말 시작"]),
    ("P01-01 단말 시작", "화면", "P01-01", None, 580, 180, []),
    ("01-05 작업자등록", "화면", "01-05", None, 260, 260, ["P01-02 작업자 로그인", "01-07 사용자등록"]),
    ("P01-02 작업자 로그인", "화면", "P01-02", None, 420, 260, []),
    ("01-07 사용자등록", "화면", "01-07", None, 420, 340, ["01-08 사용자그룹등록"]),
    ("01-08 사용자그룹등록", "화면", "01-08", None, 580, 340, ["01-09 그룹별권한등록", "01-10 데이터권한등록"]),
    ("01-09 그룹별권한등록", "화면", "01-09", None, 740, 320, []),
    ("01-10 데이터권한등록", "화면", "01-10", None, 740, 380, []),
    ("01-19 표준류등록", "화면", "01-19", None, 0, 460, ["P01-04 문서 뷰어"]),
    ("01-20 도면등록", "화면", "01-20", None, 0, 540, ["P01-04 문서 뷰어"]),
    ("P01-04 문서 뷰어", "화면", "P01-04", None, 260, 500, ["01-21 문서열람기록조회"]),
    ("01-21 문서열람기록조회", "화면", "01-21", None, 420, 500, []),
    ("01-11 사용자로그인정책", "화면", "01-11", None, 0, 640, []),
    ("01-12 코드관리", "화면", "01-12", None, 160, 640, []),
    ("01-13 업무별외부키생성정의등록", "화면", "01-13", None, 320, 640, []),
    ("01-14 환경설정", "화면", "01-14", None, 480, 640, []),
    ("01-24 알림설정", "화면", "01-24", None, 640, 640, []),
    ("01-26 예약작업등록", "화면", "01-26", None, 800, 640, []),
    ("01-25 감사기록조회", "화면", "01-25", None, 0, 720, []),
    ("01-22 첨부파일조회", "화면", "01-22", None, 160, 720, []),
]

FIG_IF = [
    ("01-30 연동계정등록", "화면", "01-30", None, 0, 0, ["ERP 호출(/if/v1/mes/…)"]),
    ("ERP 호출(/if/v1/mes/…)", "연결", None, None, 160, 0, ["받는 처리 결과"]),
    ("받는 처리 결과", "판단", None, None, 320, 0, ["01-33 연동내역조회", "01-32 연동대기열조회"]),
    ("01-31 작업처리결과모니터링", "화면", "01-31", None, 0, 120,
     ["01-33 연동내역조회", "01-32 연동대기열조회", "01-34 기준정보수신현황"]),
    ("01-33 연동내역조회", "화면", "01-33", None, 480, 0, []),
    ("01-32 연동대기열조회", "화면", "01-32", None, 480, 120, []),
    ("01-34 기준정보수신현황", "화면", "01-34", None, 480, 240, []),
]


def proc_menu(s, ref: str | None) -> SyProcMenu | None:
    """프로세스 메뉴를 ID(`MES-WO`)나 이름(`[MES] 현장공정`)으로 찾는다. 없으면 LookupError."""
    if ref is None:
        return None
    m = s.scalars(select(SyProcMenu).where((SyProcMenu.proc_menu_cd == ref) | (SyProcMenu.proc_menu_name == ref))).first()
    if m is None:
        raise LookupError(f"프로세스 메뉴 '{ref}'이 없습니다.")
    return m


def program(s, program_id: str) -> SyProgram:
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()
    if p is None:
        raise LookupError(f"화면 '{program_id}'이 sy_program에 없습니다.")
    return p


@seed_helper
def add_proc_menu(s, proc_menu_cd: str, name: str, owner_doc: str, *, sort_order: int | None = None) -> SyProcMenu:
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_cd == proc_menu_cd)).first()
    if m is None:
        m = SyProcMenu(proc_menu_cd=proc_menu_cd, use_yn=True)
        s.add(m)
    _set(m, proc_menu_name=name, owner_doc=owner_doc, sort_order=sort_order or 0)
    s.flush()
    return m


@seed_helper
def add_program(s, program_id: str, name: str, proc_menu_ref: str | None, kind: str, phase: int = 1, *,
                module: str | None = None, owner_doc: str | None = None, ext_access: bool | None = None,
                data_auth_kinds: str | None = None) -> SyProgram:
    """화면 한 줄. `kind`는 1528 이름(입력·조회·처리·설정·POP).

    - 관리 화면은 `module`(주소 약칭: `wo`, `pp`, `mt` …)을 반드시 준다. `api_prefix` = `{module}/{program_id}`,
      `route` = `/s/{program_id}`(화면 틀의 `#/s/{화면 ID}`).
    - POP 화면(`P03-01` 등)은 `api_prefix`가 없고 `route` = `/pop`, `ext_access` 기본 참(01 8.1절 끝).
    - `owner_doc` 기본값은 화면 ID의 문서 번호.
    """
    pop = kind == "POP"
    if not pop and not module:
        raise ValueError(f"{program_id}: 관리 화면은 module(주소 약칭)을 적어야 합니다.")
    doc = owner_doc or program_id.lstrip("P")[:2]
    menu = proc_menu(s, proc_menu_ref)
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()
    if p is None:
        p = SyProgram(program_id=program_id, use_yn=True)
        s.add(p)
    _set(p, program_name=name, proc_menu_seq=menu.proc_menu_seq if menu else None,
         screen_kind=code("1528", kind, session=s), owner_doc=doc,
         route="/pop" if pop else f"/s/{program_id}", api_prefix=None if pop else f"{module}/{program_id}",
         ext_access=pop if ext_access is None else ext_access, data_auth_kinds=data_auth_kinds, phase=phase)
    s.flush()
    return p


@seed_helper
def add_menu_item(s, proc_menu_ref: str, disp_name: str, *, program_id: str | None = None, elem_kind: str = "화면",
                  target_proc_menu: str | None = None, x: int = 0, y: int = 0,
                  links: Sequence[int | str] | None = None) -> SyProcMenuItem:
    """프로세스 메뉴 그림 요소 하나. 같은 표시명의 요소가 있으면 고친다.

    `links`: 화살표가 가는 요소들 — 같은 프로세스 메뉴의 요소 순번(int)이나 표시명(str). 표시명은 이미 넣은 요소여야 한다
    (서로 가리키는 그림은 요소를 먼저 넣고 화살표를 나중에 다시 부른다). `link_to_serl`에는 순번을 쉼표로 이어 둔다.
    """
    m = proc_menu(s, proc_menu_ref)
    it = s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq,
                                                SyProcMenuItem.disp_name == disp_name)).first()
    if it is None:
        serl = int(s.scalar(select(func.max(SyProcMenuItem.serl))
                            .where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq)) or 0) + 1
        it = SyProcMenuItem(proc_menu_seq=m.proc_menu_seq, serl=serl, sort_order=serl)
        s.add(it)
    tgt = proc_menu(s, target_proc_menu)
    serls = []
    for ln in links or []:
        if isinstance(ln, int):
            serls.append(ln)
            continue
        to = s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq,
                                                    SyProcMenuItem.disp_name == ln)).first()
        if to is None:
            raise LookupError(f"'{proc_menu_ref}' 그림에 요소 '{ln}'이 아직 없습니다.")
        serls.append(to.serl)
    _set(it, disp_name=disp_name, elem_kind=elem_kind,
         program_seq=program(s, program_id).program_seq if program_id else None,
         target_proc_menu_seq=tgt.proc_menu_seq if tgt else None,
         link_to_serl=",".join(str(n) for n in serls) if serls else None, pos_x=x, pos_y=y)
    s.flush()
    return it


def link_serls(link_to_serl: str | None) -> list[int]:
    """`link_to_serl`(순번을 쉼표로) → 요소 순번 목록."""
    return [int(t) for t in (link_to_serl or "").split(",") if t.strip().isdigit()]


def run(s):
    for i, (cd, name, doc) in enumerate(PROC_MENUS, start=1):
        add_proc_menu(s, cd, name, doc, sort_order=i)
    for pid, name, menu, kind, phase, module in PROGRAMS:
        add_program(s, pid, name, menu, kind, phase, module=module, owner_doc="01")
    for menu, fig in ((BAS, FIG_BAS), (IFM, FIG_IF)):
        for disp, kind, pid, target, x, y, _links in fig:  # 요소를 먼저 다 넣고
            add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, target_proc_menu=target, x=x, y=y)
        for disp, kind, pid, target, x, y, links in fig:  # 화살표를 잇는다
            if links:
                add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, target_proc_menu=target, x=x, y=y,
                              links=links)
