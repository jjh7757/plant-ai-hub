"""전자결재문서설정 (ERP 01 5.43절, 4.6·7.9절) — 결재로 넘기는 문서 종류와 그 문서가 있는 화면.

메뉴 위치는 환경설정(개발자) > 그룹웨어 > 전자결재문서설정이라 [운영] 운영환경설정(개발자) 메뉴에 있고 Administrator만 연다(8.1절).
위 시트(문서 종류)와 아래 시트(그 문서의 화면)가 한 화면에 함께 조회·저장된다. 아래 행은 `결재문서번호`로 위 행에 묶는다.

규칙(5.43절):
- 결재문서번호는 저장 뒤 바꿀 수 없다.
- 진행 중(작성중·결재중·보류) 결재 연동 건이 있는 문서 종류는 사용여부를 끌 수 없다.
- 결재 연동 건(상신 이력)이 있는 문서 종류는 지울 수 없다. 사용여부를 끈다.
- 확정명·진행명·출력서비스명은 코드에 등록된 처리(`plant_common.approval`) 가운데서 고른다. 값을 바꾸거나 새로 넣을 때 검사한다
  (02·03·05가 처리를 등록하기 전에 seed에 들어 있는 이름은 바꾸지 않는 한 그대로 둔다).
- 확정취소체크레벨은 0·1·2.
- 아래 시트의 머리테이블(회색)은 서버가 정한다: 그 화면의 Seq컨트롤명·번호컨트롤명과 `appr_status`·`appr_doc_id`·`appr_round`를
  모두 가진 테이블이 하나일 때 그 테이블(화면이 `change_log`·`attach_source`로 밝힌 테이블을 먼저 본다). 하나로 정해지지 않으면 거절한다.
"""

from __future__ import annotations

from sqlalchemy import delete, func, select

from plant_common import approval as reg
from plant_common.codes import code
from plant_common.errors import Conflict, Errors
from plant_common.screen import REGISTRY, ChangeLog, F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ....db import Base
from ..models import SyApprDocCfg, SyApprDocProg, SyApprLink, SyProgram
from .FrmWSYProcMenu import program_help  # noqa: F401  코드도움 `sy_program`을 같이 쓴다(import만으로 등록된다)

LEVELS = [{"value": 0, "label": "0 확인 없음"}, {"value": 1, "label": "1 다음 단계 문서가 없을 때만"},
          {"value": 2, "label": "2 취소 불가"}]
APPR_COLS = ("appr_status", "appr_doc_id", "appr_round")

