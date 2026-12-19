"""시연 시나리오의 날짜를 한 달 앞당긴다(2026-12-19, 시나리오 "오늘" 2027-01-19 → 2026-12-19).

시나리오는 2026-03 ~ 2027-01이고 seed는 날짜를 고정해 넣는다(`plant/docs/시연-자료-대조.md` 2절). 날짜를 n일 옮기면 원가연월(`202612`)·
월 결산·기간 보고의 달 경계가 깨지므로 **달 단위로 한 달 뺀다**. 날(day)이 대상 달에 없으면 그 달 마지막 날로 자른다(03-31 → 02-28).
번호에 든 날짜(`HRS-260302-001`, `202612160001`, `GW20261118-000007`)와 연월(`202612`)도 같은 규칙으로 옮겨야 서로 맞는다.

저장소 루트에서(표준 라이브러리만 쓴다)::

    python plant/tools/rebase_dates.py                 # 바꿀 것만 센다(파일은 쓰지 않는다)
    python plant/tools/rebase_dates.py --apply         # 파일을 고친다
    python plant/tools/rebase_dates.py --report R.txt  # 모양·파일별 개수, 남긴 실제 날짜, 자른 날짜를 R.txt에 쓴다

## 파일과 방식 (`MODES`, 위에서 처음 맞는 것)

- `skip`: 실제 날짜의 기록(실습망 조사·체험 기록, 실측 결과, 레드팀, 지식 검색 평가, 개발 연락 문서·변경 기록), 잠금 파일, 실습망.
- `full`: 네 업무 시스템(ERP·PMS·MES·그룹웨어)과 견본 도구. 2025-01-01 ~ 2028-12-31의 날짜를 모두 옮긴다.
- `jan`: 허브·공용·에이전트·시연 서버·운영 도구. 실제 개발 날짜(2026-12-04 ~ 12-19)와 섞여 있어 2026-12-20 이후의 날짜만 옮긴다.

## 옮기는 모양 (`RULES`)

| 이름 | 예 | 비고 |
|---|---|---|
| `iso` | `2027-01-19`, `2027-01-19T09:00` | 시각은 그대로. `@` 뒤(실제 기준일)는 옮기지 않는다 |
| `ym` | `2027-01` | |
| `tuple` | `date(2027, 1, 19)`, `(2026, 12, 15)` | `(` 바로 뒤의 연·월·일 세 정수 |
| `num8` | `20270118`, `GW20261118-000007`, `PU20270118-1` | 앞 두 글자가 `TO`(시험의 출고 번호)면 날짜가 아니다 |
| `num12` | `202612160001`, `WR202701160007` | 날짜 8자리 + 일련 4자리 |
| `ym6` | `202612`, `"202701"` | 연월 6자리 |
| `yymmdd` | `HRS-260302-001`, `D-HRS260302-HPSH-001` | 프로젝트 번호(`(D)-(A)-(B)`, YYMMDD) |
| `year_id` | `NCR-2027-0031`, `QI-2027-00118` | `YYYY` 번호. 1월분이므로 2027 → 2026(`full`만) |
| `ko_ym` | `2027년 1월` | |

| `mmdd`·`ko_m`·`ko_md` | `12-18`, `12월`, `1월 19일` | 연도 없는 날짜. **시연 자료 파일**(`DEMO_FILE`)에서만. 1·2월은 2027년, 3~12월은 2026년으로 본다 |

날 맞추기(`shift`): 말일은 말일로(04-30 → 03-31), 31일 달 → 30일 달은 27일부터 하루 더 당기고(12-30 → 11-29, 12-31 → 11-30),
그 밖에는 같은 날이고 대상 달에 없으면 마지막 날로 자른다(03-29·30·31 → 02-28). 요일 표시 `2027-01-19 (화)`는 새 요일로 고친다.

`full` 파일의 주석·docstring·Markdown 줄에서는 실제 개발 날짜(2026-12-04 ~ 12-19)를 남긴다: 날짜 바로 뒤가 `)`·`,` 또는
"반영·추가·구현·확인·실측·배포·세션…" 같은 개발 기록의 말이면 실제 날짜로 본다(`REAL_AFTER`). 못 가르는 줄은 `FORCE_KEEP`·`FORCE_SHIFT`.
월-일 조각은 화면 번호(`01-16 공정약명`)와 가른다(`SCREEN_AFTER`). 남긴 것·옮긴 것은 보고서에 모두 적는다.

**한 번만 돌린다.** 다시 돌리면 또 한 달 당긴다(그래서 `--apply`는 `erp/backend/demo.env`가 이미 2026-12-18이면 멈춘다).
2026-12-19에 돌린 뒤 한 일: `--task-keys`(시연 작업 키 `uuid5(plant-demo/{프로젝트번호}/{WBS번호})`를 새 프로젝트 번호로 다시 계산.
번호가 `HRS-260302-001` → `HRS-260202-001`로 바뀌어 견본의 키가 어긋난다), `python plant/tools/refresh_fixtures.py --until-stable`(견본 다시 뽑기),
시험을 돌려 손으로 맞춘 곳(커밋 기록). 단위 시험(시연 seed를 읽지 않는 것)은 옮기지 않았다: 자기 날짜로 자기 자료를 만들어 보므로
옮길 까닭이 없고, 옮기면 해 넘김·요일·말일을 보는 시험의 뜻이 바뀐다. 시연 seed 값에 기대어 실패한 단위 시험은 그 값만 손으로 맞췄다
(프로젝트 번호 `HRS-260302-001` → `HRS-260202-001`, `NCR-2027-0031` → `NCR-2026-0031`, 기본 seed의 시작일 2026-03-02 → 2026-02-02 등).
MES의 seed 확인 시험 몇 개(`md/test_seed.py` 등)와 PMS `sy/test_demo_org_seed.py`는 이 도구를 `--only`로 돌렸다.
PMS 시험 전체를 이 도구로 옮겨 보았더니(2026-12-19) 보고차수(ISO 주)·작업일 계산 시험이 깨져서 되돌렸다.
"""

