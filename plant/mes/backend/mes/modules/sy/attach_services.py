"""첨부 저장소 처리 — MES 01 9.5절 "표준류·도면·첨부"의 첨부 쪽, 규칙은 7.11절.

공용 `plant_common.attach`는 파일 바이트를 저장소에 두는 일만 한다. MES 규칙(등급 판정·열람 기록·워터마크·내려받기 차단·보존·
ERP 사본)은 이 파일이 감싼다. 세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않음).

| 처리 | 하는 일 |
|---|---|
| `attach_put` | 확장자·크기 검사, 해시, 묶음의 담당 문서·등급·출처·보존 기한과 파일의 첨부출처를 채운다 |
| `attach_get` | `can_view_doc` 판정 → `내려받기`·`화면보기`·`거부`, 열람 기록을 남긴다 |
| `attach_render` | 화면 보기 모드의 쪽 이미지(워터마크). 첫 쪽에서 열람 기록 한 줄, 다음 쪽은 "본 쪽"만 갱신한다 |
| `attach_read` | 내려받기 모드의 원본 바이트(판정은 `attach_get`이 이미 했다) |
| `attach_list` / `attach_delete` | 삭제 표시 뺀 목록 / 삭제 표시(파일은 보존 기한 뒤 `SY.ATTACH.PURGE`) |
| `attach_retain` / `attach_raise_grade` | 보존 기한 늘리기만 / 등급 올리기만 |
| `attach_export` | 제출용 반출: 기능 확인, `통제기술` 거부, 워터마크 사본, 열람 기록 `내려받기` |
| `attach_import_erp` / `attach_fetch_pending` | IF-MES-09 파일 목록으로 "가져오기 대기" 행을 만든다 / ERP에서 받아 크기·해시를 대조한다 |

`SY.ATTACH.FETCH`(1분) 예약 작업으로 등록하는 일은 예약 실행기를 만드는 쪽의 몫이다: `attach_fetch_pending()`을 부르면 된다.
"""

from __future__ import annotations

import hashlib
import mimetypes
from datetime import date, datetime, timedelta
from typing import Any, NamedTuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import attach as attachmod
from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.integration import client as ifclient
from plant_common.integration import accounts as ifaccounts
from plant_common.integration.signing import sign_headers
from plant_common.web import Principal

from ..md.models import MdDrawing, MdDrawingRev, MdStdDoc, MdStdDocRev, MdWorker
from . import doc_render
from .models import SyAttachFile, SyAttachGroup, SyDocViewLog, SyPopTerminal, SyUser
from .services import (
    GRADE_MAJOR, Who, _grade_code, _s, can_view_doc, code, code_list, code_name, env, env_code, env_int, grade_ceiling,
    grade_level, grade_max, has_func, is_super, user_of_worker, worker_seq_of,
)

CH_ADMIN, CH_POP = "관리화면", "POP"
PEER_ERP = "ERP"
MAX_FETCH_TRY = 6  # 7.11절 `attach_import_erp`: 연결 오류·5xx는 연동 재시도와 같은 간격으로 6회까지
FETCH_PENDING, FETCH_DONE, FETCH_FAILED = "대기", "완료", "실패"

class _RevTables:
    """개정 문서 테이블 등록부(등록 순서 유지). `in`·순회·`len`이 되어 예전 튜플처럼 읽힌다. 등록은 `register_rev_table`로만 한다."""

    def __init__(self) -> None:
        self._d: dict[str, None] = {}

    def add(self, name: str) -> None:
        self._d[name] = None

    def __contains__(self, name: object) -> bool:
        return name in self._d

    def __iter__(self):
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)

    def __repr__(self) -> str:
        return f"REV_TABLES{tuple(self._d)}"


REV_TABLES = _RevTables()


def register_rev_table(table_name: str) -> None:
    """"작성 중인 개정만 첨부를 바꾼다" 보호를 받는 테이블로 등록한다(상태 칸 `status`가 `작성`일 때만). 같은 값을 다시 등록해도 된다.
    다른 모듈은 `REV_TABLES`를 다시 대입하지 말고 이 함수를 부른다."""
    REV_TABLES.add(table_name)


for _t in ("md_std_doc_rev", "md_drawing_rev"):  # 01의 표준류·도면 개정
    register_rev_table(_t)


# ================================================================ 공통 도우미


def _channel_name(channel: Any, s: Session) -> str:
    if channel is None:
        return CH_ADMIN
    v = str(channel)
    if len(v) == 7 and v.isdigit():
        return code_name(v, session=s) or CH_ADMIN
    return v


def _channel_code(channel: Any, s: Session) -> str:
    return code("1514", _channel_name(channel, s), session=s)


def _origin_code(v: Any, s: Session) -> str | None:
    """출처 1512: 코드·이름·순번(1 자사, 2 발주처 제공, 3 라이선서 제공. 화면 틀의 올리기 칸이 순번을 보낸다)."""
    if v is None or v == "":
        return None
    if isinstance(v, int) or (isinstance(v, str) and v.isdigit() and len(v) < 7):
        rows = code_list("1512", session=s)
        i = int(v)
        if not 1 <= i <= len(rows):
            raise Invalid(f"출처 {v}이 없습니다.")
        return rows[i - 1]["code"]
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        return v
    return code("1512", v, session=s)


