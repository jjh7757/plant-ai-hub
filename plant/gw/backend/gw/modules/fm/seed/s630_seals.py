"""직인 견본 seed (그룹웨어 02 3.8절, 7.13절 "직인 (02-02)").

- `SEAL01` 대표이사 직인(사용인감): 24 × 24 mm, 찍는 자리 `문서끝`, 관리 담당 임수빈 `090011`, 2026-02-02부터, 사용 허용 권한그룹 `APPRADMIN`.
- 이미지는 `pillow`로 그린 견본 도장이다(가상 회사 이름이 없는 이중 원과 "견본" 글자). 실제 회사 이름·인영을 넣지 않는다. 첨부 묶음은 등급 `대외비`(내려받기 막힘).
- `GEN_DRAFT.seal_seq` = `SEAL01`(기안서를 시행문으로 출력할 때). 연동 양식에는 직인을 걸지 않는다.
- 사용 기록은 0건이다(7.13절 "시연 문서 A~D에는 직인을 넣어 뽑은 기록이 없다").
- 첨부 파일은 설정한 첨부 폴더(`GW_ATTACH_DIR`, 시험은 임시 폴더)에 저장된다. `reset`이 DB만 다시 만들면 이전 파일은 쓰이지 않고 남는다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock

from ...sy.attach_services import attach_list, attach_put
from ...sy.services import code, system_user
from ..models import FmForm, FmSeal, FmSealGrant
from ..seal_image import sample_seal_png

ORDER = 630
SEAL_CD = "SEAL01"
SINCE = date(2026, 2, 2)


def run(s):
    if s.scalars(select(FmSeal).where(FmSeal.seal_cd == SEAL_CD)).first() is not None:
        return
    sysu = system_user("SYSTEM", session=s)
    gseq, serls = attach_put(None, [{"file_name": "seal01-sample.png", "data": sample_seal_png()}], "대외비", "자사", "02", "fm_seal", None,
                             session=s)
    h = next(r["file_hash"] for r in attach_list(gseq, session=s) if r["serl"] == serls[0])
    seal = FmSeal(seal_cd=SEAL_CD, seal_name="대표이사 직인(사용인감)", attach_group_seq=gseq, image_serl=serls[0], image_hash=h,
                  width_mm=Decimal("24.0"), height_mm=Decimal("24.0"), position="문서끝", custodian_emp_no="090011", valid_from=SINCE,
                  valid_to=None, use_yn=True, remark="견본 도장(3.8절). 시행문 출력용")
    s.add(seal)
    s.flush()
    s.add(FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", "권한그룹", session=s), group_cd="APPRADMIN", reason="3.8절 견본 허용",
                      granted_by=sysu, granted_at=clock.now()))
    form = s.scalars(select(FmForm).where(FmForm.form_cd == "GEN_DRAFT")).one()
    form.seal_seq = seal.seal_seq
    s.flush()
