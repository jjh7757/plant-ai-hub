"""이 문서가 소유하는 환경설정 항목 (ERP 01 3.6절).

설계서는 항목 이름만 정했고 코드가 읽는 키(`env_key`)는 없어 여기서 정했다. 다른 모듈은 자기 seed에서
`add_env()`로 더한다(키 머리는 그 모듈 약칭 대문자).
"""

from __future__ import annotations

from plant_common.codes import code

from ..models import SyEnv

ORDER = 150


def add_env(s, node: str, key: str, name: str, value_type: str, value: str | None, *, description: str | None = None,
            owner_doc: str = "01", developer: bool = False, sort_order: int | None = None) -> SyEnv:
    e = SyEnv(env_node=node, env_key=key, env_name=name, value_type=value_type, env_value=value,
              description=description, owner_doc=owner_doc, is_developer=developer, sort_order=sort_order)
    s.add(e)
    s.flush()
    return e


def run(s):
    items = [
        ("운영공통/법인초기설정", "SY_BASE_CURRENCY", "기본통화", "text", "KRW", None, False),
        ("운영공통/법인초기설정", "SY_FISCAL_START_MONTH", "회기시작월", "number", "1", None, False),
        ("운영공통/법인초기설정", "SY_BASE_LANG", "기본언어", "text", "ko", "한국어", False),
        ("운영공통", "SY_USER_ID_BASIS", "사용자ID생성기준", "code", code("1005", "사원번호", session=s), "1005", False),
        ("운영공통", "DA_ITEM_DUP_CHECK", "품번·품명·규격 중복 체크 기준", "text", "품번만", "품번만 / 품번+품명+규격", False),
        ("운영공통", "DA_CUST_BIZNO_DUP_ALLOW", "거래처 사업자번호 중복 허용", "check", "0", None, False),
        ("운영공통", "DA_MASTER_APPROVAL", "거래처·품목 승인 후 사용", "check", "0", "2차", False),
        ("운영공통/조직도연결관리", "SY_GW_ORG_SYNC", "그룹웨어 조직도 동기화 사용", "check", "1", None, False),
        ("운영공통/조직도연결관리", "SY_GW_ORG_SYNC_BIZ_UNITS", "동기화 대상 사업단위", "multi", "",
         "사업단위코드를 쉼표로 이은 값. 비우면 전체", False),
        ("그룹웨어", "GW_USE", "그룹웨어 연동 사용", "check", "1", None, True),
        ("그룹웨어", "GW_COMPOSE_VALID_MIN", "결재 작성 화면 유효시간(분)", "number", "30",
         "그룹웨어 ex.compose_valid_min과 같은 값으로 두는 참고값(7.9절)", True),
        ("연동", "IF_RETRY_MAX", "재시도 최대 횟수", "number", "6", None, True),
        ("연동", "IF_RETRY_FIRST_MIN", "첫 재시도 간격(분)", "number", "1", None, True),
        ("연동", "IF_SIGN_SKEW_SEC", "서명 허용 시각 차(초)", "number", "300", None, True),
        ("연동", "IF_SECRET_BODY_MODE", "대외비 이상 본문 기록 방식", "text", "요약", "요약", True),
        ("연동", "IF_MAX_BODY_BYTES", "연동 수신 본문 상한(바이트)", "number", "1048576", "1,024 ~ 52,428,800. 넘는 본문은 413으로 거절한다", True),
        ("연동", "SY_IP_LIMIT_USE", "IP 제한 사용", "check", "0", None, True),
    ]
    for i, (node, key, name, vt, val, desc, dev) in enumerate(items, start=1):
        add_env(s, node, key, name, vt, val, description=desc, developer=dev, sort_order=i)
