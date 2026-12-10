"""표준 WBS 템플릿 "HRSG 제작(납품기준)" (PMS 02 3.4절 표 47행) + 의존관계 55개.

표의 `ID`를 그대로 `ROWS`의 첫 값으로 둔다. 중압·저압 모듈(26~35)은 설계서가 "21~25와 같은 하위"라고 적어 고압 행에서 펼쳐 만든다
(자기 모듈 행 + 하위 4행, 선행의 모듈 안 번호는 5씩 밀린다).

- 선행 글자: `9+21` = 9번 FS + 지연 21일(3.4절 첫 설명), `9, 11` = 둘 다 선행.
- 기간 0인 행은 마일스톤이다(3.4절). 선행이 없는 말단(2번)은 시작 오프셋 0이다.
- 호기 펼침은 설계서가 `켬`으로 적은 행(18, 21, 26, 31, 36, 39, 40, 41, 45, 46)에만 켠다. 모듈 하위 행의 `(상위)`는 열을 켜지 않고
  펼침 수만 셈에 넣는다(`expand_count` 22 = 설계서 "펼침 행은 호기마다 22행").
- 지정 산출물 종류는 04의 `dv_kind`가 가리킨다. 04 seed가 이 표보다 뒤(400번대)에 돌아 지금은 `deliv_kind_seq`를 비운다.
  이름은 `DELIV_BY_TASK_NAME`에 남겨 두었고, 04 seed가 `link_template_deliv_kinds(s)`를 부르면 이름으로 연결한다(02 12절).
"""

from __future__ import annotations

import re

from sqlalchemy import inspect, select, text

from plant_common.codes import code

from ..models import PjType, WbStage, WbTemplate, WbTemplateDep, WbTemplateTask

ORDER = 240

TEMPLATE_NAME = "HRSG 제작(납품기준)"

# 설계서 3.4절의 STAGE 행과 그 아래 행의 부모 대응은 아래 `_build()`가 만든다.
# (ID, 작업명, 유형, 종류, 공정 구분, 기간, 선행 글자, 호기 펼침, 지정 산출물 종류)
_BASE = [
    (1, "착수", "STAGE", "", "", None, "", False, ""),
    (2, "착수 회의(Kick-off)", "TASK", "", "기타", 3, "", False, "회의록"),
    (3, "계약 사양 검토", "TASK", "주요", "설계", 14, "2", False, "사양 검토서"),
    (4, "기준 일정 수립", "TASK", "", "기타", 7, "3", False, ""),
    (5, "착수 검토(GR1)", "TASK", "Key", "기타", 0, "4", False, "착수 검토 보고서"),
    (6, "설계", "STAGE", "", "", None, "", False, ""),
    (7, "열·유동 설계(열정산)", "TASK", "주요", "설계", 21, "5", False, "열정산서"),
    (8, "강도 계산", "TASK", "", "설계", 14, "7", False, "강도계산서"),
    (9, "승인도면 작성·제출", "TASK", "주요", "설계", 21, "8", False, "승인도면"),
    (10, "발주처 도면 승인", "TASK", "", "설계", 0, "9+21", False, "도면 승인 회신"),
    (11, "제작도면 발행", "TASK", "", "설계", 28, "10", False, "제작도면"),
    (12, "설계 검토(GR2)", "TASK", "Key", "설계", 0, "11", False, "설계 검토 보고서"),
    (13, "조달", "STAGE", "", "", None, "", False, ""),
    (14, "튜브·핀튜브 발주", "TASK", "주요", "구매", 7, "9", False, ""),
    (15, "드럼·헤더 소재 발주", "TASK", "주요", "구매", 7, "9", False, ""),
    (16, "가공품(헤더 노즐) 발주", "TASK", "", "구매", 7, "11", False, ""),
    (17, "튜브·핀튜브 입고", "TASK", "", "구매", 0, "14+60", False, "입고 검사 성적서"),
    (18, "가공품 입고", "TASK", "", "구매", 0, "16+45", True, "입고 검사 성적서"),
    (19, "조달 점검(GR3)", "TASK", "Key", "구매", 0, "17, 18", False, ""),
    (20, "제작", "STAGE", "", "", None, "", False, ""),
]
# 고압 모듈(21) + 하위 22~25. 선행은 (고압 기준 번호). 중압·저압은 모듈 안 번호만 5·10씩 민다.
_MODULE = [
    (21, "고압 모듈", "모듈", "", "", None, "", True, ""),
    (22, "고압 튜브 벤딩·핀 가공", "TASK", "", "조립", 28, "11, 17", False, ""),
    (23, "고압 모듈 조립 (헤더 취부)", "TASK", "", "조립", 14, "22, 18+3", False, ""),
    (24, "고압 모듈 용접", "TASK", "주요", "용접", 57, "22", False, "용접 기록"),
    (25, "고압 모듈 비파괴검사(RT)", "TASK", "", "검사", 5, "23, 24+2", False, "NDE 보고서"),
]
_REST = [
    (36, "드럼 제작", "TASK", "주요", "용접", 45, "11, 15", True, "용접 기록"),
    (37, "제작 점검(GR4)", "TASK", "Key", "조립", 0, "25, 30, 35, 36", False, ""),
    (38, "검사·시험", "STAGE", "", "", None, "", False, ""),
    (39, "수압시험", "TASK", "주요", "검사", 5, "25+2, 30+2, 35+2, 36+2", True, "수압시험 성적서"),
    (40, "최종검사(발주처 입회)", "TASK", "", "검사", 3, "39", True, "최종검사 성적서"),
    (41, "도장·포장", "TASK", "", "조립", 10, "40", True, ""),
    (42, "데이터북 제출", "TASK", "주요", "검사", 14, "40", False, "데이터북"),
    (43, "출하 전 검사(GR5)", "TASK", "Key", "검사", 0, "41, 42", False, ""),
    (44, "출하·납품", "STAGE", "", "", None, "", False, ""),
    (45, "출하", "TASK", "", "출하", 0, "41", True, "출하 검사 기록"),
    (46, "현장 인도 확인", "TASK", "", "출하", 7, "45", True, "인수증"),
    (47, "납품 확인(GR6)", "TASK", "Key", "출하", 0, "46", False, ""),
]

