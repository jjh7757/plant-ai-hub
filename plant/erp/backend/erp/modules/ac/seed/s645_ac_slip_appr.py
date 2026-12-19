"""결재 연동 문서 `Slip`의 제목형식 (ERP 05 7.4절 "결재 본문").

01의 `s170_confirm_appr.py`는 문서 종류마다 같은 제목형식 `{문서명}_{부서}_{문서번호}`를 넣었다. 05 7.4절은 회계전표의 제목을
`회계전표_{전표유형}_{전표번호}`(예 `회계전표_일반전표_20261215-0012`)로 정했으므로 뒤 ORDER에서 그 행만 고친다.
자리표시자 `{전표유형}`·`{전표번호}`는 본문 만들기(`approvals/slip.py`)가 준다.
"""

from sqlalchemy import select

from erp.modules.sy.models import SyApprDocCfg

ORDER = 645

TITLE = "회계전표_{전표유형}_{전표번호}"


def run(s):
    cfg = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "Slip")).first()
    if cfg is None:
        raise RuntimeError("05 seed: 전자결재문서설정에 'Slip'이 없습니다. 01의 s170_confirm_appr.py가 먼저 돌아야 합니다.")
    cfg.title_format = TITLE
    s.flush()