def _actor(who: Who, s: Session) -> tuple[int | None, int]:
    """(user_seq, worker_seq). 작업자 없는 설치 관리자의 worker_seq는 0이다(`sy_doc_view_log.worker_seq`가 NOT NULL)."""
    if isinstance(who, Principal):
        return who.user_seq, who.emp_seq or 0
    if who is None:
        return ctxmod.current().user_seq, 0
    return user_of_worker(who, session=s), int(who)


def _fmt_ctx(ctx: Any) -> str | None:
    if ctx is None or ctx == "":
        return None
    if isinstance(ctx, dict):
        ctx = " ".join(f"{k}={v}" for k, v in ctx.items() if v not in (None, ""))
    return str(ctx)[:100] or None


def _retain_until(s: Session, from_day: date | None = None) -> date:
    d = from_day or clock.today()
    years = env_int("att.retain_years", 10, session=s)
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + years, day=28)


def _norm_files(files: Any) -> list[tuple[str, bytes, str | None]]:
    out = []
    for f in files or []:
        if isinstance(f, dict):
            name = f.get("file_name") or f.get("name")
            data = f.get("data")
            ct = f.get("content_type")
        else:
            name, data, *rest = f
            ct = rest[0] if rest else None
        if not name or data is None:
            raise Invalid("파일 이름과 내용이 필요합니다.")
        out.append((str(name), bytes(data), ct))
    if not out:
        raise Invalid("올릴 파일이 없습니다.")
    return out


def _file_row(s: Session, group_seq: int, serl: int) -> SyAttachFile:
    row = s.get(SyAttachFile, (group_seq, serl))
    if row is None or row.is_deleted:
        raise NotFound("없는 파일입니다.")
    return row


def _group_row(s: Session, group_seq: int) -> SyAttachGroup:
    g = s.get(SyAttachGroup, group_seq)
    if g is None:
        raise NotFound("없는 첨부 묶음입니다.")
    return g


def file_dict(f: SyAttachFile, g: SyAttachGroup | None = None) -> dict:
    return {"attach_group_seq": f.attach_group_seq, "serl": f.serl, "file_name": f.file_name, "file_size": f.file_size,
            "content_type": f.content_type, "file_hash": f.file_hash, "sec_grade": f.sec_grade,
            "data_origin": f.data_origin, "src_kind": f.src_kind, "page_count": f.page_count,
            "fetch_status": f.fetch_status, "created_by": f.created_by, "created_at": f.created_at,
            "is_deleted": f.is_deleted}


# ================================================================ 묶음 만들기·올리기 (7.11절 attach_put)


class PutResult(tuple):
    """`(attach_group_seq, [serl])`처럼 풀어 쓸 수 있고, 같은 해시 경고는 `.warnings`에 있다."""

    warnings: list[str]

    def __new__(cls, group_seq: int, serls: list[int], warnings: list[str]):
        o = super().__new__(cls, (group_seq, serls))
        o.warnings = warnings
        return o


def attach_new_group(owner_doc: str | None, src_table: str | None, src_seq: int | None, sec_grade: Any = None,
                     data_origin: Any = None, *, session: Session | None = None) -> int:
    """파일 없는 빈 묶음. 개정 행처럼 묶음 키가 먼저 있어야 하는 문서가 쓴다.

    묶음의 소유 문서·등급·출처·보존 기한은 필수다(6.5절). 등급이 없으면 거절한다(7.11절, 닫는 쪽). 출처가 없으면 `자사`.
    """
    s = _s(session)
    grade = _grade_code(sec_grade, s)
    if grade is None:
        raise Invalid("첨부 묶음에는 등급이 필요합니다.")
    if not (owner_doc or "").strip():
        raise Invalid("첨부 묶음에는 소유 문서가 필요합니다.")
    g = SyAttachGroup(owner_doc=owner_doc, src_table=src_table, src_seq=src_seq,
                      sec_grade=grade, data_origin=_origin_code(data_origin, s) or code("1512", "자사", session=s),
                      retain_until=_retain_until(s))
    s.add(g)
    s.flush()
    return g.attach_group_seq