STAGE_ROW_IDS = {1: "착수", 6: "설계", 13: "조달", 20: "제작", 38: "검사·시험", 44: "출하·납품"}


def _shift_preds(preds: str, shift: int) -> str:
    """모듈 안 번호(21~25)만 shift만큼 민다. 모듈 밖(11, 17, 18 등)은 그대로."""
    out = []
    for part in [p.strip() for p in preds.split(",") if p.strip()]:
        m = re.fullmatch(r"(\d+)(?:\+(\d+))?", part)
        n = int(m.group(1))
        if 21 <= n <= 25:
            n += shift
        out.append(f"{n}+{m.group(2)}" if m.group(2) else str(n))
    return ", ".join(out)


def build_rows() -> list[tuple]:
    """설계서 3.4절 표 47행을 ID 순서대로 돌려준다."""
    rows = list(_BASE)
    for shift, label in ((0, "고압"), (5, "중압"), (10, "저압")):
        for (i, name, typ, flag, proc, days, preds, exp, deliv) in _MODULE:
            rows.append((i + shift, name.replace("고압", label), typ, flag, proc, days, _shift_preds(preds, shift), exp, deliv))
    rows.extend(_REST)
    rows.sort(key=lambda r: r[0])
    assert [r[0] for r in rows] == list(range(1, 48))
    return rows


ROWS = build_rows()

# 작업명 → 지정 산출물 종류 이름(04 `dv_kind.kind_name`). 작업명은 템플릿 안에서 유일하다.
DELIV_BY_TASK_NAME = {r[1]: r[8] for r in ROWS if r[8]}


def parse_preds(preds: str) -> list[tuple[int, int]]:
    """`9+21, 11` → [(9, 21), (11, 0)]."""
    out = []
    for part in [p.strip() for p in preds.split(",") if p.strip()]:
        a, _, b = part.partition("+")
        out.append((int(a), int(b) if b else 0))
    return out


