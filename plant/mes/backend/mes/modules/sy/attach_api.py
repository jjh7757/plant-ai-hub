"""공용 화면 틀의 첨부파일관리 탭이 부르는 주소 (화면 정의 규격 2.5절, MES 01 7.11절).

| 주소 | 응답 |
|---|---|
| `GET /api/v1/mes/sy/attach/{묶음}?program_id=` | `{rows: [{serl, file_key, name, size, grade, origin, uploader, uploaded_at, ...}]}` |
| `GET /api/v1/mes/sy/attach/{묶음}/{serl}?program_id=&page=&ctx=` | `attach_get` 판정대로: 내려받기 = 파일, 화면보기 = 워터마크를 덮은 쪽 이미지(PNG), 거부 = 403 |
| `POST /api/v1/mes/sy/attach?program_id=` (multipart `file`, `group_seq`, `sec_grade`, `data_origin`) | `{group_seq, serl, warnings}` |
| `DELETE /api/v1/mes/sy/attach/{묶음}/{serl}?program_id=` | `{message}` (삭제 표시만) |

ERP 견본(`erp/modules/sy/api.py`)과 모양은 같고 규칙이 MES다: 등급은 코드(1511)이고 목록의 `grade`·`origin`은 이름으로 준다
(화면 틀은 올리기 때 정수 1~4·1~3을 보내고 서버가 코드로 바꾼다). 묶음이 그 화면의 문서 것인지는 화면의 `attach_source`
(표, 키 칸)와 그 표에서 이름이 `attach_group_seq`로 끝나는 칸이 이 묶음인 행으로 대조한다.
`ANY_GROUP_SCREENS`의 조회 화면(01-22)은 묶음 대조 없이 읽기만 한다.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import or_, select

from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import REGISTRY
from plant_common.screen.values import to_json_value
from plant_common.web import Principal, SessionAuth

from ...db import Base
from . import attach_services as att
from .models import SyAttachGroup, SyUser
from .services import _grade_code, code, code_name, grade_level, screen_auth

ANY_GROUP_SCREENS = {"01-22"}  # 첨부파일조회: 묶음의 문서를 따지지 않고 읽기 권한으로 본다
HARD_MAX_UPLOAD = 1024 * 1024 * 1024  # 읽기 전 안전 한도. 실제 한도는 `att.max_file_mb`(attach_put)


def _file_key_cols(table) -> list:
    """첨부 묶음 칸: 이름이 `attach_group_seq`로 끝나는 모든 칸(`attach_group_seq`·`extract_attach_group_seq`·`chart_attach_group_seq` …)."""
    return [c for c in table.c if c.name.endswith("attach_group_seq")]


def build_attach_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/mes/sy", tags=["sy"])
    user_dep = sa.dependency()

    def _attach_doc(s, user: Principal, program_id: str, group_seq: int | None, *, need_rw: bool):
        """화면 권한 + 묶음이 이 화면 문서의 것인지 확인한다. (화면, 표 이름, 문서 행 dict|None)."""
        scr = REGISTRY.get(program_id)
        if scr is None:
            raise Forbidden("알 수 없는 화면입니다.")
        any_group = program_id in ANY_GROUP_SCREENS
        if not any_group and (not scr.attach or scr.attach_source is None):
            raise Forbidden("이 화면에는 첨부파일관리가 없습니다.")
        auth = screen_auth(s, user, program_id)
        if not auth.can_read or (need_rw and not auth.can_rw):
            raise Forbidden(f"'{scr.name}' 화면의 {'읽고쓰기' if need_rw else '읽기'} 권한이 없습니다.")
        if any_group:
            if need_rw:
                raise Forbidden("이 화면에서는 첨부를 바꿀 수 없습니다.")
            return scr, None, None
        table_name, _key = scr.attach_source
        if group_seq is None:
            return scr, table_name, None
        g = s.get(SyAttachGroup, group_seq)
        if g is None:
            raise NotFound("없는 첨부 묶음입니다.")
        if g.src_table != table_name:
            raise Forbidden("이 화면의 첨부 묶음이 아닙니다.")
        t = Base.metadata.tables[table_name]
        cols = _file_key_cols(t)
        doc = s.execute(select(t).where(or_(*[c == group_seq for c in cols]))).mappings().first() if cols else None
        if doc is None and g.created_by != user.user_seq:  # 아직 어느 문서에도 저장되지 않은 새 묶음은 만든 사람만
            raise Forbidden("이 화면의 첨부 묶음이 아닙니다.")
        return scr, table_name, (dict(doc) if doc else None)

    def _assert_doc_open(s, table_name: str | None, doc: dict | None) -> None:
        """개정은 `작성`일 때만 첨부를 바꾼다. 확정 표시(`is_confirmed`)가 있는 문서도 막는다."""
        if not doc:
            return
        if doc.get("is_confirmed"):
            raise Conflict("확정된 문서의 첨부는 바꿀 수 없습니다.")
        if table_name in att.REV_TABLES and code_name(doc.get("status"), session=s) != "작성":
            raise Conflict("작성 중인 개정의 첨부만 바꿀 수 있습니다.")

    @r.get("/attach/{group_seq}", summary="첨부파일관리 탭 목록")
    def attach_list(group_seq: int, program_id: str = Query(...), user: Principal = Depends(user_dep)):
        with database.session() as s:
            _attach_doc(s, user, program_id, group_seq, need_rw=False)
            rows = []
            for f in att.attach_list(group_seq, session=s):
                up = s.get(SyUser, f["created_by"]) if f["created_by"] else None
                rows.append({"serl": f["serl"], "file_key": f"{group_seq}-{f['serl']}", "name": f["file_name"],
                             "size": f["file_size"], "grade": code_name(f["sec_grade"], session=s),
                             "origin": code_name(f["data_origin"], session=s), "uploader": up.user_id if up else None,
                             "uploaded_at": f["created_at"], "grade_level": grade_level(f["sec_grade"], session=s),
                             "fetch_status": f["fetch_status"]})
            return to_json_value({"rows": rows})

    @r.get("/attach/{group_seq}/{serl}", summary="첨부 파일 내려받기·화면 보기")
    def attach_get(group_seq: int, serl: int, program_id: str = Query(...), page: int | None = Query(None, ge=1),
                   ctx: str | None = Query(None), user: Principal = Depends(user_dep)):
        with database.session() as s:
            _attach_doc(s, user, program_id, group_seq, need_rw=False)
            who = user
            if page is not None:
                png, total = att.attach_render(group_seq, serl, page, who, att.CH_ADMIN, ctx or program_id, session=s)
                return Response(content=png, media_type="image/png",
                                headers={"Cache-Control": "no-store", "X-Page-Count": str(total),
                                         "Content-Disposition": "inline"})
            if att.attach_peek(group_seq, serl, who, att.CH_ADMIN, session=s) == "화면보기":
                png, total = att.attach_render(group_seq, serl, 1, who, att.CH_ADMIN, ctx or program_id, session=s)
                return Response(content=png, media_type="image/png",
                                headers={"Cache-Control": "no-store", "X-Page-Count": str(total),
                                         "Content-Disposition": "inline"})
            info = att.attach_get(group_seq, serl, who, att.CH_ADMIN, ctx or program_id, session=s)  # 판정 + 기록
            if info["mode"] == "거부":
                s.commit()  # 거부 기록은 남긴다(예외는 롤백하므로 먼저 커밋)
                raise Forbidden(info["reason"] or "열람할 수 없는 파일입니다.")
            row, data = att.attach_read(group_seq, serl, session=s)
            return Response(content=data, media_type=row.content_type or "application/octet-stream",
                            headers={"Cache-Control": "no-store",
                                     "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.file_name)}"})

    @r.post("/attach", summary="첨부 파일 올리기")
    async def attach_upload(program_id: str = Query(...), file: UploadFile = File(...),
                            group_seq: int | None = Form(None), sec_grade: str | None = Form(None),
                            data_origin: str | None = Form(None), user: Principal = Depends(user_dep)):
        data = await file.read()
        if len(data) > HARD_MAX_UPLOAD:
            raise Invalid("파일이 너무 큽니다.")
        with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
            scr, table_name, doc = _attach_doc(s, user, program_id, group_seq, need_rw=True)
            _assert_doc_open(s, table_name, doc)
            grade = _grade_code(int(sec_grade) if sec_grade and sec_grade.isdigit() and len(sec_grade) < 7 else sec_grade, s)
            doc_grade = doc.get("sec_grade") if doc else None
            if doc_grade is not None and (grade is None or grade_level(grade, session=s) < grade_level(doc_grade, session=s)):
                raise Invalid("파일 등급은 문서 등급보다 낮게 둘 수 없습니다.")
            owner = program_id.lstrip("P").split("-")[0][:2]
            res = att.attach_put(group_seq, [(file.filename or "file", data, file.content_type)], grade, data_origin, owner,
                                 table_name, None, "업로드", session=s)
            gseq, serls = res
            log_change("sy_attach_file", f"{gseq},{serls[0]}", "추가", {"file_name": [None, file.filename]}, session=s)
            return {"group_seq": gseq, "serl": serls[0], "warnings": res.warnings}

    @r.delete("/attach/{group_seq}/{serl}", summary="첨부 파일 삭제(삭제 표시)")
    def attach_delete(group_seq: int, serl: int, program_id: str = Query(...), user: Principal = Depends(user_dep)):
        with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
            _, table_name, doc = _attach_doc(s, user, program_id, group_seq, need_rw=True)
            _assert_doc_open(s, table_name, doc)
            att.attach_delete(group_seq, serl, f"업무 화면({program_id})에서 삭제", session=s)
            log_change("sy_attach_file", f"{group_seq},{serl}", "삭제", None, session=s)
            return {"message": "삭제했습니다. 파일은 보존 기한이 지난 뒤 정리됩니다."}

    return r
