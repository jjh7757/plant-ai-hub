"""06-03 계보도의 REST 주소 (MES 06 9.2절): `GET /api/v1/mes/tr/graph?kind=&key=&dir=&depth=`.

계보도는 시트로 그릴 수 없는 그림이라 `kind = custom`이고(`screens/s06_03.py`), 설계서 주소를 글자 그대로 만든다(구현 안내 3절). 그 주소도 06-03의 화면 권한(읽기)과
공장 데이터 권한(읽기 공장)을 거친다(01 9.5절). 쿼리: `plant_seq`★(공장), `kind`★(중심 마디 종류, 6501 이름), `key`★, `dir`(위로·아래로·둘 다, 기본 둘 다),
`depth`(기본 3, 최대 `tr.max_depth`), `records`(기록 간선 보이기, 기본 참). 응답은 `trace_services.graph`의 결과(`{as_of, center, nodes, edges, truncated, message, warnings}`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid
from plant_common.screen.values import to_json_value
from plant_common.web import Principal

from . import trace_services as ts
from .services import TrReject

router = APIRouter(prefix="/api/v1/mes/tr", tags=["tr"])


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


@router.get("/graph", summary="계보도 (06-03)")
def get_graph(request: Request, plant_seq: int = Query(...), kind: str = Query(...), key: str = Query(...), dir: str = Query("둘 다"), depth: int = Query(3),
              records: bool = Query(True), user: Principal = Depends(_user)):
    from ..sy.services import data_scope, screen_auth

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, "06-03")
        if not auth.can_read:
            raise Forbidden("'계보도'의 읽기 권한이 없습니다.")
        if plant_seq not in data_scope(user, "공장", session=s)["read"]:
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        try:
            res = ts.graph(kind, key, direction=dir, depth=depth, show_records=records, plants=[plant_seq], session=s)
        except TrReject as e:
            raise Invalid(e.message or e.code) from e
        return to_json_value(res)