def attach_put(attach_group_seq: int | None, files: Any, sec_grade: Any, data_origin: Any, owner_doc: str | None,
               src_table: str | None, src_seq: int | None, src_kind: str = "업로드", *,
               session: Session | None = None) -> PutResult:
    """파일들을 묶음에 올린다(묶음이 없으면 새로). 7.11절.

    `files`: `[(파일명, 바이트[, content_type])]` 또는 `[{file_name, data, content_type}]`.
    확장자(`att.allowed_ext`)·크기(`att.max_file_mb`)를 어기면 422(아무것도 올리지 않는다). 묶음 등급 = 기존 묶음 등급과
    넘긴 등급 중 높은 것이고, 묶음의 파일은 모두 그 등급이다(낮출 수 없다). 같은 해시의 파일을 같은 묶음에 다시 올리면
    올리되 `.warnings`에 경고를 단다.
    """
    s = _s(session)
    items = _norm_files(files)
    allowed = {e.strip().lower().lstrip(".") for e in (env("att.allowed_ext", "", session=s) or "").split(",") if e.strip()}
    max_mb = env_int("att.max_file_mb", 200, session=s)
    for name, data, _ in items:
        ext = doc_render.ext_of(name)
        if allowed and ext not in allowed:
            raise Invalid(f"'{name}'은(는) 올릴 수 없는 형식입니다. 허용 확장자: {', '.join(sorted(allowed))}")
        if len(data) > max_mb * 1024 * 1024:
            raise Invalid(f"'{name}'이(가) {max_mb}MB를 넘습니다.")
    g = _group_row(s, attach_group_seq) if attach_group_seq else None
    given = _grade_code(sec_grade, s)
    eff = grade_max(g.sec_grade if g else None, given, session=s)
    if eff is None:
        raise Invalid("첨부 등급이 필요합니다.")
    origin = _origin_code(data_origin, s) or (g.data_origin if g else None) or code("1512", "자사", session=s)
    if g is None:  # 묶음의 필수 칸(소유 문서·등급·출처·보존 기한)을 채워 먼저 만든다. 공용 add_file은 빈 묶음을 만든다
        g = s.get(SyAttachGroup, attach_new_group(owner_doc, src_table, src_seq, eff, origin, session=s))
    kind_cd = code("1515", src_kind, session=s)
    warnings: list[str] = []
    existing = {f.file_hash for f in attachmod.list_files(g.attach_group_seq, session=s)} if g else set()
    group_seq = g.attach_group_seq
    serls: list[int] = []
    for name, data, ct in items:
        digest = hashlib.sha256(data).hexdigest()
        if digest in existing:
            warnings.append(f"'{name}'은(는) 같은 묶음에 같은 내용의 파일이 이미 있습니다.")
        existing.add(digest)
        group_seq, serl = attachmod.add_file(group_seq, name, data, src=(src_table, src_seq), sec_grade=eff,
                                             data_origin=origin,
                                             content_type=ct or mimetypes.guess_type(name)[0], session=s)
        f = s.get(SyAttachFile, (group_seq, serl))
        f.src_kind = kind_cd
        if doc_render.ext_of(name) == "pdf":
            try:
                f.page_count = doc_render.page_count(data, name)
            except Exception:  # noqa: BLE001  깨진 PDF도 올릴 수는 있다(보기 때 거절된다)
                f.page_count = None
        serls.append(serl)
        g = s.get(SyAttachGroup, group_seq)
        if g.owner_doc is None:
            g.owner_doc = owner_doc
        if g.retain_until is None:
            g.retain_until = _retain_until(s)
        if g.data_origin is None:
            g.data_origin = origin
        if g.src_table is None:
            g.src_table = src_table
        if g.src_seq is None and src_seq is not None:
            g.src_seq = src_seq
        if grade_level(eff, session=s) > grade_level(g.sec_grade, session=s):
            attach_raise_grade(group_seq, eff, session=s)
    s.flush()
    return PutResult(group_seq, serls, warnings)


# ================================================================ 조회·삭제·보존·등급


def attach_list(attach_group_seq: int | None, *, session: Session | None = None) -> list[dict]:
    """삭제 표시를 뺀 파일 행(순번 순)."""
    s = _s(session)
    return [file_dict(f) for f in attachmod.list_files(attach_group_seq, session=s)]


def attach_delete(attach_group_seq: int, serl: int, reason: str, *, session: Session | None = None) -> None:
    """삭제 표시만 한다(7.11절). 실제 파일은 보존 기한이 지난 뒤 `SY.ATTACH.PURGE`가 지운다."""
    s = _s(session)
    if not (reason or "").strip():
        raise Invalid("삭제 사유가 필요합니다.")
    f = _file_row(s, attach_group_seq, serl)
    f.is_deleted = True
    f.deleted_by = ctxmod.current().user_seq
    f.deleted_at = clock.now()
    f.delete_reason = reason.strip()[:200]
    s.flush()


def attach_retain(attach_group_seq: int, until: date, reason: str, *, session: Session | None = None) -> None:
    """보존 기한 늘리기만(7.11절). 지금보다 앞이면 거절한다."""
    s = _s(session)
    g = _group_row(s, attach_group_seq)
    if isinstance(until, datetime):
        until = until.date()
    if g.retain_until is not None and until < g.retain_until:
        raise Invalid(f"보존 기한은 늘리기만 할 수 있습니다(지금 {g.retain_until}).")
    if not (reason or "").strip():
        raise Invalid("보존 기한을 늘리는 사유가 필요합니다.")
    g.retain_until = until
    g.retain_reason = reason.strip()[:200]
    s.flush()