from __future__ import annotations

import argparse
import calendar
import collections
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANT = HERE.parent
REPO = PLANT.parent

FULL_LO, HI = date(2025, 1, 1), date(2028, 12, 31)
JAN_LO = date(2026, 12, 20)
KEEP = {date(2025, 12, 29)}  # PMS 보고주기 시작일(월요일이어야 한다). 한 달 빼면 요일이 깨진다

# (경로 정규식(plant/ 기준), 방식). 위에서 처음 맞는 것.
MODES: list[tuple[str, str]] = [
    (r"(^|/)(uv\.lock|package-lock\.json)$|(^|/)(node_modules|dist|\.venv)/", "skip"),
    (r"\.(png|jpg|jpeg|gif|pdf|woff2?|ico|gguf|bin|db|sqlite)$", "skip"),
    (r"^hub/demo/(investigations|drills)/", "skip"),  # 실습망에서 실제 시각에 만든 기록(실을 때 시각을 그대로 둔다·지금으로 옮긴다)
    (r"^agents/incident/trial/|^agents/redteam/|^tools/kb/|\.jsonl$|/eval/results/", "skip"),  # 실측·레드팀·지식 검색 평가
    (r"^(netlab|vdilab|corelab|infra|rtread)/", "skip"),  # 실습망·인프라·RT 판독(무작위 씨앗 20270118은 날짜가 아니다)
    (r"^adlab/(org\.toml|tools/verify\.py)$", "jan"),  # 송지호 계약 끝(ERP와 같은 값)
    (r"^adlab/", "skip"),
    (r"^showcase/(gear|llama|bedrock|backupd)/", "skip"),
    # 개발 연락·기록 문서(그때의 값으로 남긴다)
    (r"(^|/)(NEEDS|연동-요청|구현-안내|백엔드-약속|IF-MES-01-본문|THIRD_PARTY)\.md$", "skip"),
    (r"^docs/(공용-변경-기록|실연동-점검|병렬-구현-규칙|화면-정의-규격)\.md$|^구현-공통-지시\.md$", "skip"),
    (r"^tools/rebase_dates\.py$", "skip"),
    (r"^(erp|pms|mes|gw)/", "full"),
    (r"^tools/(refresh_fixtures|export_if_fixture|live_e2e|live_ai_demo|live_run|live_check|live_check_mssql|pair_systems)\.py$", "full"),
    (r"^docs/시연-자료-대조\.md$", "full"),
    (r"^(hub|ui|common|agents|showcase|ops)/", "jan"),
    (r"^docs/", "skip"),
    (r"", "skip"),
]
_MODES = [(re.compile(p), m) for p, m in MODES]

TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".md", ".toml", ".env", ".sh", ".yml", ".yaml", ".html", ".txt",
            ".sql", ".cfg", ".ini", ".csv", ".css", ".ps1", ""}


def mode_of(rel: str) -> str:
    for rx, m in _MODES:
        if rx.search(rel):
            return m
    return "skip"


def shift(d: date) -> tuple[date, bool]:
    """한 달 앞당긴다. (새 날짜, 같은 날(day)이 아닌가).

    1. 말일은 말일로 간다(04-30 → 03-31, 12-31 → 11-30). 월 결산·달마다 말일에 도는 작업·`~ 말일` 기간이 그대로 달의 끝이다.
    2. 31일 달 → 30일 달(5·7·10·12월)은 27일부터 하루 더 당긴다(27 → 26, 30 → 29). 30일과 31일이 둘 다 30일로 겹치면
       같은 날의 번호(`WR202612300001`·`WR202612310001`)가 부딪친다. 대신 26일과 27일이 겹친다(시나리오의 12-26·27은 주말이고 거의 비어 있다).
    3. 그 밖에는 같은 날(day)이고, 대상 달에 없는 날은 그 달 마지막 날로 자른다(03-29·30 → 02-28).
    """
    y, m = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    src_last = calendar.monthrange(d.year, d.month)[1]
    last = calendar.monthrange(y, m)[1]
    if d.day == src_last:
        return date(y, m, last), d.day != last
    if src_last == 31 and last == 30 and d.day >= 27:
        return date(y, m, d.day - 1), True
    return date(y, m, min(d.day, last)), d.day > last


def shift_ym(y: int, m: int) -> tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def _mkdate(y, m, d) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


COLLIDE: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)  # (모양, 새 값) → 원래 값별 개수


class Ctx:
    def __init__(self, rel: str, mode: str):
        self.rel, self.mode = rel, mode
        self.lo = FULL_LO if mode == "full" else JAN_LO
        self.counts: collections.Counter = collections.Counter()
        self.kept: list[str] = []  # 실제 날짜로 보고 남긴 것
        self.dec_shifted: list[str] = []  # 주석에서 옮긴 2026-12-04~19(검토용)
        self.clipped: list[str] = []
        self.lineno = 0
        self.line = ""
        self.demo = mode == "full" and bool(DEMO_FILE.search(rel))
        self.mmdd: list[str] = []

    def in_range(self, d: date) -> bool:
        return self.lo <= d <= HI and d not in KEEP

    def ym_in_range(self, y: int, m: int) -> bool:
        if self.mode == "full":
            return FULL_LO.year <= y <= HI.year
        return (y, m) >= (2027, 1) and y <= HI.year

    def note_clip(self, old: str, new: str):
        self.clipped.append(f"{self.rel}:{self.lineno}: {old} -> {new}")


REAL_AFTER = re.compile(
    r"^(\)|,|에 더함|부터|까지는| 2차| 수정| 행|에 구현|\s*(반영|추가|구현|작성|더함|더했|NULL|현재|연결|통일|갱신|정함|정했|주 세션|MES|ERP|PMS|그룹웨어|세션|확인|실측|로컬|배포|결정|"
    r"사용자|알림|커밋|기준 정리|첫|밤|오후|오전|AWS|고침|고쳤|바꿈|바꿨|합침|합쳤|겪|시험|점검|조사|레드팀|기록))")
