"""운영 공통 API: 메뉴, 변경내역 팝업, 결재상신·결재상태, 첨부파일관리 탭 (ERP 01 5.0절, 9.5절).

| 주소 | 응답 |
|---|---|
| `GET /api/v1/sy/menu` | `{menu: [대메뉴 → 프로세스 메뉴 → 화면], proc_menus: [그림 요소·연결선]}` |
| `GET /api/v1/sy/change-log?program_id=&table=&key=` | `{rows: [{changed_at, changed_by, action, table, row_key, field, before, after}]}`. 화면 읽기 권한 + `change_log.tables` 안의 테이블만 + 화면이 `change_log_check(session, user, table, key)`를 두면 문서 단위 권한(프로젝트 데이터 권한 등). 빈 키는 422(`match="prefix"` 화면만 예외), `%`·`_`는 문자 그대로. `changed_by`는 사용자가 없으면 작업 주체(`연동:gw-to-erp` 등), 그것도 없으면 `시스템` |
| `POST /api/v1/sy/appr/{doc_kind_cd}/{erp_doc_seq}/submit` | `{message, open_url, result}`. `@appr_access`로 등록한 문서 종류는 문서 단위 권한을 먼저 본다(없는 문서도 같은 403) |
| `GET /api/v1/sy/appr/{doc_kind_cd}/{erp_doc_seq}/status?round=` | `{head, steps, doc_url, rounds}`. 위와 같은 문서 단위 권한. ERP가 이벤트로 그릴 때 대외비 이상 문서의 의견은 `의견 비공개` |
| `GET /api/v1/sy/attach/{attach_group_seq}?program_id=` | `{rows: [{serl, file_key, name, size, grade, origin, uploader, uploaded_at}]}` |
| `GET /api/v1/sy/attach/{attach_group_seq}/{serl}?program_id=` | 파일(`Content-Type`은 늘 `application/octet-stream`, `attachment`) |
| `POST /api/v1/sy/attach?program_id=` (multipart `file`, `group_seq`, `sec_grade`(1~4), `data_origin`(1~3)) | `{group_seq, serl}`. 50MB를 넘으면 읽다가 끊고 422 |
| `DELETE /api/v1/sy/attach/{attach_group_seq}/{serl}?program_id=` | `{message}` |

**행 첨부**(화면이 `row_attach`를 둔 경우, 규격 2.5절): 위 네 주소가 `row_key`(쿼리, 올리기는 multipart 칸)를 더 받는다. 화면이 밝힌 테이블(`row_attach.table`)에서
`row_attach.key_col`이 `row_key`인 행이 그 첨부의 문서다. 그 행의 `attach_group_seq`가 `{attach_group_seq}`와 같아야 하고, 올릴 때 행에 묶음이 아직 없으면
서버가 새 묶음을 만들어 그 행의 `attach_group_seq`에 바로 건다(저장 버튼과 무관). 행 단위 권한·등급·삭제 규칙은 화면의 `row_attach_check(session, user, row, op)`·
`row_attach_grade(session, row)`가 정한다(`op`는 `read`·`add`·`delete`).
"""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from plant_common import attach as attachmod
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import REGISTRY
from plant_common.screen.values import to_json_value
from plant_common.web import Principal, SessionAuth

from ...db import Base
from ..hr.models import HrEmp
from . import appr
from .attach_row import add_row_file, load_row
from .models import (
    SyApprDocCfg, SyApprDocProg, SyDataChangeLog, SyGroupMenuAuth, SyProcMenu, SyProcMenuItem, SyProcMenuLink,
    SyAttachGroup, SyProgram, SyUser,
)

MAX_UPLOAD = 50 * 1024 * 1024
SEC_GRADES = (1, 2, 3, 4)  # 공개·사내·대외비·통제기술 (ERP 개요 4.9절)
DATA_ORIGINS = (1, 2, 3)  # 자사·발주처 제공·라이선서 제공
from .services import screen_auth
from plant_common.codes import code_name, codes_of