def attach_raise_grade(attach_group_seq: int, sec_grade: Any, *, session: Session | None = None) -> None:
    """묶음과 그 안의 모든 파일 등급을 올린다. 낮추려 하면 거절한다(7.11절)."""
    s = _s(session)
    g = _group_row(s, attach_group_seq)
    new = _grade_code(sec_grade, s)
    if new is None:
        raise Invalid("올릴 등급이 필요합니다.")
    cur = grade_level(g.sec_grade, session=s)
    if grade_level(new, session=s) < cur:
        raise Invalid("첨부 등급은 올리기만 할 수 있습니다.")
    g.sec_grade = new
    for f in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == attach_group_seq)):
        if grade_level(f.sec_grade, session=s) < grade_level(new, session=s):
            f.sec_grade = new
    s.flush()


# ================================================================ 열람 판정과 기록 (7.11절 attach_get)


def _doc_context(s: Session, g: SyAttachGroup) -> tuple[str | None, str, int | None]:
    """묶음이 표준류·도면 개정의 첨부면 (문서종류 이름, 원천 테이블, 개정 키)."""
    t, seq = g.src_table, g.src_seq
    if t == "md_std_doc_rev" and seq:
        rev = s.get(MdStdDocRev, seq)
        doc = s.get(MdStdDoc, rev.doc_seq) if rev else None
        return (code_name(doc.doc_kind, session=s) if doc else None), t, seq
    if t == "md_drawing_rev" and seq:
        return "도면", t, seq
    return None, t or "sy_attach_group", None


def watermark_text(who: Who, channel: Any = None, term_seq: int | None = None, *, extra: str | None = None,
                   session: Session | None = None) -> str:
    """`doc.watermark_fmt`의 `{회사} {사번} {성명} {일시} {단말}`을 채운다. `extra`는 뒤에 ` / `로 붙인다(반장 확인 등)."""
    s = _s(session)
    fmt = env("doc.watermark_fmt", None, session=s) or "{회사} {사번} {성명} {일시} {단말}"
    emp_no = name = ""
    wseq = worker_seq_of(who)
    w = s.get(MdWorker, wseq) if wseq else None
    if w is not None:
        emp_no, name = w.emp_no, w.worker_name
    elif isinstance(who, Principal):
        emp_no, name = who.emp_no or who.user_id, who.user_name or who.user_id
    term = _channel_name(channel, s)
    if term_seq:
        t = s.get(SyPopTerminal, term_seq)
        term = t.term_no if t else term
    text = (fmt.replace("{회사}", env("sy.company_name", "", session=s) or "").replace("{사번}", emp_no)
            .replace("{성명}", name).replace("{일시}", clock.now().strftime("%Y-%m-%d %H:%M")).replace("{단말}", term))
    text = " ".join(text.split())
    return f"{text} / {extra}" if extra else text


def write_view_log(s: Session, *, who: Who, channel: Any, group_seq: int, serl: int, sec_grade: str, result: str,
                   doc_kind: str | None = None, doc_table: str, doc_rev_seq: int | None = None,
                   term_seq: int | None = None, deny_reason: str | None = None, watermark: str | None = None,
                   foreman_worker_seq: int | None = None, ctx_ref: Any = None,
                   pages_viewed: str | None = None) -> SyDocViewLog:
    """문서 열람 기록 한 줄(6.5절 `sy_doc_view_log`, 7.15절). `result` 1513 이름(보기·발췌본보기·내려받기·인쇄·거부)."""
    user_seq, wseq = _actor(who, s)
    row = SyDocViewLog(viewed_at=clock.now(), channel=_channel_code(channel, s), user_seq=user_seq, worker_seq=wseq,
                       term_seq=term_seq, doc_kind=code("1509", doc_kind, session=s) if doc_kind else None,
                       doc_table=doc_table, doc_rev_seq=doc_rev_seq, attach_group_seq=group_seq, serl=serl,
                       sec_grade=sec_grade, result=code("1513", result, session=s),
                       deny_reason=(deny_reason or None) and deny_reason[:200], pages_viewed=pages_viewed,
                       watermark_text=(watermark or None) and watermark[:200], foreman_worker_seq=foreman_worker_seq,
                       ctx_ref=_fmt_ctx(ctx_ref), client_ip=ctxmod.current().client_ip or "")
    s.add(row)
    s.flush()
    return row


def touch_pages_viewed(s: Session, *, who: Who, group_seq: int, serl: int, page: int,
                       result: str = "보기") -> bool:
    """닫을 때 갱신하는 "본 쪽"을 쪽을 넘길 때마다 이어 붙인다. 이어 붙일 열람 기록이 없으면 False."""
    user_seq, wseq = _actor(who, s)
    q = select(SyDocViewLog).where(SyDocViewLog.attach_group_seq == group_seq, SyDocViewLog.serl == serl,
                                   SyDocViewLog.worker_seq == wseq,
                                   SyDocViewLog.result == code("1513", result, session=s))
    if user_seq is not None:
        q = q.where(SyDocViewLog.user_seq == user_seq)
    row = s.scalars(q.order_by(SyDocViewLog.view_seq.desc()).limit(1)).first()
    if row is None:
        return False
    seen = {int(x) for x in (row.pages_viewed or "").split(",") if x.strip().isdigit()}
    seen.add(page)
    row.pages_viewed = ",".join(str(x) for x in sorted(seen))[:200]
    s.flush()
    return True


