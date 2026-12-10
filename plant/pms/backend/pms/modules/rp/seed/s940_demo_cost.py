"""시연 seed의 06(자원·비용·현황) 쪽 사건 도우미 (설계서 06 4.7절): ERP가 IF-PMS-07(예산·월별 집행)·IF-PMS-10(실적공수)으로 보내는 본문.

숫자는 4.7절 표다: 비용 합계는 예산 3,400,000,000 / 품의 단계 2,321,000,000 / 원가 단계 1,559,880,000, 실적공수 16,076 MH.
설계서가 월별 분배를 적지 않아 시연 seed가 정했다: 2026-11까지의 누계(표의 `202611` 행에 `tests/rp/test_cost_calc.py`가 한꺼번에 넣은 값)를
2026-03 ~ 11월에 늘어나는 비율로 나눠 월마다 보낸다(마지막 달이 끝수를 가진다). 2026-12는 확정, 2027-01은 잠정이다.
사건 순서는 `rp/seed/s990_demo_timeline.py`가 정한다. `run`은 하는 일이 없다.
"""

from __future__ import annotations

from pms import demo
from pms.demo import d

ORDER = 940

PJT_NO = "HRS-260302-001"

# (키, 이름, 분류, 순서, 예산, 2026-11까지 품의 누계, 2026-11까지 원가 누계, 2026-12 원가, 2027-01 (품의, 원가))
ACCOUNTS = [
    ("A-DMAT", "직접재료비", "재료비", 1, 1_800_000_000, 1_650_000_000, 710_000_000, 52_880_000, (0, 31_000_000)),
    ("A-IND-MAT", "간접재료비", "재료비", 2, 100_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
    ("A-DLAB", "직접노무비", "노무비", 3, 480_000_000, 0, 260_000_000, 26_000_000, (0, 0)),
    ("A-IND-LAB", "간접노무비", "노무비", 4, 100_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
    ("A-TRIP", "여비교통비", "경비", 5, 100_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
    ("A-FREIGHT", "운반비", "경비", 6, 100_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
    ("A-INSP", "검사비", "경비", 7, 150_000_000, 150_000_000, 48_000_000, 50_000_000, (6_000_000, 0)),
    ("A-ETC", "기타경비", "경비", 8, 100_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
    ("A-OUT", "외주가공비", "외주비", 9, 420_000_000, 395_000_000, 214_000_000, 0, (0, 0)),
    ("A-SVC", "외주용역비", "외주비", 10, 50_000_000, 20_000_000, 28_000_000, 0, (0, 0)),
]
MONTHS = ["202603", "202604", "202605", "202606", "202607", "202608", "202609", "202610", "202611"]
WEIGHTS = [1, 1, 2, 3, 4, 5, 6, 7, 8]


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None


def _split(total: int) -> list[int]:
    w = sum(WEIGHTS)
    parts = [total * x // w for x in WEIGHTS]
    parts[-1] += total - sum(parts)
    return parts


def cost_rows(ym: str, *, only: tuple[str, ...] | None = None, confirmed: bool | None = None) -> list[dict]:
    """한 달치 비용 행(과목마다 한 줄). `only`면 그 과목 키만. `send_no`는 달 순번(2026-03이 1)."""
    seq = {m: i for i, m in enumerate(MONTHS, 1)}
    seq["202612"], seq["202701"] = 10, 11
    out = []
    for key, name, group, sort, budget, appro_cum, cost_cum, dec_cost, (jan_appro, jan_cost) in ACCOUNTS:
        if only and key not in only:
            continue
        if ym in seq and ym <= "202611":
            i = MONTHS.index(ym)
            appro, cost = _split(appro_cum)[i], _split(cost_cum)[i]
        elif ym == "202612":
            appro, cost = 0, dec_cost
        else:
            appro, cost = jan_appro, jan_cost
        out.append({"pjt_no": PJT_NO, "ym": ym, "acct_cd": key, "acct_name": name, "acct_sort_no": sort, "group_cd": f"G-{group}", "group_name": group,
                    "send_no": seq[ym], "budget_amt": budget, "budget_degree": "02", "appro_amt": appro, "cost_amt": cost,
                    "is_confirmed": (ym != "202701") if confirmed is None else confirmed})
    return out


def receive_cost(s, rows: list[dict]) -> object:
    out = demo.receive(s, "IF-PMS-07", {"erp_pjt_no": PJT_NO, "rows": rows}, key=f"{PJT_NO}|{rows[0]['ym']}|{rows[0]['acct_cd']}")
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