DOC_COLS = [
    F("doc_kind_seq", "문서종류", "int", hidden=True, readonly=True),
    F("use_yn", "사용여부", "check", width=60),
    F("sort_order", "조회순서", "int", width=60),
    F("doc_kind_cd", "결재문서번호", required=True, key_edit=True, width=120),
    F("doc_kind_name", "결재문서명", required=True, width=140),
    F("confirm_yn", "확정여부", "check", width=60),
    F("confirm_name", "확정명", width=110),
    F("cancel_check_level", "확정취소체크레벨", "select", options=LEVELS, width=150),
    F("progress_yn", "진행여부", "check", width=60),
    F("progress_name", "진행명", width=110),
    F("print_service", "출력서비스명", width=130),
    F("print_method", "출력메서드명", width=110),
    F("gw_form_cd", "그룹웨어양식코드", required=True, width=120),
    F("gw_form_name", "그룹웨어양식명", width=160),
    F("title_format", "제목형식", required=True, width=220),
    F("confirm_target", "확정대상업무", "code", major="1020", width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
PROG_COLS = [
    F("doc_kind_seq", "문서종류", "int", hidden=True, readonly=True),
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("doc_kind_cd", "결재문서번호", required=True, key_edit=True, width=120),
    F("program_seq", "프로그램ID", "help", help="sy_program", required=True, width=170),
    F("program_nm", "프로그램명", readonly=True, width=160),
    F("seq_ctrl_name", "Seq컨트롤명", required=True, width=120),
    F("no_ctrl_name", "번호컨트롤명", required=True, width=120),
    F("head_table", "머리테이블", readonly=True, width=140),
]


def find_head_table(program_id: str, seq_col: str, no_col: str) -> tuple[str | None, str | None]:
    """(테이블, 오류 문구). 5.43절 머리테이블."""
    need = {seq_col, no_col, *APPR_COLS}
    cands = [t.name for t in Base.metadata.sorted_tables if need <= {c.name for c in t.columns}]
    scr = REGISTRY.get(program_id)
    if scr is not None:
        hint = list(scr.change_log.tables if scr.change_log else []) + ([scr.attach_source[0]] if scr.attach_source else [])
        narrowed = [c for c in cands if c in hint]
        cands = narrowed or cands
    if len(cands) == 1:
        return cands[0], None
    if not cands:
        return None, (f"'{seq_col}'·'{no_col}'와 결재 칸({', '.join(APPR_COLS)})을 모두 가진 테이블이 없습니다. "
                      "컨트롤명을 확인하십시오.")
    return None, f"머리테이블을 하나로 정할 수 없습니다({', '.join(cands)}). 컨트롤명을 확인하십시오."


def _unregistered(table: dict, name: str | None, old: str | None) -> bool:
    return bool(name) and name != old and name not in table


@screen("FrmWSYApprDocCfg")
class ApprDocCfgScreen(Screen):
    name = "전자결재문서설정"
    kind = "입력"
    change_log = ChangeLog(tables=["sy_appr_doc_cfg"], key="doc_kind_seq")
    # 위 시트의 행을 고르면 그 문서 종류로 다시 조회해 아래 시트만 바꾼다(규격 2.6절 select_query)
    sheets = [Sheet(id="doc", label="결재 문서 종류", key=["doc_kind_seq"], columns=DOC_COLS, select_query=True),
              Sheet(id="prog", label="문서가 있는 화면", key=["doc_kind_seq", "serl"], columns=PROG_COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        docs = list(s.scalars(select(SyApprDocCfg).order_by(SyApprDocCfg.sort_order, SyApprDocCfg.doc_kind_seq)))
        cd_of = {d.doc_kind_seq: d.doc_kind_cd for d in docs}
        progs = {p.program_seq: p for p in s.scalars(select(SyProgram))}
        # 아래 시트: 고른 문서 종류의 화면. 키 없이 조회하면 첫 문서 종류의 화면을 보인다
        sel = int((key or {}).get("doc_kind_seq") or 0) or (docs[0].doc_kind_seq if docs else 0)
        prog_rows = []
        for r in s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == sel)
                           .order_by(SyApprDocProg.serl)):
            p = progs.get(r.program_seq)
            prog_rows.append({"doc_kind_seq": r.doc_kind_seq, "serl": r.serl, "doc_kind_cd": cd_of.get(r.doc_kind_seq),
                              "program_seq": r.program_seq, "program_cd": p.program_id if p else None,
                              "program_nm": (p.site_name or p.program_name) if p else None,
                              "seq_ctrl_name": r.seq_ctrl_name, "no_ctrl_name": r.no_ctrl_name, "head_table": r.head_table})
        if key:
            return {"head": None, "sheets": {"prog": {"rows": prog_rows}}}
        return {"head": None, "sheets": {"doc": {"rows": [{c.name: getattr(d, c.name) for c in DOC_COLS} for d in docs]},
                                         "prog": {"rows": prog_rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        in_progress = [code("1009", x) for x in ("작성중", "결재중", "보류")]
        for i, r in enumerate(sheets.get("doc", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            n += 1
            if st == "A":
                cd = str(r.get("doc_kind_cd") or "").strip()
                if s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == cd)).first() is not None:
                    errs.add("doc", i, "doc_kind_cd", f"결재문서번호 {cd}가 이미 있습니다.")
                    continue
                d = SyApprDocCfg(doc_kind_cd=cd, use_yn=True, cancel_check_level=0)
                apply(d, r, DOC_COLS, is_new=True)
                self._check_names(d, None, i, errs)
                self._check_level(d, i, errs)
                s.add(d)
                continue
            d = s.get(SyApprDocCfg, r.get("doc_kind_seq"))
            if d is None:
                errs.add("doc", i, "doc_kind_seq", "이미 지워졌거나 없는 문서 종류입니다. 다시 조회하십시오.")
                continue
            if st == "D":
                if s.scalar(select(func.count()).select_from(SyApprLink).where(SyApprLink.doc_kind_seq == d.doc_kind_seq)):
                    raise Conflict(f"{d.doc_kind_name}은(는) 결재 상신 이력이 있어 지울 수 없습니다. 사용여부를 끄십시오.")
                s.execute(delete(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == d.doc_kind_seq))
                s.delete(d)
                continue
            check_updated_at(d, r.get("updated_at"))
            if str(r.get("doc_kind_cd") or "") != d.doc_kind_cd:
                errs.add("doc", i, "doc_kind_cd", "결재문서번호는 저장한 뒤에는 바꿀 수 없습니다.")
                continue
            old = {"confirm": d.confirm_name, "progress": d.progress_name, "print": d.print_service}
            was_on = bool(d.use_yn)
            apply(d, r, DOC_COLS, is_new=False)
            if was_on and not d.use_yn and s.scalar(select(func.count()).select_from(SyApprLink).where(
                    SyApprLink.doc_kind_seq == d.doc_kind_seq, SyApprLink.link_status.in_(in_progress))):
                raise Conflict(f"{d.doc_kind_name}은(는) 진행 중(작성중·결재중·보류)인 결재 건이 있어 사용여부를 끌 수 없습니다.")
            self._check_names(d, old, i, errs)
            self._check_level(d, i, errs)
        errs.raise_if_any()
        s.flush()
        by_cd = {d.doc_kind_cd: d for d in s.scalars(select(SyApprDocCfg))}
        for i, r in enumerate(sheets.get("prog", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            n += 1
            pseq = r.get("program_seq")
            p = s.get(SyProgram, pseq) if pseq and st != "D" else None
            if st == "A":
                d = by_cd.get(str(r.get("doc_kind_cd") or "").strip())
                if d is None:
                    errs.add("prog", i, "doc_kind_cd", "위 시트에 없는 결재문서번호입니다.")
                    continue
                row = SyApprDocProg(doc_kind_seq=d.doc_kind_seq, serl=int(s.scalar(select(func.max(SyApprDocProg.serl)).where(
                    SyApprDocProg.doc_kind_seq == d.doc_kind_seq)) or 0) + 1)
            else:
                row = s.get(SyApprDocProg, (r.get("doc_kind_seq"), r.get("serl")))
                if row is None:
                    errs.add("prog", i, "serl", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                if st == "D":
                    s.delete(row)
                    continue
                if r.get("doc_kind_cd") != next((c for c, x in by_cd.items() if x.doc_kind_seq == row.doc_kind_seq), None):
                    errs.add("prog", i, "doc_kind_cd", "행을 다른 결재문서번호로 옮길 수 없습니다.")
                    continue
            if p is None:  # 없는 프로그램을 행에 옮기기 전에(외래 키) 거절한다
                errs.add("prog", i, "program_seq", "없는 프로그램입니다.")
                continue
            apply(row, r, PROG_COLS, is_new=st == "A")
            table, msg = find_head_table(p.program_id, row.seq_ctrl_name, row.no_ctrl_name)
            if msg:
                errs.add("prog", i, "seq_ctrl_name", msg)
                continue
            if st == "A":
                s.add(row)
            row.head_table = table
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    def _check_level(self, d: SyApprDocCfg, i: int, errs: Errors) -> None:
        try:
            lv = int(d.cancel_check_level)
        except (TypeError, ValueError):
            lv = -1
        if lv not in (0, 1, 2):
            errs.add("doc", i, "cancel_check_level", "확정취소체크레벨은 0, 1, 2 중 하나입니다.")
        else:
            d.cancel_check_level = lv

    def _check_names(self, d: SyApprDocCfg, old: dict | None, i: int, errs: Errors) -> None:
        o = old or {}
        for field, table, label, key in (("confirm_name", reg.CONFIRM, "확정명", "confirm"),
                                         ("progress_name", reg.PROGRESS, "진행명", "progress"),
                                         ("print_service", reg.BODY, "출력서비스명", "print")):
            if _unregistered(table, getattr(d, field), o.get(key)):
                errs.add("doc", i, field, f"{label} '{getattr(d, field)}'에 등록된 처리가 없습니다. 코드에 등록된 처리 이름을 넣으십시오.")


