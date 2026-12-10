"""직인 이미지 올리기 API (그룹웨어 02 9.3절 `/fm/seals/{seal}/image`, 5.2절 [이미지 바꾸기] 창).

| 주소 (`/api/v1/gw/fm`) | 하는 일 |
|---|---|
| `POST seals/image` (multipart `file`) | 새 직인의 이미지를 먼저 올려 둔다 → `{attach_group_seq, image_serl, image_hash}`. 02-02의 새 행을 [저장]할 때 이 값을 보낸다 |
| `POST seals/{seal}/image` (multipart `file`, `reason`) | 있는 직인의 이미지를 바꾼다(옛 이미지는 같은 묶음에 남는다) |

**올리기만 있다. 이미지를 내려받거나 화면으로 보는 주소는 없다**(7.10절, 01 7.11절 `attach_bytes`). 화면 권한(02-02 읽고쓰기)과 기능 권한
`FM.SEAL.MANAGE`(2단계 인증을 마친 세션)가 있어야 하고, 상태를 바꾸는 요청이라 CSRF 헤더가 필요하다(세션 의존성이 검사한다).
파일 검사(PNG·투명 배경·2MB)와 처리는 `seal.py`가 한다. 이 주소는 파일을 받는 일만 한다.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid
from plant_common.web import Principal, SessionAuth

from ..sy.services import screen_auth
from . import seal as seals
from .seal_image import MAX_IMAGE_BYTES

PROGRAM_ID = "02-02"


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_IMAGE_BYTES + 1)  # 한도를 넘는 파일은 끝까지 읽지 않는다
    if len(data) > MAX_IMAGE_BYTES:
        raise Invalid("직인 이미지는 2MB 이하여야 합니다.")
    return data


def build_fm_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/fm", tags=["fm"])
    user_dep = sa.dependency()

    def run(user: Principal, fn):
        with database.session() as s:
            with ctxmod.use(program_id=PROGRAM_ID, user_seq=user.user_seq, company_seq=user.company_seq, actor_kind="user",
                            actor_label=user.user_name or user.user_id):
                if not screen_auth(s, user, PROGRAM_ID).can_rw:
                    raise Forbidden("직인관리의 읽고쓰기 권한이 없습니다.")
                return fn(s)

    @r.post("/seals/image", summary="새 직인의 이미지 올려 두기 (02-02)")
    async def stage(file: UploadFile = File(...), user: Principal = Depends(user_dep)):
        data = await _read(file)
        return run(user, lambda s: seals.seal_stage_image(file.filename or "", data, user=user, session=s))

    @r.post("/seals/{seal_seq}/image", summary="직인 이미지 바꾸기 (02-02). 내려받기 주소는 없다")
    async def replace(seal_seq: int, file: UploadFile = File(...), reason: str = Form(""), user: Principal = Depends(user_dep)):
        data = await _read(file)

        def work(s):
            seal = seals.seal_replace_image(seal_seq, file.filename or "", data, reason, user=user, session=s)
            return {"seal_seq": seal.seal_seq, "image_serl": seal.image_serl, "image_hash": seal.image_hash}

        return run(user, work)

    return r