DEV_LO, DEV_HI = date(2026, 12, 4), date(2026, 12, 19)
# 위 규칙이 못 가르는 줄(경로 정규식, 줄에 든 글): KEEP은 실제 날짜라 남기고 SHIFT는 시나리오 날짜라 옮긴다.
FORCE_KEEP = [
    (r"docs/시연-자료-대조\.md$", "11월에 실은 것"), (r"d72_opening\.py$", "더해졌다, 2026-12-11"),
    (r"erp/demo/peer\.py$", "2026-12-11까지는"), (r"pms_budget\.py$", "PMS 요청, 2026-12-10"),
    (r"qc/models\.py$", "6.2절, 2026-12-09"), (r"FrmWQCProcInspItem\.py$", "6.2절 2026-12-09"),
    (r"test_co_base\.py$", "설계서 대조 검토, 2026-12-10"), (r"test_demo_3b\.py$", "(MES, 2026-12-11)"),
    (r"test_pu_base\.py$", "(첨부 2026-12-11)"), (r"s710_base\.py$", "API 묶음에서 맞춤"),
    (r"ifm/inbound\.py$", "2026-12-11)"), (r"ifm/services\.py$", "2026-12-11)"),
    (r"insp_services\.py$", "12절 2026-12-10 행"), (r"insp_services\.py$", "닫는다 — 2026-12-10"),
    (r"print_api\.py$", "검사 기록 에이전트, 2026-12-09"), (r"qi/services\.py$", "등록(2026-12-09)"),
    (r"qi/services\.py$", "2026-12-09 `trv_services"), (r"attach_guard\.py$", "12절 2026-12-10"),
    (r"sy/models\.py$", "사람 변경만 남게. 2026-12-09"), (r"tests/conftest\.py$", "에이전트 2026-12-09"),
    (r"qi/helpers\.py$", "검사 기록 에이전트, 2026-12-09"), (r"wd/test_services\.py$", "2026-12-09에 구현"),
    (r"wo/helpers\.py$", "에이전트 2026-12-09"), (r"test_demo_seed\.py$", "(2026-12-11: 13:02 시작)"),
    (r"delivery_in\.py$", "2026-12-09 `plant-erp`"), (r"mf/services\.py$", "(2026-12-09 제조확장"),
    (r"erp_actual\.py$", "ERP 구현, 2026-12-09"), (r"live_ai_demo\.py$", " 수정, S"), (r"live_ai_demo\.py$", " 수정)"),
]
FORCE_SHIFT = [(r"test_demo_today\.py$", "(예: 2026-12-11)"), (r"docs/시연-자료-대조\.md$", "2026-11을 확정으로(2026-12-04")]

ISO = re.compile(r"(?<![\d.])(\d{4})-(\d{2})-(\d{2})(?!\d)")
YM = re.compile(r"(?<![\d.@-])(\d{4})-(\d{2})(?![\d]|-\d)")
TUPLE = re.compile(r"(?<=\()(\s*)(\d{4})(,\s*)(\d{1,2})(,\s*)(\d{1,2})(?=\s*[,)])")
NUM = re.compile(r"(?<!\d)(\d{8})(\d{4})?(?!\d)")
YM6 = re.compile(r"(?<!\d)(\d{4})(\d{2})(?!\d)")
YYMMDD = re.compile(r"((?<![A-Za-z])(?:HRS|BLR|PO)-|(?<=-)(?:HRS|BLR))(\d{2})(\d{2})(\d{2})(?=-)")
YEAR_ID = re.compile(r"(?<![A-Za-z])([A-Z]{2,5})-2027-(\d{2,6})(?!\d)")
KO_YM = re.compile(r"(\d{4})년 ?(\d{1,2})월(?: ?(\d{1,2})일)?")


def comment_start(rel: str, line: str, state: dict) -> int:
    """이 줄에서 주석·문서가 시작하는 위치(없으면 len). Markdown은 0. Python docstring 안이면 0."""
    ext = Path(rel).suffix
    if ext in (".md", ".txt"):
        return 0
    if ext == ".json":
        return len(line)
    s = line.lstrip()
    if ext == ".py":
        n = line.count('"""') + line.count("'''")
        was = state.get("doc", False)
        if n % 2 == 1:
            state["doc"] = not was
        if was or n:
            return 0
    if ext in (".ts", ".tsx", ".js", ".mjs"):
        if s.startswith(("//", "*", "/*")):
            return 0
        i = line.find(" //")
        return i if i >= 0 else len(line)
    if s.startswith("#"):
        return 0
    # 따옴표 밖의 " #"
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#" and i > 0 and line[i - 1] in " \t":
            return i
    return len(line)


