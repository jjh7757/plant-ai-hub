"""시연 seed의 06(자원·비용·현황) 쪽 사건 도우미 (설계서 06 4.7절): ERP가 IF-PMS-07(예산·월별 집행)·IF-PMS-10(실적공수)으로 보내는 본문.

IF-PMS-07은 **ERP가 실제로 보내는 본문**이다(`plant-erp` `erp/modules/co/interfaces/pms_budget.py`의 `build_payload` 모양, 값은 ERP 시연 seed `erp/demo/d73_month_cost.py`·`d84_close.py`·
`d86_jan.py`가 만든 대기열의 본문. `plant/docs/시연-자료-대조.md` 3.8절): 프로젝트 × 연월마다 한 건이고 머리에 `ym`·`send_seq`·`is_confirmed`가 있으며
행은 그 달의 예산과목 10개를 모두 싣는다. 금액은 **그 달(당월)의 값**이고 누계는 PMS가 달을 더해 만든다. 예산과목 키(`acct_cd`)는 ERP 예산과목 키(`"2"`…`"14"`),
분류 키(`group_cd`)는 `"1"`(재료비)·`"4"`(노무비)·`"7"`(경비)·`"12"`(외주비), 예산 차수는 `"00"`이다.

ERP가 정한 값(합계 예산 3,280,000,000):

| 달 | 보낸 때 | 확정 | 그 달 값 |
|---|---|---|---|
| 2026-03 ~ 05, 07 | 말일 23:30 | 확정 | 예산만(집행 0) |
| 2026-06 | 06-30 | 확정 | 직접재료비 품의 1,236,480,000(강판) |
| 2026-08 | 08-31 | 확정 | 검사비 품의 150,000,000(비파괴검사 용역 연간 단가계약) |
| 2026-09 · 10 | 말일 | 확정 | 직접재료비 품의 70,750,000 · 113,300,000 |
| 2026-11 | 12-04 18:05 | 확정 | 직접재료비 품의 229,470,000, 원가 710,000,000(원가 재시작월 이전의 누계를 11월에 실었다) |
| 2026-12 | 2027-01-08 10:00 | 확정 | 원가: 직접재료비 52,880,000 · 직접노무비 26,000,000 · 여비교통비 1,200,000 · 검사비 50,000,000 · 기타경비 7,000,000 |
| 2027-01 | 01-12 · 01-17 23:30 | 잠정 | 검사비 품의 6,000,000(01-12), 직접재료비 원가 31,000,000(01-17) |

그래서 2027-01-18의 누계는 직접재료비 품의 1,650,000,000 · 원가 793,880,000, 검사비 품의 156,000,000(예산 150,000,000을 6,000,000 넘음) · 원가 50,000,000,
직접노무비 원가 26,000,000, 여비교통비 1,200,000, 기타경비 7,000,000이고 나머지 과목은 0이다(2026-11까지는 직접재료비와 검사비 품의뿐이다).
사건 순서는 `rp/seed/s990_demo_timeline.py`가 정한다. `run`은 하는 일이 없다.
"""

from __future__ import annotations

from pms import demo
from pms.demo import d

ORDER = 940

PJT_NO = "HRS-260302-001"
SEC_GRADE, DATA_ORIGIN = 3, 1  # 프로젝트의 등급(대외비)·출처(자사). ERP가 본문 머리에 싣는다

# (예산과목 키, 이름, 순서, 분류 키, 분류 이름, 예산) — ERP `pj/seed/s619_pj_master.py`의 예산구조, 합계 3,280,000,000
ACCOUNTS = [
    ("2", "직접재료비", 2, "1", "재료비", 1_800_000_000),
    ("3", "간접재료비", 3, "1", "재료비", 100_000_000),
    ("5", "직접노무비", 5, "4", "노무비", 480_000_000),
    ("6", "간접노무비", 6, "4", "노무비", 100_000_000),
    ("8", "여비교통비", 8, "7", "경비", 100_000_000),
    ("9", "운반비", 9, "7", "경비", 100_000_000),
    ("10", "검사비", 10, "7", "경비", 150_000_000),
    ("11", "기타경비", 11, "7", "경비", 100_000_000),
    ("13", "외주가공비", 13, "12", "외주비", 300_000_000),
    ("14", "외주용역비", 14, "12", "외주비", 50_000_000),
]
DMAT, DLAB, TRIP, INSP, ETC = "2", "5", "8", "10", "11"  # 값이 있는 과목의 키