class _Decision(NamedTuple):
    mode: str  # 내려받기 · 화면보기 · 거부
    reason: str | None
    watermark: str | None
    row: SyAttachFile
    group: SyAttachGroup
    doc_kind: str | None
    doc_table: str
    doc_rev_seq: int | None


def _decide(s: Session, group_seq: int, serl: int, who: Who, channel: Any, term_seq: int | None) -> _Decision:
    row = _file_row(s, group_seq, serl)
    g = _group_row(s, group_seq)
    doc_kind, doc_table, rev_seq = _doc_context(s, g)
    ch = _channel_name(channel, s)
    if row.fetch_status == FETCH_PENDING:
        return _Decision("거부", "ERP에서 파일을 가져오는 중입니다.", None, row, g, doc_kind, doc_table, rev_seq)
    if row.fetch_status == FETCH_FAILED:
        return _Decision("거부", "ERP에서 파일을 가져오지 못했습니다.", None, row, g, doc_kind, doc_table, rev_seq)
    dv = can_view_doc(who, row.sec_grade, ch, None, None, session=s)
    if dv.result == "거부":
        return _Decision("거부", dv.reason, None, row, g, doc_kind, doc_table, rev_seq)
    wm = watermark_text(who, ch, term_seq, session=s) if dv.watermark else None
    if dv.download:
        return _Decision("내려받기", None, wm, row, g, doc_kind, doc_table, rev_seq)
    if doc_render.is_renderable(row.file_name):
        return _Decision("화면보기", None, wm, row, g, doc_kind, doc_table, rev_seq)
    block = code_name(env_code("att.block_download_grade", None, session=s) or code(GRADE_MAJOR, "대외비", session=s),
                      session=s)
    if grade_level(row.sec_grade, session=s) >= grade_level(block, session=s):
        return _Decision("거부", f"{block} 이상 파일은 내려받을 수 없습니다.", None, row, g, doc_kind, doc_table, rev_seq)
    return _Decision("거부", "이 경로에서는 이 형식의 파일을 열 수 없습니다.", None, row, g, doc_kind, doc_table, rev_seq)


def _url(channel_name: str, group_seq: int, serl: int, mode: str) -> str | None:
    if mode == "거부":
        return None
    if channel_name == CH_POP:
        # POP 라우터(`/api/v1/pop/…`)는 POP 구현 쪽이 이 자리 주소로 붙인다(`attach_render`를 부른다)
        return f"/api/v1/pop/attach/{group_seq}/{serl}/pages/1"
    return f"/api/v1/mes/sy/attach/{group_seq}/{serl}"


def attach_peek(attach_group_seq: int, serl: int, worker_seq: Who, channel: Any = CH_ADMIN, *,
                term_seq: int | None = None, session: Session | None = None) -> str:
    """열람 기록 없이 판정 모드(`내려받기`·`화면보기`·`거부`)만 본다. 판정과 기록을 나눠 한 번만 남기려는 API가 쓴다."""
    s = _s(session)
    return _decide(s, attach_group_seq, serl, worker_seq, channel, term_seq).mode


def attach_get(attach_group_seq: int, serl: int, worker_seq: Who, channel: Any = CH_ADMIN, ctx: Any = None, *,
               term_seq: int | None = None, session: Session | None = None) -> dict:
    """파일을 꺼내도 되는지 판정하고 열람 기록을 남긴다(7.11절). `{mode, url, reason, watermark}`.

    `can_view_doc(작업자, 파일 등급, 경로)`: 허용이고 내려받기 가능이면 `내려받기`, 아니면 PDF·이미지는 `화면보기`
    (7.10절의 그리기), 다른 형식은 `거부`("대외비 이상 파일은 내려받을 수 없습니다"). `ctx`는 맥락(작업지시번호 등).
    기록: 내려받기 → `내려받기`, 화면보기 → `보기`, 거부 → `거부`(사유). 모든 꺼내기가 기록된다.
    """
    s = _s(session)
    d = _decide(s, attach_group_seq, serl, worker_seq, channel, term_seq)
    result = {"내려받기": "내려받기", "화면보기": "보기", "거부": "거부"}[d.mode]
    write_view_log(s, who=worker_seq, channel=channel, group_seq=attach_group_seq, serl=serl, sec_grade=d.row.sec_grade,
                   result=result, doc_kind=d.doc_kind, doc_table=d.doc_table, doc_rev_seq=d.doc_rev_seq,
                   term_seq=term_seq, deny_reason=d.reason if d.mode == "거부" else None, watermark=d.watermark,
                   ctx_ref=ctx, pages_viewed="1" if d.mode == "화면보기" else None)
    return {"mode": d.mode, "url": _url(_channel_name(channel, s), attach_group_seq, serl, d.mode), "reason": d.reason,
            "watermark": d.watermark}


def attach_read(attach_group_seq: int, serl: int, *, session: Session | None = None) -> tuple[SyAttachFile, bytes]:
    """원본 바이트. 판정(`attach_get`)을 거친 뒤에만 부른다(API가 한 요청 안에서 둘을 잇는다)."""
    s = _s(session)
    _file_row(s, attach_group_seq, serl)
    return attachmod.read_file(attach_group_seq, serl, session=s)


