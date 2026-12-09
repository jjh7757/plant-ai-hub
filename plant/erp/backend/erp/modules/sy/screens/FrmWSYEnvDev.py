"""환경설정(개발자) (ERP 01 5.36절) — 환경설정(5.29절)에 개발자 항목과 그룹웨어·연동 노드가 더 보이는 화면.

권한은 [운영] 운영환경설정(개발자) 프로세스 메뉴가 정한다(8.1절: 어느 그룹에도 주지 않아 Administrator만 연다).
하위 화면 노드 그룹웨어 > 전자결재문서설정(5.43절)은 Jump 버튼으로 연다.
"""

from __future__ import annotations

from plant_common.screen import screen

from ..config_services import EnvScreenBase, child_jump


@screen("FrmWSYEnvDev")
class EnvDevScreen(EnvScreenBase):
    name = "환경설정(개발자)"
    developer = True
    jumps = [child_jump("to_code_initial", "코드별이니셜등록", "FrmWSYCodeInitial"),
             child_jump("to_confirm_use", "확정기능사용여부", "FrmWSYConfirmUse"),
             child_jump("to_appr_doc_cfg", "전자결재문서설정", "FrmWSYApprDocCfg")]

    def jump_to_appr_doc_cfg(self, ctx, rows):
        return self._child(rows, "FrmWSYApprDocCfg")