WD = "월화수목금토일"
WEEKDAY = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(\s?)\(([월화수목금토일])\)")
DEMO_FILE = re.compile(r"(^|/)demo/|/demo\.py$|demo_util\.py$|seed/s\d+_demo|_demo[_.]|demo_fixture/|/fixture/|tests/demo/|test_demo|시연-자료-대조\.md$")
KO_MD = re.compile(r"(?<![\d~+])(?<!년 )(?<!년)(1[0-2]|[1-9])월(?:( ?)([1-3]?\d)일)?(?![\d~])")
MMDD = re.compile(r"(?<![\w./:~-])(0[1-9]|1[0-2])-([0-3]\d)(?![\d-])")


SCREEN_AFTER = re.compile(r"\s?(공정약명|공정품명|실적조회|작업자별|일별|을 실제 로그인|`확정일`|검사원 자격|계측기|교정 기록|개인문서함|화면|현황|"
                          r"이동표|점검 결과|팀 구성|PMO 지정|편집|변경비교|왼쪽 시트|의 사람 변경|진행 현황|검사성적서)")


def _scen_year(month: int) -> int:
    """연도 없는 시나리오 날짜의 해: 1·2월은 2027년, 3~12월은 2026년(시나리오 2026-03 ~ 2027-02)."""
    return 2027 if month <= 2 else 2026


def _fix_weekdays(text: str, c: Ctx) -> str:
    def one(m: re.Match) -> str:
        d = _mkdate(m.group(1), m.group(2), m.group(3))
        if d is None or WD[d.weekday()] == m.group(5):
            return m.group(0)
        c.counts["weekday"] += 1
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}{m.group(4)}({WD[d.weekday()]})"
    return WEEKDAY.sub(one, text)


def _demo_text(line: str, c: Ctx) -> str:
    """시연 자료 파일의 연도 없는 날짜: `12-18`(월-일)과 한글 `12월`·`1월 19일`."""
    def mmdd(m: re.Match) -> str:
        mo, dd = int(m.group(1)), int(m.group(2))
        before, after = line[:m.start()], line[m.end():]
        # 화면 번호(`01-16 공정약명`, `05-13 계측기 등록`)와 가른다: 7~12월은 날짜, 1월은 화면 말이 뒤따르지 않으면 날짜,
        # 2~6월은 시각·표 칸·`~`·업무 말이 붙을 때만 날짜다.
        if SCREEN_AFTER.match(after) or re.search(r"화면\($|화면 $", before):
            return m.group(0)
        if 2 <= mo <= 6 and not (re.match(r"\s?\d{1,2}:\d{2}|\s?~|\s?(확정|출고|납품|착수|완료|발행|접수|입고|발주|반려|종결|전결)", after)
                                 or re.search(r"(\|\s?|~\s?)$", before)):
            return m.group(0)
        d = _mkdate(_scen_year(mo), mo, dd)
        if d is None or not c.in_range(d):
            return m.group(0)
        nd, _ = shift(d)
        c.counts["mmdd"] += 1
        c.mmdd.append(f"{c.rel}:{c.lineno}: {line[max(0, m.start() - 30):m.start()]}[[{m.group(0)}→{nd:%m-%d}]]{line[m.end():m.end() + 20]}")
        return f"{nd:%m-%d}"

    def ko(m: re.Match) -> str:
        mo, sp, dd = int(m.group(1)), m.group(2) or "", m.group(3)
        if dd:
            if (mo, int(dd)) == (2, 29):
                return m.group(0)
            d = _mkdate(_scen_year(mo), mo, dd)
            if d is None:
                return m.group(0)
            nd, _ = shift(d)
            c.counts["ko_md"] += 1
            return f"{nd.month}월{sp}{nd.day}일"
        c.counts["ko_m"] += 1
        return f"{12 if mo == 1 else mo - 1}월"

    out = MMDD.sub(mmdd, line)
    if Path(c.rel).suffix in (".py", ".md", ".json", ".ts"):
        out = KO_MD.sub(ko, out)
    return out


