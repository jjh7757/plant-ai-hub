"""환경설정 (ERP 01 5.29절) — 왼쪽 트리 + 오른쪽 값 시트인 설정 화면.

개발자 항목(`is_developer`)과 그룹웨어·연동 노드는 환경설정(개발자)(5.36절)에서만 보이고 고쳐진다.
값은 항목의 형식(`value_type`)에 맞아야 저장된다. 변경 기록은 `sy_env`의 변경 이력이 자동으로 남긴다(7.8절).
하위 화면 노드(운영공통 > 코드별이니셜등록·확정기능사용여부)는 Jump 버튼으로 연다.
"""

from __future__ import annotations

from plant_common.screen import screen

from ..config_services import EnvScreenBase, child_jump


@screen("FrmWSYEnv")
class EnvScreen(EnvScreenBase):
    name = "환경설정"
    developer = False
    jumps = [child_jump("to_code_initial", "코드별이니셜등록", "FrmWSYCodeInitial"),
             child_jump("to_confirm_use", "확정기능사용여부", "FrmWSYConfirmUse")]
