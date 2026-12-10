"""표준류·도면·첨부 시험이 함께 쓰는 도우미(시험 데이터는 시연과 겹치지 않게 `TD…` 코드)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.web import Principal

from mes.modules.md.models import MdItem, MdProc, MdRouting, MdWorkcenter
from mes.modules.sy import attach_services as att
from mes.modules.sy import doc_render
from mes.modules.sy.models import SyEnv

SEED = {"erp_changed_at": datetime(2026, 1, 1), "if_request_id": "TEST", "erp_deleted": False}


def pdf(title: str = "시험 문서", pages: int = 2) -> bytes:
    return doc_render.make_placeholder_pdf(title, ["시험용 자리표시 PDF"], pages)


def png_bytes() -> bytes:
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    pix.clear_with(255)
    return pix.tobytes("png")


def mk_proc(s, cd: str = "TD50") -> int:
    p = s.query(MdProc).filter_by(proc_cd=cd).first()
    if p is None:
        p = MdProc(proc_cd=cd, proc_name=f"시험 공정 {cd}", proc_abbr=cd, is_proc_insp=False, is_last_default=False,
                   sort_no=0, remark="", use_yn=True, **SEED)
        s.add(p)
        s.flush()
    return p.proc_seq


def mk_item(s, item_no: str, grade: str = "사내", drawing_no: str | None = None) -> int:
    it = MdItem(item_no=item_no, item_name=f"시험 품목 {item_no}", spec="규격", asset_name="제품", base_unit_cd="EA",
                base_unit_name="개", proc_type=_any(s, "1107"),
                is_lot=False, material="SA", drawing_no=drawing_no, item_status=_any(s, "1105"),
                sec_grade=code("1511", grade, session=s), data_origin=code("1512", "자사", session=s),
                item_abbr=item_no[-6:], **SEED)
    s.add(it)
    s.flush()
    return it.item_seq


def _any(s, major: str) -> str:
    from mes.modules.sy.services import code_list

    return code_list(major, session=s)[0]["code"]


def mk_wc(s, cd: str, plant_seq: int) -> int:
    w = MdWorkcenter(wc_cd=cd, wc_name=f"시험 {cd}", wc_kind=_any(s, "6010"), plant_seq=plant_seq, prod_dept_cd="T900",
                     day_capa_min=0, use_yn=True, **SEED)
    s.add(w)
    s.flush()
    return w.wc_seq


def mk_routing(s, cd: str) -> int:
    r = MdRouting(routing_cd=cd, routing_name=f"시험 {cd}", routing_rev="01", rev_name="1차", use_yn=True, **SEED)
    s.add(r)
    s.flush()
    return r.routing_seq


def set_env(s, key: str, value: str) -> None:
    row = s.query(SyEnv).filter_by(env_key=key).one()
    row.env_value = value
    s.flush()


def principal(u, *, admin: bool = False) -> Principal:
    """`make_user`가 돌려준 사람 → 권한 처리에 넘길 Principal."""
    return Principal(user_seq=u.user_seq, user_id=u.user_id, user_name=u.user_id, emp_seq=u.worker_seq, is_admin=admin)


@contextmanager
def as_user(u):
    """이 블록 안의 작성자(`created_by`·`drafted_by`)를 u로."""
    with ctxmod.use(user_seq=u.user_seq, actor_kind="user"):
        yield


def put_file(s, name: str, data: bytes, grade: str = "사내", *, group: int | None = None, table: str = "td_test",
             src_seq: int | None = None, owner: str = "01"):
    """묶음 하나에 파일 하나. (묶음 키, 순번)."""
    res = att.attach_put(group, [(name, data)], grade, "자사", owner, table, src_seq, session=s)
    return res[0], res[1][0]


def make_std_doc(s, kind: str = "작업표준서", *, proc_cd: str = "TD50", grade: str = "사내", author=None,
                 with_file: bool = True, title: str = "시험 작업표준서", scope=({},), origin: str = "자사",
                 extract_grade: str | None = None):
    """표준류 문서 + 작성 개정 하나(본문 PDF 포함). (문서, 개정). `scope`의 원소 = `{item_seq, routing_seq, wc_seq}`."""
    from contextlib import nullcontext

    from mes.modules.md import doc_services as ds
    from mes.modules.md.models import MdStdDocScope

    proc = mk_proc(s, proc_cd)
    with as_user(author) if author else nullcontext():
        doc = ds.std_doc_create(kind, title, proc, session=s)
        for sc in scope:
            s.add(MdStdDocScope(doc_seq=doc.doc_seq, proc_seq=proc, **sc))
        s.flush()
        rev = ds.rev_create(kind, doc.doc_seq, change_summary="최초 작성", sec_grade=grade, data_origin=origin,
                            extract_grade=extract_grade if False else None, session=s)
        if with_file:
            att.attach_put(rev.attach_group_seq, [("body.pdf", pdf())], grade, origin, "01", "md_std_doc_rev",
                           rev.doc_rev_seq, session=s)
    return doc, rev


def make_doc_with_rev(s, grade: str = "사내"):
    return make_std_doc(s, grade=grade)[1]