def attach_render(attach_group_seq: int, serl: int, page: int, worker_seq: Who, channel: Any = CH_ADMIN,
                  ctx: Any = None, *, term_seq: int | None = None, session: Session | None = None) -> tuple[bytes, int]:
    """`화면보기` 모드의 쪽 이미지(PNG, `doc.render_dpi`, 워터마크). (PNG, 전체 쪽 수).

    첫 쪽을 그릴 때 열람 기록 한 줄(`attach_get`과 같은 기록)을, 다른 쪽은 그 기록의 "본 쪽"만 갱신한다.
    판정이 `화면보기`가 아니면 403(거부 사유)이다. 원본 파일 주소는 어디에도 나가지 않는다.
    """
    s = _s(session)
    d = _decide(s, attach_group_seq, serl, worker_seq, channel, term_seq)
    if d.mode != "화면보기":
        if page == 1:
            write_view_log(s, who=worker_seq, channel=channel, group_seq=attach_group_seq, serl=serl,
                           sec_grade=d.row.sec_grade, result="거부", doc_kind=d.doc_kind, doc_table=d.doc_table,
                           doc_rev_seq=d.doc_rev_seq, term_seq=term_seq,
                           deny_reason=d.reason or "화면으로 볼 수 없는 파일입니다.", ctx_ref=ctx)
        raise Forbidden(d.reason or "화면으로 볼 수 없는 파일입니다.")
    _, data = attachmod.read_file(attach_group_seq, serl, session=s)
    try:
        png, total = doc_render.render_page(data, d.row.file_name, page, env_int("doc.render_dpi", 150, session=s),
                                            d.watermark)
    except IndexError as e:
        raise NotFound(str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise Invalid(f"파일을 그리지 못했습니다: {e}") from None
    if d.row.page_count != total:
        d.row.page_count = total
    if page == 1:
        write_view_log(s, who=worker_seq, channel=channel, group_seq=attach_group_seq, serl=serl,
                       sec_grade=d.row.sec_grade, result="보기", doc_kind=d.doc_kind, doc_table=d.doc_table,
                       doc_rev_seq=d.doc_rev_seq, term_seq=term_seq, watermark=d.watermark, ctx_ref=ctx,
                       pages_viewed="1")
    elif not touch_pages_viewed(s, who=worker_seq, group_seq=attach_group_seq, serl=serl, page=page):
        write_view_log(s, who=worker_seq, channel=channel, group_seq=attach_group_seq, serl=serl,
                       sec_grade=d.row.sec_grade, result="보기", doc_kind=d.doc_kind, doc_table=d.doc_table,
                       doc_rev_seq=d.doc_rev_seq, term_seq=term_seq, watermark=d.watermark, ctx_ref=ctx,
                       pages_viewed=str(page))
    return png, total


# ================================================================ 제출용 반출 (7.11절 attach_export)


def attach_export(attach_group_seq: int, serl: int, worker_seq: Who, reason: str, ref: dict, *,
                  session: Session | None = None) -> dict:
    """대외비 이상 내려받기 막기의 유일한 예외(데이터북 제출용 반출). 7.11절.

    `ref`: `{제출처, 참조(데이터북번호·Rev), 기능코드}`(영문 별칭 `recipient`·`ref`·`func_cd`도 받는다).
    ① 부른 쪽이 넘긴 기능을 그 사람이 가졌는지 `has_func` ② 등급이 `통제기술`이면 거부(또는 열람 상한 초과)
    ③ PDF·이미지는 모든 쪽에 워터마크("제출본 {참조} {제출처} {일시}")를 넣은 사본, 다른 형식은 거부
    ④ 열람 기록에 결과 `내려받기`(거부면 `거부`), 사유와 참조를 남긴다. 원본 파일은 바뀌지 않는다.

    반환: `{mode: 내려받기·거부, url: None, reason, data, file_name, content_type, watermark}`. 사본은 저장하지 않고
    `data`(바이트)로 준다.
    """
    s = _s(session)
    ref = ref or {}
    recipient = str(ref.get("제출처") or ref.get("recipient") or "").strip()
    ref_text = str(ref.get("참조") or ref.get("ref") or "").strip()
    func_cd = ref.get("기능코드") or ref.get("func_cd")
    row = _file_row(s, attach_group_seq, serl)
    g = _group_row(s, attach_group_seq)
    doc_kind, doc_table, rev_seq = _doc_context(s, g)

    def deny(why: str) -> dict:
        write_view_log(s, who=worker_seq, channel=CH_ADMIN, group_seq=attach_group_seq, serl=serl,
                       sec_grade=row.sec_grade, result="거부", doc_kind=doc_kind, doc_table=doc_table,
                       doc_rev_seq=rev_seq, deny_reason=f"반출 거부: {why}", ctx_ref=f"제출 {ref_text} {recipient}")
        return {"mode": "거부", "url": None, "reason": why, "data": None, "file_name": None, "content_type": None,
                "watermark": None}

    if not func_cd:
        return deny("반출 기능코드가 없습니다.")
    if not has_func(worker_seq, func_cd, session=s):
        return deny(f"반출 권한({func_cd})이 없습니다.")
    if not (reason or "").strip():
        return deny("반출 사유가 필요합니다.")
    if row.fetch_status in (FETCH_PENDING, FETCH_FAILED):
        return deny("ERP에서 가져오지 못한 파일입니다.")
    lv = grade_level(row.sec_grade, session=s)
    if lv >= grade_level(code(GRADE_MAJOR, "통제기술", session=s), session=s):
        return deny("통제기술 등급은 반출할 수 없습니다.")
    if lv > grade_level(grade_ceiling(worker_seq, session=s), session=s):
        return deny("열람 등급 초과")
    if not doc_render.is_renderable(row.file_name):
        return deny("PDF·이미지가 아니라 워터마크를 넣을 수 없습니다.")
    text = f"제출본 {ref_text} {recipient} {clock.now().strftime('%Y-%m-%d %H:%M')}".replace("  ", " ").strip()
    _, data = attachmod.read_file(attach_group_seq, serl, session=s)
    out, name, ctype = doc_render.watermark_copy(data, row.file_name, text)
    write_view_log(s, who=worker_seq, channel=CH_ADMIN, group_seq=attach_group_seq, serl=serl, sec_grade=row.sec_grade,
                   result="내려받기", doc_kind=doc_kind, doc_table=doc_table, doc_rev_seq=rev_seq,
                   deny_reason=f"반출 사유: {reason.strip()}", watermark=text, ctx_ref=f"제출 {ref_text} {recipient}")
    return {"mode": "내려받기", "url": None, "reason": None, "data": out, "file_name": name, "content_type": ctype,
            "watermark": text}


# ================================================================ ERP 사본 (7.11절 attach_import_erp)


def attach_import_erp(file_refs: list[dict], sec_grade: Any, data_origin: Any, owner_doc: str | None,
                      src_table: str | None, src_seq: int | None, *, session: Session | None = None) -> int:
    """IF-MES-09의 자재성적서 파일 목록으로 묶음과 `가져오기 대기` 파일 행을 바로 만들고 묶음 키를 돌려준다.

    `file_refs`: `[{file_name, file_size, file_hash, url}]`(03 9절 IF-MES-09 `rows[].files`). 파일 받기는 비동기이고
    `attach_fetch_pending()`이 한다. 받기 전에는 `attach_get`이 거부한다("가져오는 중").
    """
    s = _s(session)
    if not file_refs:
        raise Invalid("가져올 파일 목록이 없습니다.")
    grade = _grade_code(sec_grade, s)
    if grade is None:
        raise Invalid("첨부 등급이 필요합니다.")
    origin = _origin_code(data_origin, s) or code("1512", "자사", session=s)
    gseq = attach_new_group(owner_doc, src_table, src_seq, grade, origin, session=s)
    kind = code("1515", "ERP사본", session=s)
    for i, r in enumerate(file_refs, start=1):
        name = r.get("file_name") or r.get("name")
        url = r.get("url")
        if not name or not url:
            raise Invalid("파일 목록의 항목에는 파일명과 조회 주소가 필요합니다.")
        size = r.get("file_size", r.get("size"))
        h = (r.get("file_hash") or r.get("hash") or "").lower() or None
        s.add(SyAttachFile(attach_group_seq=gseq, serl=i, file_name=str(name)[:200], file_size=int(size or 0),
                           content_type=mimetypes.guess_type(str(name))[0], storage_key="", file_hash="",
                           sec_grade=grade, data_origin=origin, src_kind=kind, erp_file_ref=str(url)[:300],
                           erp_hash=h, erp_size=int(size) if size is not None else None, fetch_status=FETCH_PENDING,
                           fetch_try=0, is_deleted=False))
    s.flush()
    return gseq


def _erp_url(account_base: str, url: str) -> str:
    """파일 조회 주소(`/if/v1/erp/files/{파일키}`)를 계정의 기준 주소에 잇는다. 기준 주소가 이미 `/if/v1`로 끝나면 겹치지 않게."""
    if url.startswith(("http://", "https://")):
        return url
    base = account_base.rstrip("/")
    if base.endswith("/if/v1") and url.startswith("/if/v1/"):
        url = url[len("/if/v1"):]
    return base + "/" + url.lstrip("/")


def _retry_due(f: SyAttachFile, now: datetime, first_min: int) -> bool:
    tries = int(f.fetch_try or 0)
    if tries == 0:
        return True
    last = f.updated_at or f.created_at or now
    return now >= last + timedelta(minutes=first_min * 2 ** (tries - 1))


def attach_fetch_one(s: Session, f: SyAttachFile, account, *, now: datetime) -> str:
    """파일 하나를 ERP에서 받는다. 결과 `완료`·`실패`(바로 끝)·`재시도`(대기 유지)."""
    from plant_common.system import cfg

    ab = cfg().b("if_account")
    url = _erp_url(ab.get(account, "base_url") or "", f.erp_file_ref or "")
    url = str(httpx.URL(url))  # 실제로 나가는 주소(퍼센트 인코딩)로 서명한다(서명 v2: 메서드·경로·쿼리)
    headers = sign_headers(ab.get(account, "account_id"), ifaccounts.sign_key_for_send(account), b"",  # GET: 빈 본문
                           method="GET", url=url)
    try:
        with httpx.Client(transport=ifclient._transport, timeout=30.0) as c:
            r = c.get(url, headers=headers)
    except (httpx.TimeoutException, httpx.TransportError) as e:
        return _fetch_retry(f, f"연결 오류: {type(e).__name__}")
    if r.status_code >= 500:
        return _fetch_retry(f, f"ERP 응답 {r.status_code}")
    if r.status_code != 200:
        return _fetch_fail(f, f"ERP가 거절했습니다({r.status_code}).")
    data = r.content
    digest = hashlib.sha256(data).hexdigest()
    if f.erp_size is not None and len(data) != f.erp_size:
        return _fetch_fail(f, f"크기가 다릅니다(받음 {len(data)}, ERP 통지 {f.erp_size}).")
    if f.erp_hash and digest != f.erp_hash:
        return _fetch_fail(f, "해시가 다릅니다(내용이 바뀌었거나 전송 중 깨졌습니다).")
    key = f"{f.attach_group_seq}/{f.serl}-{digest[:16]}"
    path = attachmod._dir() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    f.storage_key, f.file_hash, f.file_size = key, digest, len(data)
    f.fetch_status, f.fetch_error = FETCH_DONE, None
    f.fetch_try = int(f.fetch_try or 0) + 1
    if doc_render.ext_of(f.file_name) == "pdf":
        try:
            f.page_count = doc_render.page_count(data, f.file_name)
        except Exception:  # noqa: BLE001
            pass
    return FETCH_DONE


def _fetch_fail(f: SyAttachFile, why: str) -> str:
    f.fetch_status, f.fetch_error = FETCH_FAILED, why[:500]
    f.fetch_try = int(f.fetch_try or 0) + 1
    return FETCH_FAILED


def _fetch_retry(f: SyAttachFile, why: str) -> str:
    f.fetch_try = int(f.fetch_try or 0) + 1
    f.fetch_error = why[:500]
    if f.fetch_try >= MAX_FETCH_TRY:
        f.fetch_status = FETCH_FAILED
        return FETCH_FAILED
    return "재시도"


def attach_fetch_pending(*, limit: int = 100, only: tuple[int, int] | None = None, force: bool = False,
                         now: datetime | None = None, session: Session | None = None) -> dict:
    """`가져오기 대기` 파일을 ERP에서 받는다(`SY.ATTACH.FETCH`, 1분). `{done, failed, retry, waiting}`.

    ERP의 `GET /if/v1/erp/files/{파일키}`를 `mes-to-erp` 계정(보냄)의 서명(본문 빈 문자열)으로 부르고, 받은 크기·해시를
    IF-MES-09가 알려 준 값과 대조한다. 같으면 `완료`, 다르면 `실패`(다시 받지 않음). 연결 오류·5xx는 연동 재시도와
    같은 간격(`if.retry_first_min` × 2^(횟수-1))으로 6회까지 하고 넘으면 `실패`. `only=(묶음, 순번)`과 `force`는
    01-22 [가져오기 다시]용이다(간격을 무시한다). 실패 알림(`IF-FAILED`)은 부른 쪽(예약 작업)이 결과의 `failed`를 보고 한다.
    """
    s = _s(session)
    now = now or clock.now()
    first_min = env_int("if.retry_first_min", 1, session=s)
    q = select(SyAttachFile).where(SyAttachFile.fetch_status == FETCH_PENDING, SyAttachFile.is_deleted == False)  # noqa: E712
    if only:
        q = q.where(SyAttachFile.attach_group_seq == only[0], SyAttachFile.serl == only[1])
    rows = list(s.scalars(q.order_by(SyAttachFile.attach_group_seq, SyAttachFile.serl).limit(limit)))
    out = {"done": 0, "failed": 0, "retry": 0, "waiting": 0}
    if not rows:
        return out
    account = ifaccounts.send_account_for(s, PEER_ERP)
    for f in rows:
        if not (force or _retry_due(f, now, first_min)):
            out["waiting"] += 1
            continue
        if account is None:
            f.fetch_error = "ERP로 보낼 연동 계정(보냄)이 없습니다."
            out["waiting"] += 1
            continue
        res = attach_fetch_one(s, f, account, now=now)
        out[{"완료": "done", "실패": "failed", "재시도": "retry"}[res]] += 1
    s.flush()
    return out


def attach_fetch_reset(attach_group_seq: int, serl: int, *, session: Session | None = None) -> None:
    """실패한 ERP 사본을 다시 `대기`로(01-22 [가져오기 다시])."""
    s = _s(session)
    f = s.get(SyAttachFile, (attach_group_seq, serl))
    if f is None or f.is_deleted:
        raise NotFound("없는 파일입니다.")
    if f.erp_file_ref is None:
        raise Invalid("ERP 사본이 아닙니다.")
    if f.fetch_status != FETCH_FAILED:
        raise Conflict("가져오기에 실패한 파일만 다시 받을 수 있습니다.")
    f.fetch_status, f.fetch_try, f.fetch_error = FETCH_PENDING, 0, None
    s.flush()