def transform_line(line: str, c: Ctx, cstart: int) -> str:
    full = c.mode == "full"

    def iso(m: re.Match) -> str:
        d = _mkdate(*m.groups())
        if d is None or not c.in_range(d):
            return m.group(0)
        if m.start() > 0 and line[m.start() - 1] == "@":
            c.counts["iso_kept_at"] += 1
            return m.group(0)
        force = None
        if full and DEV_LO <= d <= DEV_HI:
            if any(re.search(pr, c.rel) and s in line for pr, s in FORCE_SHIFT):
                force = "shift"
            elif any(re.search(pr, c.rel) and s in line for pr, s in FORCE_KEEP):
                force = "keep"
        if force == "keep":
            c.kept.append(f"{c.rel}:{c.lineno}: {line[:m.start()][-60:]}[[{m.group(0)}]]{line[m.end():][:60]}")
            c.counts["iso_kept_real"] += 1
            return m.group(0)
        if full and force is None and m.start() >= cstart and DEV_LO <= d <= DEV_HI:
            after, before = line[m.end():], line[:m.start()]
            paren = before.endswith("(")
            scen = re.search(r"(납품|출고|발행|확정|완료|착수|입고|발주|상신|결재|접수|만료|시작|종료|마감|등록|작업지시일|요청|승인|반려)\($", before)
            if REAL_AFTER.match(after) and not (after[:1] in "),") or (after[:1] in "),") and paren and not scen:
                c.kept.append(f"{c.rel}:{c.lineno}: {before[-60:]}[[{m.group(0)}]]{after[:60]}")
                c.counts["iso_kept_real"] += 1
                return m.group(0)
            c.dec_shifted.append(f"{c.rel}:{c.lineno}: {line.strip()[:200]}")
        nd, cut = shift(d)
        if cut:
            c.note_clip(m.group(0), nd.isoformat())
        c.counts["iso"] += 1
        COLLIDE[("date", nd.isoformat())][d.isoformat()] += 1
        return nd.isoformat()

    def ym(m: re.Match) -> str:
        y, mo = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12) or not c.ym_in_range(y, mo):
            return m.group(0)
        if m.end() < len(line) and line[m.end()] in "W":
            return m.group(0)
        ny, nm = shift_ym(y, mo)
        c.counts["ym"] += 1
        return f"{ny:04d}-{nm:02d}"

    def tup(m: re.Match) -> str:
        sp, y, s1, mo, s2, dd = m.groups()
        d = _mkdate(y, mo, dd)
        if d is None or not c.in_range(d):
            return m.group(0)
        nd, cut = shift(d)
        if cut:
            c.note_clip(m.group(0).strip(), f"{nd.year}, {nd.month}, {nd.day}")
        c.counts["tuple"] += 1
        return f"{sp}{nd.year}{s1}{nd.month}{s2}{nd.day}"

    def num(m: re.Match) -> str:
        s8, serial = m.group(1), m.group(2)
        d = _mkdate(s8[:4], s8[4:6], s8[6:8])
        if d is None or not c.in_range(d):
            return m.group(0)
        if line[max(0, m.start() - 2):m.start()] == "TO":
            return m.group(0)
        nd, cut = shift(d)
        if cut:
            c.note_clip(m.group(0), nd.strftime("%Y%m%d") + (serial or ""))
        c.counts["num12" if serial else "num8"] += 1
        pre = re.match(r"[A-Za-z]*", line[max(0, m.start() - 12):m.start()][::-1]).group(0)[::-1]
        rest = re.match(r"-\d+", line[m.end():])
        new = nd.strftime("%Y%m%d") + (serial or "")
        if serial or rest or pre:
            COLLIDE[("number", pre + new + (rest.group(0) if rest else ""))][pre + m.group(0) + (rest.group(0) if rest else "")] += 1
        return new

    def ym6(m: re.Match) -> str:
        y, mo = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12) or not c.ym_in_range(y, mo):
            return m.group(0)
        ny, nm = shift_ym(y, mo)
        c.counts["ym6"] += 1
        return f"{ny:04d}{nm:02d}"

    def yymmdd(m: re.Match) -> str:
        pre, yy, mm, dd = m.groups()
        d = _mkdate(2000 + int(yy), mm, dd)
        if d is None or not c.in_range(d):
            return m.group(0)
        nd, cut = shift(d)
        if cut:
            c.note_clip(m.group(0), pre + nd.strftime("%y%m%d"))
        c.counts["yymmdd"] += 1
        COLLIDE[("number", pre + nd.strftime("%y%m%d"))][m.group(0)] += 1
        return pre + nd.strftime("%y%m%d")

    def year_id(m: re.Match) -> str:
        c.counts["year_id"] += 1
        return f"{m.group(1)}-2026-{m.group(2)}"

    def ko_ym(m: re.Match) -> str:
        y, mo, dd = int(m.group(1)), int(m.group(2)), m.group(3)
        if dd:
            d = _mkdate(y, mo, dd)
            if d is None or not c.in_range(d):
                return m.group(0)
            nd, cut = shift(d)
            if cut:
                c.note_clip(m.group(0), f"{nd.year}년 {nd.month}월 {nd.day}일")
            c.counts["ko_ymd"] += 1
            sep = " " if " " in m.group(0) else ""
            return f"{nd.year}년{sep}{nd.month}월{sep}{nd.day}일"
        if not (1 <= mo <= 12) or not c.ym_in_range(y, mo):
            return m.group(0)
        ny, nm = shift_ym(y, mo)
        c.counts["ko_ym"] += 1
        sep = " " if " 월" not in m.group(0) and " " in m.group(0) else ""
        return f"{ny}년{sep}{nm}월"

    # 순서: 번호(긴 것) → 날짜 → 연월. 바꾼 결과가 다시 다른 규칙에 걸리지 않게 한 번씩만 지나간다.
    out = YYMMDD.sub(yymmdd, line)
    if full:
        out = YEAR_ID.sub(year_id, out)
    out = KO_YM.sub(ko_ym, out)
    out = TUPLE.sub(tup, out)
    # iso는 원래 줄 기준 위치로 주석 판단을 하므로 길이가 바뀌지 않는 앞 규칙 뒤에 둔다(앞 규칙은 길이를 바꾸지 않는다: tuple 제외)
    line = out
    out = ISO.sub(iso, out)
    out = NUM.sub(num, out)
    out = YM.sub(ym, out)
    out = YM6.sub(ym6, out)
    if c.demo:
        out = _demo_text(out, c)
    if out != line:
        out = _fix_weekdays(out, c)
    return out