# 그 달의 (품의 단계, 원가 단계) 집행액. 적지 않은 과목은 (0, 0)이다.
MONTHLY: dict[str, dict[str, tuple[int, int]]] = {
    "202606": {DMAT: (1_236_480_000, 0)},
    "202608": {INSP: (150_000_000, 0)},
    "202609": {DMAT: (70_750_000, 0)},
    "202610": {DMAT: (113_300_000, 0)},
    "202611": {DMAT: (229_470_000, 710_000_000)},
    "202612": {DMAT: (0, 52_880_000), DLAB: (0, 26_000_000), TRIP: (0, 1_200_000), INSP: (0, 50_000_000), ETC: (0, 7_000_000)},
    "202701": {DMAT: (0, 31_000_000), INSP: (6_000_000, 0)},
}
MONTHS = ["202603", "202604", "202605", "202606", "202607", "202608", "202609", "202610", "202611", "202612", "202701"]
SEND_NO = {ym: i for i, ym in enumerate(MONTHS, 1)}  # 프로젝트마다 늘어나는 송신 순번(2026-03이 1, 2027-01이 11)
BUDGET_DEGREE = "00"


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None


def month_body(ym: str, *, confirmed: bool = True, values: dict[str, tuple[int, int]] | None = None, send: int | None = None) -> dict:
    """ERP가 한 달에 한 번 보내는 본문(예산과목 10개 전부). `values`로 그 달의 값을 바꿔 (아직 다 쌓이지 않은 날의) 잠정 본문을 만든다."""
    vals = MONTHLY.get(ym, {}) if values is None else values
    send = SEND_NO[ym] if send is None else send  # ERP는 보낼 때마다 프로젝트의 송신 순번을 올린다(같은 달을 다시 보내면 다음 번호)
    rows = []
    for key, name, sort, group, group_name, budget in ACCOUNTS:
        appro, cost = vals.get(key, (0, 0))
        rows.append({"pjt_no": PJT_NO, "ym": ym, "acct_cd": key, "acct_name": name, "acct_sort_no": sort, "group_cd": group, "group_name": group_name,
                     "send_no": send, "budget_amt": budget, "budget_degree": BUDGET_DEGREE, "appro_amt": appro, "cost_amt": cost, "is_confirmed": confirmed})
    return {"erp_pjt_no": PJT_NO, "send_seq": send, "ym": ym, "is_confirmed": confirmed, "sec_grade": SEC_GRADE, "data_origin": DATA_ORIGIN, "rows": rows}


def receive_cost(s, body: dict) -> object:
    out = demo.receive(s, "IF-PMS-07", body, key=f"{PJT_NO}:{body['ym']}")
    bad = [e for e in out.errors if isinstance(e, dict) and e.get("level") == "error"]
    if bad:
        raise RuntimeError(f"IF-PMS-07 오류: {bad}")
    return out


def labor_row(day, emp: str, mh: float, *, dept: str, task_key: str | None = None, unit: str | None = None, confirmed: bool = True, src: str = "MES 노무실적") -> dict:
    return {"pjt_no": PJT_NO, "work_date": day.isoformat(), "emp_no": emp, "task_key": task_key, "unit_no": unit, "dept_cd": dept, "src": src, "mh": mh,
            "is_confirmed": confirmed}


def receive_labor(s, rows: list[dict], send_seq: int) -> object:
    for r in rows:
        r["send_seq"] = send_seq
    out = demo.receive(s, "IF-PMS-10", {"erp_pjt_no": PJT_NO, "send_seq": send_seq, "rows": rows})
    bad = [e for e in out.errors if isinstance(e, dict) and e.get("level") == "error"]
    if bad:
        raise RuntimeError(f"IF-PMS-10 오류: {bad}")
    return out


def labor_month_rows(year: int, month: int, per_month: int = 2_840) -> list[dict]:
    """2026-07 ~ 11 한 달(확정, 생산본부 여러 팀): 용접팀 2,100 + 제관·조립 팀 740 = 2,840 MH. 5개월이면 14,200 MH."""
    day = d(year, month, 15)
    return [labor_row(day, "160022", 1_100, dept="D630"), labor_row(day, "180041", 1_000, dept="D630"),
            labor_row(day, "170031", 400, dept="D620"), labor_row(d(year, month, 16), "170031", per_month - 2_500, dept="D640")]  # 같은 날·같은 사원은 연동 키가 같아 덮어쓴다
