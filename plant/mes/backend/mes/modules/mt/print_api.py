"""03-11 식별표라벨 출력 주소 (MES 03 5.23절, 9.10절 `/api/v1/mes/mt/…` 중 labels).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/mt/labels?kind=&no=번호[,번호…]` | 사람 계정 세션. `kind` = 식별표·피스·생산Lot(또는 tag·piece·lot) | PDF(라벨 한 장 = 한 쪽, 크기 `mt.label_size`). 없는 번호 404 |

- 권한: 기능 `MT.RECEIVE`(식별표·위치), `MT.CUT`·`MT.TRANSFER.VERIFY`(피스), 또는 03-11 화면의 출력 권한. 라벨의 공장이 읽기 공장이어야 한다(데이터 권한).
- 이 주소를 여는 것이 출력이다: 식별표·피스의 출력 횟수가 오르고 01 프로그램 사용 기록(`출력`, 화면 03-11)이 남는다. 이미 출력한 라벨에는 "재출력 n"이 찍힌다.
- 03-07·03-08·03-10의 [라벨 출력]·[라벨 재출력]과 03-11의 [출력]은 이 주소를 `open_url`로 돌려준다. POP는 단말의 라벨 프린터로 `POST /api/v1/pop/mt/tags/{식별표}/print`를 쓴다.
- `mes/main.py`가 `build_print_router(database, session_auth)`를 한 줄로 붙인다(첨부 라우터와 같은 방식).
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..sy.services import data_scope, has_func, prog_use_log, program_by_id, screen_auth
from . import label

MAX_LABELS = label.MAX_NOS


def build_print_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/mes/mt", tags=["mt"])
    user_dep = sa.dependency()

    @r.get("/labels", summary="식별표·kind=식별표·피스·생산Lot(또는 tag·piece·lot)·생산 Lot 라벨 PDF")
    def get_labels(kind: str = Query(...), no: str = Query(...), user: Principal = Depends(user_dep)):
        k = label.KINDS.get(kind)
        nos = [x.strip() for x in no.split(",") if x.strip()]
        if k is None:
            raise Invalid("라벨 종류는 식별표·kind=식별표·피스·생산Lot(또는 tag·piece·lot)·생산Lot입니다.")
        if not nos or len(nos) > MAX_LABELS:
            raise Invalid(f"라벨 번호는 1~{MAX_LABELS}개를 넣으십시오.")
        with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
            allowed = (has_func(user, "MT.RECEIVE", session=s) or has_func(user, "MT.CUT", session=s)
                       or has_func(user, "MT.TRANSFER.VERIFY", session=s) or screen_auth(s, user, "03-11").can_print)
            if not allowed:
                raise Forbidden("라벨을 출력할 권한이 없습니다.")
            plants = set(data_scope(user, "공장", session=s)["read"])
            try:
                pdf, infos = label.render_one(s, k, nos)
            except LookupError as e:
                raise NotFound(f"없는 번호입니다: {e}") from None
            if any(i["plant_seq"] not in plants for i in infos):
                raise Forbidden("이 공장의 라벨을 볼 수 있는 데이터 권한이 없습니다.")
            prog = program_by_id(s, "03-11")
            if prog is not None:
                prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq,
                             row_count=len(infos), params_summary=f"{k} {','.join(nos)}"[:500])
            s.flush()
            name = quote(f"label-{nos[0]}.pdf")
            return Response(content=pdf, media_type="application/pdf",
                            headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{name}",
                                     "X-Print-Count": ",".join(str(i["print_count"]) for i in infos)})

    return r