def build_sy_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/sy", tags=["sy"])
    user_dep = sa.dependency()

    @r.get("/menu", summary="업무 메뉴와 프로세스 메뉴")
    def menu(user: Principal = Depends(user_dep)):
        with database.session() as s:
            menus = list(s.scalars(select(SyProcMenu).where(SyProcMenu.use_yn == True).order_by(SyProcMenu.sort_order)))  # noqa: E712
            if not user.is_admin:
                granted = set(s.scalars(select(SyGroupMenuAuth.proc_menu_seq)
                                        .where(SyGroupMenuAuth.group_seq.in_(user.group_seqs or [-1]))))
                menus = [m for m in menus if m.proc_menu_seq in granted]
            progs = {p.program_seq: p for p in s.scalars(select(SyProgram))}
            by_id = {m.proc_menu_seq: m for m in s.scalars(select(SyProcMenu))}
            tree: dict[str, dict] = {}
            proc_menus = []
            auth_cache: dict[str, bool] = {}
            for m in menus:
                main = code_name(m.main_menu) or "기타"
                node = tree.setdefault(main, {"id": m.main_menu, "name": main, "children": []})
                items = list(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq)
                                       .order_by(SyProcMenuItem.sort_order, SyProcMenuItem.serl)))
                screens = []
                for it in items:
                    p = progs.get(it.program_seq) if it.program_seq else None
                    if p is None or not it.show_in_menu or p.phase != 1 or not p.use_yn:
                        continue
                    if p.program_id not in auth_cache:
                        auth_cache[p.program_id] = screen_auth(s, user, p.program_id).can_read
                    snode = {"id": p.program_id, "name": p.site_name or it.disp_name or p.program_name,
                            "program_id": p.program_id, "api_prefix": p.api_prefix,
                            "module": (p.api_prefix or "").split("/")[3] if p.api_prefix else None,
                            "can_read": auth_cache[p.program_id],
                            "implemented": p.program_id in REGISTRY}
                    fixed = _fixed_cond(p.program_id, it.disp_name)
                    if fixed:
                        # 같은 프로그램이라도 고정 조건이 다르면 다른 노드(규격 2.6절). id는 주소 꼴로 서로 다르게
                        snode["cond"] = fixed
                        snode["id"] = p.program_id + "?" + "&".join(f"{k}={v}" for k, v in fixed.items())
                        snode["name"] = it.disp_name
                    screens.append(snode)
                node["children"].append({"id": m.proc_menu_id, "name": m.proc_menu_name, "children": screens})
                links = list(s.scalars(select(SyProcMenuLink).where(SyProcMenuLink.proc_menu_seq == m.proc_menu_seq)))
                proc_menus.append({
                    "id": m.proc_menu_id, "name": m.proc_menu_name, "bundle": code_name(m.bundle),
                    "main_menu": main, "purpose": m.purpose, "overview": m.overview,
                    "items": [{"serl": it.serl, "name": it.disp_name, "kind": code_name(it.elem_kind),
                               "program_id": progs[it.program_seq].program_id if it.program_seq in progs else None,
                               "target_menu_id": by_id[it.target_proc_menu_seq].proc_menu_id
                               if it.target_proc_menu_seq in by_id else None,
                               "tooltip": it.tooltip, "icon": it.icon_name, "x": it.pos_x, "y": it.pos_y}
                              for it in items],
                    # 1차는 연결선이 비어 있으면 시트 순서대로 잇는다(5.38절)
                    "links": [{"from": lk.from_serl, "to": lk.to_serl, "label": lk.label, "dashed": lk.is_dashed}
                              for lk in links],
                })
            order = [c["name"] for c in codes_of("1021", session=s)]
            menu_list = sorted(tree.values(), key=lambda n: order.index(n["name"]) if n["name"] in order else 99)
            return {"menu": menu_list, "proc_menus": proc_menus}

    @r.get("/change-log", summary="변경내역 팝업 (규격 2.5절)")
    def change_log(program_id: str = Query(...), table: str = Query(...), key: str = Query(...),
                   user: Principal = Depends(user_dep)):
        """그 화면의 읽기 권한이 있고, 요청한 테이블이 그 화면 정의의 `change_log.tables` 안에 있어야 한다.
        화면이 `change_log_check(session, user, table, key)`를 두면 그것도 통과해야 한다(문서 단위 권한, 거절은 `Forbidden`).
        `key`의 `%`·`_`는 문자 그대로 찾고, 빈 키는 `match="prefix"`를 정의한 화면이 아니면 422다.
        금액 권한이 없으면 화면 정의에서 `amount`인 칸의 변경 전후 값을 가린다."""
        tables = [t.strip() for t in table.split(",") if t.strip()]
        scr = REGISTRY.get(program_id)
        if scr is None or scr.change_log is None:
            raise Forbidden("이 화면에는 변경내역이 없습니다.")
        if not tables or not set(tables) <= set(scr.change_log.tables):
            raise Forbidden("이 화면에서 볼 수 없는 변경내역입니다.")
        key = key.strip()
        if not key and scr.change_log.match != "prefix":
            raise Invalid("변경내역을 볼 행을 고르십시오.", [FieldError("cond", None, "key", "변경내역을 볼 행의 키가 비어 있습니다.")])
        with database.session() as s:
            auth = screen_auth(s, user, program_id)
            if not auth.can_read:
                raise Forbidden(f"'{scr.name}' 화면의 권한이 없습니다.")
            check = getattr(scr, "change_log_check", None)  # 화면이 문서 단위 권한을 더 건다
            if check is not None:
                for t in tables:
                    check(s, user, t, key)
            masked = set() if auth.can_amount else {f.name for f in scr.all_fields() if f.amount}
            key_col = SyDataChangeLog.row_key
            esc = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            match = (key_col.like(f"{esc}%", escape="\\") if scr.change_log.match == "prefix"
                     else (key_col == key) | key_col.like(f"{esc},%", escape="\\"))
            q = (select(SyDataChangeLog).where(SyDataChangeLog.table_name.in_(tables)).where(match)
                 .order_by(SyDataChangeLog.log_seq.desc()).limit(500))
            names: dict[int, str] = {}
            rows = []
            for lg in s.scalars(q):
                if lg.worker_user_seq and lg.worker_user_seq not in names:
                    u = s.get(SyUser, lg.worker_user_seq)
                    e = s.get(HrEmp, u.emp_seq) if u and u.emp_seq else None
                    names[lg.worker_user_seq] = e.emp_name if e else (u.user_id if u else str(lg.worker_user_seq))
                who = names.get(lg.worker_user_seq) if lg.worker_user_seq else (lg.actor_label or "시스템")
                changes = json.loads(lg.changes or "{}")
                fields = [(k, v) for k, v in changes.items() if isinstance(v, list) and len(v) == 2]
                if not fields:
                    rest = {k: v for k, v in changes.items() if k not in masked}
                    rows.append({"changed_at": lg.created_at, "changed_by": who, "action": lg.work_kind,
                                 "table": lg.table_name, "row_key": lg.row_key, "field": None, "before": None,
                                 "after": json.dumps(rest, ensure_ascii=False) if rest else None})
                for f, (before, after) in fields:
                    if f in masked:
                        before = after = None
                    rows.append({"changed_at": lg.created_at, "changed_by": who, "action": lg.work_kind,
                                 "table": lg.table_name, "row_key": lg.row_key, "field": f,
                                 "before": before, "after": after})
            return to_json_value({"rows": rows})

    def _doc_screen_auth(s, user, doc_kind_cd):
        c = appr.doc_cfg(s, doc_kind_cd)
        prog_row = s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == c.doc_kind_seq)).first()
        p = s.get(SyProgram, prog_row.program_seq) if prog_row and prog_row.program_seq else None
        if p is None:
            raise Conflict(f"전자결재문서설정 '{c.doc_kind_name}'에 화면이 등록되지 않았습니다.")
        return screen_auth(s, user, p.program_id), p

    @r.post("/appr/{doc_kind_cd}/{erp_doc_seq}/submit", summary="결재상신 (7.9절)")
    def appr_submit(doc_kind_cd: str, erp_doc_seq: int, user: Principal = Depends(user_dep)):
        kept: Conflict | None = None
        with database.session() as s:
            a, p = _doc_screen_auth(s, user, doc_kind_cd)
            if not a.can_rw:
                raise Forbidden("이 문서 화면의 읽고쓰기 권한이 없습니다.")
            with ctxmod.use(program_seq=p.program_seq, program_id=p.program_id):
                try:
                    return appr.submit(doc_kind_cd, erp_doc_seq, user, session=s)
                except appr._Keep as e:  # 링크 정리(만료 표시 등)는 남기고 오류를 보인다
                    kept = Conflict(e.message)
        raise kept

    @r.get("/appr/{doc_kind_cd}/{erp_doc_seq}/status", summary="결재상태 (IF-GW-05)")
    def appr_status(doc_kind_cd: str, erp_doc_seq: int, round: int | None = None, user: Principal = Depends(user_dep)):
        with database.session() as s:
            a, _ = _doc_screen_auth(s, user, doc_kind_cd)
            if not a.can_read:
                raise Forbidden("이 문서 화면의 권한이 없습니다.")
            return to_json_value(appr.status(doc_kind_cd, erp_doc_seq, user, appr_round=round, session=s))

    # ---------------- 첨부파일관리 탭 (규격 2.5절, ERP 01 5.0·6.10절) ----------------

    def _attach_doc(s, user: Principal, program_id: str, group_seq: int | None, *, need_rw: bool):
        """화면 권한 + 묶음이 이 화면의 문서 것인지 서버 값으로 대조한다. (화면, 테이블, 문서 행 dict|None)를 돌려준다.

        대조: 화면 클래스의 `attach_source`(머리 테이블, 키 칸) ↔ 묶음의 `src_table`, 그리고 그 테이블에서
        `attach_group_seq`가 이 묶음인 문서. 아직 어느 문서에도 저장되지 않은 새 묶음은 만든 사람만 쓴다.
        화면이 `attach_check(session, user, doc, need_rw)`를 두면 문서를 찾은 뒤 부른다(문서 단위 권한, 거절은 `Forbidden`).
        """
        scr = REGISTRY.get(program_id)
        if scr is None or not scr.attach or scr.attach_source is None:
            raise Forbidden("이 화면에는 첨부파일관리가 없습니다.")
        auth = screen_auth(s, user, program_id)
        if not auth.can_read or (need_rw and not auth.can_rw):
            raise Forbidden(f"'{scr.name}' 화면의 {'읽고쓰기' if need_rw else '읽기'} 권한이 없습니다.")
        table_name, _key = scr.attach_source
        if group_seq is None:
            return scr, table_name, None
        g = s.get(SyAttachGroup, group_seq)
        if g is None:
            raise NotFound("없는 첨부 묶음입니다.")
        if g.src_table != table_name:
            raise Forbidden("이 화면의 첨부 묶음이 아닙니다.")
        t = Base.metadata.tables[table_name]
        doc = s.execute(select(t).where(t.c.attach_group_seq == group_seq)).mappings().first()
        if doc is None and g.created_by != user.user_seq:
            raise Forbidden("이 화면의 첨부 묶음이 아닙니다.")
        check = getattr(scr, "attach_check", None)  # 화면이 문서 단위 권한(예: 프로젝트 데이터 권한)을 더 건다
        if check is not None and doc is not None:
            check(s, user, dict(doc), need_rw)
        return scr, table_name, (dict(doc) if doc else None)

    def _assert_doc_open(doc: dict | None) -> None:
        """확정·결재중 문서는 첨부 추가·삭제를 막는다(ERP 01 5.0절)."""
        if not doc:
            return
        if doc.get("is_confirmed"):
            raise Conflict("확정된 문서의 첨부는 바꿀 수 없습니다.")
        if doc.get("status") and code_name(doc["status"]) in ("확정", "완료"):
            raise Conflict("확정된 문서의 첨부는 바꿀 수 없습니다.")
        if doc.get("appr_status") and code_name(doc["appr_status"]) in ("결재중", "보류", "결재완료"):
            raise Conflict("결재 중이거나 결재가 끝난 문서의 첨부는 바꿀 수 없습니다.")

    @r.get("/attach/{group_seq}", summary="첨부파일관리 탭 목록")
    def attach_list(group_seq: int, program_id: str = Query(...), row_key: str | None = Query(None),
                    user: Principal = Depends(user_dep)):
        with database.session() as s:
            if row_key is not None:
                load_row(s, user, program_id, row_key, group_seq, op="read")
            else:
                _attach_doc(s, user, program_id, group_seq, need_rw=False)
            rows = []
            for f in attachmod.list_files(group_seq, session=s):
                up = s.get(SyUser, f.created_by) if f.created_by else None
                rows.append({"serl": f.serl, "file_key": attachmod.file_key(f.attach_group_seq, f.serl),
                             "name": f.file_name, "size": f.file_size, "grade": f.sec_grade, "origin": f.data_origin,
                             "uploader": up.user_id if up else None, "uploaded_at": f.created_at})
            return to_json_value({"rows": rows})

    @r.get("/attach/{group_seq}/{serl}", summary="첨부 파일 내려받기")
    def attach_get(group_seq: int, serl: int, program_id: str = Query(...), row_key: str | None = Query(None),
                   user: Principal = Depends(user_dep)):
        with database.session() as s:
            if row_key is not None:
                load_row(s, user, program_id, row_key, group_seq, op="read")
            else:
                _attach_doc(s, user, program_id, group_seq, need_rw=False)
            row, data = attachmod.read_file(group_seq, serl, session=s)
            # 올린 사람이 준 Content-Type은 믿지 않는다(브라우저가 내려받은 파일을 화면처럼 해석하지 않게)
            return Response(content=data, media_type="application/octet-stream",
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(row.file_name)}",
                                     "X-Content-Type-Options": "nosniff"})

    @r.post("/attach", summary="첨부 파일 올리기")
    async def attach_upload(program_id: str = Query(...), file: UploadFile = File(...),
                            group_seq: int | None = Form(None), sec_grade: int | None = Form(None),
                            data_origin: int | None = Form(None), row_key: str | None = Form(None),
                            user: Principal = Depends(user_dep)):
        if sec_grade is not None and sec_grade not in SEC_GRADES:
            raise Invalid("파일 등급 값이 맞지 않습니다.", [FieldError("attach", None, "sec_grade", "파일 등급은 1(공개)~4(통제기술)입니다.")])
        if data_origin is not None and data_origin not in DATA_ORIGINS:
            raise Invalid("자료 출처 값이 맞지 않습니다.", [FieldError("attach", None, "data_origin", "자료 출처는 1(자사)~3(라이선서 제공)입니다.")])
        chunks: list[bytes] = []
        total = 0
        while chunk := await file.read(1024 * 1024):  # 다 읽은 뒤가 아니라 읽으면서 한도에서 끊는다
            total += len(chunk)
            if total > MAX_UPLOAD:
                raise Invalid(f"파일은 {MAX_UPLOAD // (1024 * 1024)}MB까지 올릴 수 있습니다.")
            chunks.append(chunk)
        data = b"".join(chunks)
        with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
            if row_key is not None:
                gseq, serl = add_row_file(s, user, program_id, row_key, file.filename or "file", data, sec_grade=sec_grade,
                                          data_origin=data_origin, content_type=file.content_type)
                return {"group_seq": gseq, "serl": serl}
            scr, table_name, doc = _attach_doc(s, user, program_id, group_seq, need_rw=True)
            _assert_doc_open(doc)
            doc_grade = doc.get("sec_grade") if doc else None
            if doc_grade is not None and (sec_grade is None or sec_grade < doc_grade):
                raise Invalid("파일 등급은 문서 등급보다 낮게 둘 수 없습니다.",
                              [FieldError("attach", None, "sec_grade", "파일 등급은 문서 등급보다 낮게 둘 수 없습니다.")])
            gseq, serl = attachmod.add_file(group_seq, file.filename or "file", data, src=(table_name, None),
                                            sec_grade=sec_grade, data_origin=data_origin, doc_grade=doc_grade,
                                            content_type=file.content_type, session=s)
            log_change("sy_attach_file", f"{gseq},{serl}", "추가", {"file_name": [None, file.filename]}, session=s)
            return {"group_seq": gseq, "serl": serl}

    @r.delete("/attach/{group_seq}/{serl}", summary="첨부 파일 삭제")
    def attach_delete(group_seq: int, serl: int, program_id: str = Query(...), row_key: str | None = Query(None),
                      user: Principal = Depends(user_dep)):
        with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
            if row_key is not None:
                load_row(s, user, program_id, row_key, group_seq, op="delete")
                attachmod.delete_file(group_seq, serl, session=s)
                log_change("sy_attach_file", f"{group_seq},{serl}", "삭제", None, session=s)
                return {"message": "삭제했습니다."}
            _, _, doc = _attach_doc(s, user, program_id, group_seq, need_rw=True)
            _assert_doc_open(doc)
            attachmod.delete_file(group_seq, serl, session=s)
            log_change("sy_attach_file", f"{group_seq},{serl}", "삭제", None, session=s)
            return {"message": "삭제했습니다."}

    return r


def _fixed_cond(program_id: str, disp_name: str | None) -> dict | None:
    """메뉴 항목의 고정 조건: 화면이 `menu_variant_cond`를 두면 표시명 끝 괄호 안 낱말이 그 조건의 값이다."""
    scr = REGISTRY.get(program_id)
    if scr is None or not getattr(scr, "menu_variant_cond", None) or not disp_name:
        return None
    m = re.search(r"\(([^()]+)\)\s*$", disp_name)
    if not m or m.group(1) == "전체":
        return None
    return {scr.menu_variant_cond: m.group(1)}


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name)


_ = SyApprDocCfg