KO_MONTH = re.compile(r"(?<![\d년])(\d{1,2})월(?! ?\d+일 ?~)")


def process(rel: str, text: str, c: Ctx, notes: list[str]) -> str:
    out_lines = []
    state: dict = {}
    for i, line in enumerate(text.split("\n"), 1):
        c.lineno = i
        cs = comment_start(rel, line, state)
        new = transform_line(line, c, cs)
        if c.mode == "full":
            if KO_MONTH.search(new) and not new.lstrip().startswith(("#", "//")) and Path(rel).suffix != ".md":
                notes.append(f"[한글월] {rel}:{i}: {new.strip()[:200]}")
        out_lines.append(new)
    return "\n".join(out_lines)


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "plant"], capture_output=True, check=True).stdout
    return [p[len("plant/"):] for p in out.decode("utf-8").split("\0") if p]


PJT_RENAMED = {"HRS-260302-001": "HRS-260202-001", "BLR-260801-002": "BLR-260701-002", "HRS-270111-001": "HRS-261211-001",
               "HRS-261001-001": "HRS-260901-001", "HRS-250602-001": "HRS-250502-001"}
UUID5 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def remap_task_keys(apply: bool) -> int:
    """견본 등에 박힌 시연 작업 키를 새 프로젝트 번호의 키로 바꾼다. WBS 번호는 0~11.0~14.0~14.0~7을 다 해 본다."""
    import uuid

    texts = {}
    for rel in tracked_files():
        if mode_of(rel) == "skip" or Path(rel).suffix not in TEXT_EXT:
            continue
        try:
            t = (PLANT / rel).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if UUID5.search(t):
            texts[rel] = t
    found = {u for t in texts.values() for u in UUID5.findall(t)}
    wbs = [str(a) for a in range(12)] + [f"{a}.{b}" for a in range(12) for b in range(15)] \
        + [f"{a}.{b}.{c}" for a in range(12) for b in range(15) for c in range(15)] \
        + [f"{a}.{b}.{c}.{d}" for a in range(12) for b in range(15) for c in range(15) for d in range(8)]
    old_pjts = list(PJT_RENAMED)
    mapping = {}
    for old in old_pjts:
        for w in wbs:
            o = str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/{old}/{w}"))
            if o in found:
                mapping[o] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/{PJT_RENAMED[old]}/{w}"))
    n = 0
    for rel, t in texts.items():
        new = UUID5.sub(lambda m: mapping.get(m.group(0), m.group(0)), t)
        if new != t:
            c = sum(1 for u in UUID5.findall(t) if u in mapping)
            n += c
            print(f"  {rel}: {c}")
            if apply:
                (PLANT / rel).write_bytes(new.encode("utf-8"))
    print(f"작업 키 {len(mapping)}개, 바꾼 곳 {n}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--report")
    ap.add_argument("--only", help="이 정규식에 맞는 파일만(plant/ 기준 경로)")
    ap.add_argument("--task-keys", action="store_true", help="시연 작업 키만 새 프로젝트 번호로 다시 계산한다(--apply와 같이 써야 쓴다)")
    a = ap.parse_args(argv)
    if a.task_keys:
        return remap_task_keys(a.apply)
    if a.apply and not a.only and "ERP_DEMO_TODAY=2026-12-18" in (PLANT / "erp/backend/demo.env").read_text(encoding="utf-8"):
        print("이미 옮겼습니다(erp/backend/demo.env가 2026-12-18). 다시 돌리면 또 한 달 당깁니다.")
        return 1
    only = re.compile(a.only) if a.only else None
    total: collections.Counter = collections.Counter()
    by_file: dict[str, collections.Counter] = {}
    by_top: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    kept, dec, clipped, notes, mmdds = [], [], [], [], []
    changed = 0
    for rel in tracked_files():
        mode = mode_of(rel)
        if mode == "skip" or (only and not only.search(rel)):
            continue
        if Path(rel).suffix not in TEXT_EXT:
            continue
        p = PLANT / rel
        try:
            raw = p.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        c = Ctx(rel, mode)
        new = process(rel, text, c, notes)
        kept += c.kept
        dec += c.dec_shifted
        clipped += c.clipped
        mmdds += c.mmdd
        if new != text:
            changed += 1
            by_file[rel] = c.counts
            total.update(c.counts)
            top = "/".join(rel.split("/")[:2]) if rel.split("/")[0] in ("agents", "ops") else rel.split("/")[0]
            by_top[top].update(c.counts)
            if a.apply:
                p.write_bytes(new.encode("utf-8"))
    print(f"바뀐 파일 {changed}개", dict(total))
    for top, cnt in sorted(by_top.items()):
        print(f"  {top}: {dict(cnt)}")
    nc = sum(1 for (k, _), o in COLLIDE.items() if len(o) > 1 and k == "number")
    nd_ = sum(1 for (k, _), o in COLLIDE.items() if len(o) > 1 and k == "date")
    print(f"겹친 번호 {nc}개, 겹친 날짜 {nd_}개")
    print(f"남긴 실제 날짜 {len(kept)}줄, 주석에서 옮긴 12-04~19 {len(dec)}줄, 자른 날짜 {len(clipped)}건, 한글 월 {len(notes)}줄")
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(f"# 합계 {dict(total)}\n\n## 시스템별\n")
            for top, cnt in sorted(by_top.items()):
                f.write(f"{top}: {dict(cnt)}\n")
            f.write("\n## 파일별\n")
            for rel, cnt in sorted(by_file.items()):
                f.write(f"{rel}: {dict(cnt)}\n")
            f.write("\n## 남긴 실제 날짜\n" + "\n".join(kept))
            f.write("\n\n## 주석에서 옮긴 2026-12-04~19(검토)\n" + "\n".join(dec))
            f.write("\n\n## 같은 날(day)이 아닌 것(말일·27일 이후·자름)\n" + "\n".join(clipped))
            f.write("\n\n## 시연 자료의 월-일(옮김, 검토)\n" + "\n".join(mmdds))
            f.write("\n\n## 겹친 값(서로 다른 원래 값이 같은 새 값이 됨)\n")
            for (kind, new), olds in sorted(COLLIDE.items()):
                if len(olds) > 1:
                    f.write(f"{kind} {new} <- {dict(olds)}\n")
            f.write("\n\n## 한글 월(바꾸지 않음, 검토)\n" + "\n".join(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
