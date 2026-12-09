"""연동관리(ifm) 화면이 함께 쓰는 도우미 (ERP 01 5.56~5.61절).

공용 패키지의 연동 처리(`plant_common.integration`, `plant_common.jobs`)를 다시 만들지 않는다. 여기는 화면이 같이 쓰는
작은 함수만 둔다: 인터페이스 이름표, 인증키 응답에서 비밀 걸러내기 확인, 기록 본문 가리기.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from typing import Any

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.integration.iflog import body_for_log, scrub
from plant_common.system import cfg

# 연동 계약 4절의 인터페이스 이름. 작업처리결과모니터링의 즉시·수신 행은 예약명 자리에 이 이름을 보인다(5.58절).
INTERFACE_NAMES = {
    "IF-GW-01": "조직·사원 동기화", "IF-GW-02": "결재상신", "IF-GW-03": "결재 상태 통지", "IF-GW-04": "처리 결과 회신",
    "IF-GW-05": "결재상태 조회",
    "IF-PMS-01": "사용자·조직 동기화", "IF-PMS-02": "프로젝트 생성", "IF-PMS-03": "프로젝트 변경·종료",
    "IF-PMS-04": "WBS 가져오기", "IF-PMS-05": "진척 통지", "IF-PMS-06": "제작 실적 전달", "IF-PMS-07": "비용 현황",
    "IF-PMS-08": "조달·품질 현황", "IF-PMS-09": "납품 실적", "IF-PMS-10": "실적공수",
    "IF-MES-01": "기준정보", "IF-MES-02": "작업지시", "IF-MES-03": "생산실적", "IF-MES-04": "노무실적",
    "IF-MES-05": "입고등록", "IF-MES-06": "자재투입", "IF-MES-07": "검사결과·부적합", "IF-MES-08": "재작업지시",
    "IF-MES-09": "자재출고 통지",
}

PEER_PREFIX = {"그룹웨어": "GW", "PMS": "PMS", "MES": "MES"}  # 상대시스템 코드 이름 → 인터페이스 번호의 가운데 글자
IF_NO_RE = re.compile(r"^IF-(GW|PMS|MES)-\d{2}$")

# [전체재전송] 때 동기화 작업 처리가 읽는 매개변수 이름(5.57절). 작업 처리는 `ctx.params.get(FULL_PARAM)`이 참이면
# 지난 성공 실행 뒤의 차분이 아니라 전체를 대기열에 쌓는다(9.1절 동기화의 공통 규칙).
FULL_PARAM = "full"


def interface_name(if_no: str | None) -> str:
    return INTERFACE_NAMES.get(if_no or "", if_no or "")


def is_sync_task(task_name: str | None) -> bool:
    """기준정보 동기화 작업(`IF-…DAILY`)인지. [전체재전송]은 이 작업만 한다(5.57절)."""
    t = task_name or ""
    return t.startswith("IF-") and t.endswith(".DAILY")


def normalize_allowed_if(raw: str | None, peer_name: str | None) -> tuple[str | None, str | None]:
    """허용인터페이스 문자열을 `IF-GW-03,IF-GW-02` 꼴로 바로잡는다. (값, 오류 문구)."""
    items = [x.strip().upper() for x in (raw or "").replace(";", ",").split(",") if x.strip()]
    if not items:
        return None, "허용인터페이스는 하나 이상 있어야 합니다."
    seen: list[str] = []
    for it in items:
        if not IF_NO_RE.match(it):
            return None, f"인터페이스 번호 형식이 맞지 않습니다: {it}"
        if peer_name in PEER_PREFIX and f"IF-{PEER_PREFIX[peer_name]}-" not in it:
            return None, f"{peer_name} 계정에는 {peer_name}의 인터페이스만 허용할 수 있습니다: {it}"
        if it not in seen:
            seen.append(it)
    out = ",".join(seen)
    if len(out) > 200:
        return None, "허용인터페이스가 너무 깁니다(200자 이내)."
    return out, None


def clear_expired_prev(account: Any) -> bool:
    """겹침 시간이 끝난 옛 키를 비운다(6.9절 "다음 키 조작 때 비운다")."""
    b = cfg().b("if_account")
    until = b.get(account, "prev_valid_until")
    if b.get(account, "prev_key_enc") is not None and until is not None and clock.now() > until:
        b.set(account, "prev_key_enc", None)
        b.set(account, "prev_valid_until", None)
        return True
    return False


def parse_time(raw: Any) -> time | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, time):
        return raw.replace(microsecond=0)
    s = str(raw).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    raise Invalid("시각은 HH:MM 형식으로 넣으십시오.")


def day_range(d_from: date | None, d_to: date | None) -> tuple[datetime | None, datetime | None]:
    """기간 조건 → [시작, 끝) 시각. 끝 날짜의 하루를 모두 포함한다."""
    lo = datetime.combine(d_from, time(0)) if d_from else None
    hi = datetime.combine(d_to, time(0)) + timedelta(days=1) if d_to else None
    return lo, hi


def view_body(body: str | None, is_summary: bool, *, if_no: str | None, if_key: str | None,
              sec_grade: Any = None) -> tuple[Any, bool]:
    """기록 본문을 화면에 낼 값으로 바꾼다(7.11절).

    - 기록에 이미 요약만 남았으면(`body_is_summary`) 그대로 요약을 보인다.
    - 요약이 아닌데 원천 건의 등급이 대외비 이상이면(기록 뒤에 등급이 올랐거나 기록이 잘못 쌓인 경우) 요약으로 바꿔 보인다.
    - 요약이 아닌 본문도 휴대전화·비밀번호·인증키·일회용 주소 칸은 가려서 보인다(`scrub`).
    """
    parsed: Any = None
    if body:
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = body
    if is_summary:
        return parsed, True
    if cfg().is_secret(sec_grade):
        text, _ = body_for_log(if_no or "", if_key, parsed if parsed is not None else "", sec_grade)
        return json.loads(text), True
    return scrub(parsed), False