def parent_of(row_id: int) -> int | None:
    """작업 행의 상위 행 ID. STAGE는 PROJECT 바로 아래(None)다."""
    if row_id in STAGE_ROW_IDS:
        return None
    if row_id in (21, 26, 31):
        return 20
    for mod in (21, 26, 31):
        if mod < row_id <= mod + 4:
            return mod
    return max(i for i in STAGE_ROW_IDS if i < row_id)


def run(s):
    ttype = s.scalars(select(PjType).where(PjType.type_name == TEMPLATE_NAME)).one()
    if s.scalars(select(WbTemplate).where(WbTemplate.tmpl_name == TEMPLATE_NAME, WbTemplate.ver == 1)).first():
        return
    tmpl = WbTemplate(tmpl_name=TEMPLATE_NAME, ver=1, prev_tmpl_seq=None, type_seq=ttype.type_seq,
                      status_cd=code("2011", "사용", session=s), description="수주 → 설계 → 구매 → 제작 → 검사 → 출하 표준 공정",
                      task_count=len(ROWS), expand_count=0)
    s.add(tmpl)
    s.flush()
    stage_seq = {st.stage_name: st.stage_seq for st in s.scalars(select(WbStage))}
    tt_of: dict[int, int] = {}
    sort_in_parent: dict[int | None, int] = {}
    expand_rows = 0
    for (i, name, typ, flag, proc, days, preds, exp, deliv) in ROWS:
        par = parent_of(i)
        sort_in_parent[par] = sort_in_parent.get(par, 0) + 1
        leaf = typ == "TASK"
        row = WbTemplateTask(
            tmpl_seq=tmpl.tmpl_seq, parent_tt_seq=tt_of[par] if par else None, sort_no=sort_in_parent[par], task_name=name,
            task_type_cd=code("2004", typ, session=s), task_flag_cd=code("2005", flag, session=s) if flag else None,
            stage_seq=stage_seq[name] if typ == "STAGE" else None, proc_cd=code("2006", proc, session=s) if proc else None,
            dept_seq=None, plan_days=days if leaf else None, offset_days=0 if (leaf and not preds) else None,
            is_milestone=bool(leaf and days == 0), unit_expand_yn=exp, approver_rule=None, deliv_kind_seq=None)
        s.add(row)
        s.flush()
        tt_of[i] = row.tt_seq
    # 호기 펼침 행 수: 펼침을 켠 행과 그 하위(`(상위)`)
    for i in tt_of:
        r = ROWS[i - 1]
        top = r[7] or (parent_of(i) in (21, 26, 31))
        expand_rows += 1 if top else 0
    tmpl.expand_count = expand_rows
    fs = code("2007", "FS", session=s)
    for (i, *_rest) in ROWS:
        for pred_id, lag in parse_preds(ROWS[i - 1][6]):
            s.add(WbTemplateDep(tmpl_seq=tmpl.tmpl_seq, pred_tt_seq=tt_of[pred_id], succ_tt_seq=tt_of[i], dep_type_cd=fs, lag_days=lag))
    ttype.default_tmpl_seq = tmpl.tmpl_seq
    s.flush()


def link_template_deliv_kinds(s) -> int:
    """04의 `dv_kind`가 만들어진 뒤 템플릿 작업의 지정 산출물 종류(`deliv_kind_seq`)를 이름으로 연결한다(멱등). 연결한 행 수를 돌려준다.

    `dv_kind` 테이블이 없으면 0이다. 04 seed가 산출물 종류를 넣은 직후 한 번 부른다.
    """
    if not inspect(s.connection()).has_table("dv_kind"):
        return 0
    kinds = {r[1]: r[0] for r in s.execute(text("SELECT kind_seq, kind_name FROM dv_kind"))}
    n = 0
    for tt in s.scalars(select(WbTemplateTask).join(WbTemplate, WbTemplate.tmpl_seq == WbTemplateTask.tmpl_seq)
                        .where(WbTemplate.tmpl_name == TEMPLATE_NAME, WbTemplate.ver == 1)):
        want = kinds.get(DELIV_BY_TASK_NAME.get(tt.task_name, ""))
        if want is not None and tt.deliv_kind_seq != want:
            tt.deliv_kind_seq = want
            n += 1
    s.flush()
    return n

