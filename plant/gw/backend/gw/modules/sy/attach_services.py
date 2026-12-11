"""첨부 저장소 (그룹웨어 01 7.11절, 9.1절 "첨부", 개요 5.5절). 02~04는 `from gw.core import attach_…`로 가져온다.

```python
gseq, serls = attach_put(None, [{"file_name": "견적.pdf", "data": b"..."}], "사내", "자사", "03", "ap_doc", doc_seq)
res = attach_put(gseq, files, "대외비", "자사", "03", "ap_doc", doc_seq)       # 같은 묶음에 더하기. res.warnings = 같은 해시 경고

got = attach_get(gseq, serl, user_seq, {"ref": "GW20261118-000007", "client_ip": ip, "page": 1})   # 관계 판정은 부른 쪽이 먼저
return attach_response(got)                   # FastAPI 응답(Cache-Control: no-store). 거부면 403
```

- `files` = `[{"file_name", "data"(bytes), "content_type"?, "sec_grade"?, "data_origin"?}]`. 파일 등급·출처가 없으면 넘긴 값을 쓴다.
- 등급은 이름(`대외비`)·코드·수준(1~4) 어느 것이든 받는다. 출처도 이름·코드·1~3.
- 묶음 등급은 올리기만 하고(파일 등급 중 가장 높은 것), 파일 등급은 묶음 등급 아래로 둘 수 없다. 그래서 묶음 안의 파일 등급은 늘 묶음 등급과 같다.
- `attach_get`의 `url`은 늘 None이다: 파일을 내는 일반 주소는 두지 않는다(9.5절 끝). 결과(`AttachGet`)는 평범한 dict(`mode`, `url`, `reason`,
  `file_name`, `content_type`, …)이면서 `.read()`로 바이트를 꺼낼 수 있고, 실제 HTTP 응답은 부른 문서의 주소가 `attach_response`로 만든다.
- 모든 처리는 `session=` 키워드를 받고(없으면 `current_session()`), 커밋하지 않는다(`core.py` 머리 주석의 규약).
- 저장소는 `settings.attach_dir` 아래 무작위 키(`ab/abcdef…`)다. 경로를 테이블에 두지 않고 키만 둔다(7.11절 "저장소").
"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from fastapi import Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.integration import client as ifclient
from plant_common.integration.signing import sign_headers
from plant_common.system import cfg

from ..ifm import keys
from ..ifm.models import IfLog
from ..ifm.notify import _notify
from ..ifm.outbound import send_account
from ..og.models import OgEmp
from ..og.services import emp_get, emp_of_user
from .models import SyAttachFile, SyAttachGroup, SyAttachViewLog, SyRetention, SyUser
from .services import env, env_code, env_int, grade_cleared, grade_level, grade_max, system_user

GRADE_MAJOR = "1508"
ORIGIN_MAJOR = "1509"
KIND_MAJOR = "1512"
VIEW_MAJOR = "1513"
ORIGIN_NAMES = ["자사", "발주처 제공", "라이선서 제공"]  # 출처 1~3 (구현 공통 지시 4절 7항)
VIEWABLE_EXT = {"pdf", "png", "jpg", "jpeg"}  # 화면 보기로 그릴 수 있는 형식(7.11절 `attach_get`)
MISMATCH_PREFIX = "내용 불일치"  # `fetch_error`가 이 말로 시작하면 해시·크기가 달라 실패한 것(다시 받지 않음, 5.18절)
ERP_FILE_PATH = "/if/v1/erp/files/"  # ERP 파일 조회 주소(9.3절)
_KEY_RE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{32}$")
_REF_RE = re.compile(r"^[0-9A-Za-z._-]{1,100}$")
_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
VIEW_RELOG_MIN = 30  # 같은 사람이 같은 파일·문서의 화면 보기를 이 분 안에 다시 쪽만 넘길 때는 열람 기록을 더 남기지 않는다


# ================================================================ 공통 도우미


def _s(session: Session | None) -> Session:
    return session or current_session()


def _attach_dir() -> Path:
    d = cfg().attach_dir
    if not d:
        raise RuntimeError("첨부 파일 폴더(attach_dir)가 정해지지 않았습니다.")
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _store(data: bytes) -> str:
    """바이트를 무작위 저장소 키로 둔다. 파일 이름은 경로에 쓰지 않는다."""
    token = secrets.token_hex(16)
    key = f"{token[:2]}/{token}"
    path = _attach_dir() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key


def _load(storage_key: str | None) -> bytes:
    if not storage_key or not _KEY_RE.match(storage_key):
        raise NotFound("저장된 파일이 없습니다.")
    p = _attach_dir() / storage_key
    if not p.is_file():
        raise NotFound("저장된 파일이 없습니다.")
    return p.read_bytes()


def _clean_name(name: Any) -> str:
    n = str(name or "").replace("\\", "/").split("/")[-1]
    n = re.sub(r"[\x00-\x1f]", "", n).strip()
    if not n or n in (".", ".."):
        raise Invalid("파일 이름이 없습니다.")
    return n[:200]


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _allowed_ext(s: Session) -> set[str]:
    raw = env("att.allowed_ext", "pdf,png,jpg,jpeg,xlsx,xls,docx,doc,pptx,hwp,hwpx,csv,txt", session=s) or ""
    return {x.strip().lower().lstrip(".") for x in raw.split(",") if x.strip()}


def _check_file(s: Session, name: str, size: int, allowed: set[str], max_bytes: int) -> None:
    """확장자(`att.allowed_ext`)·크기(`att.max_file_mb`) 검사(7.11절 `attach_put`)."""
    ext = _ext(name)
    if ext not in allowed:
        raise Invalid(f"'{name}'은(는) 올릴 수 없는 형식입니다. 허용 확장자: {', '.join(sorted(allowed))}")
    if size <= 0:
        raise Invalid(f"'{name}'은(는) 빈 파일입니다.")
    if size > max_bytes:
        raise Invalid(f"'{name}'이(가) 너무 큽니다(최대 {max_bytes // (1024 * 1024)}MB).")


def _content_type(name: str, given: str | None = None) -> str:
    return (given or mimetypes.guess_type(name)[0] or "application/octet-stream")[:100]


def _origin_code(v: Any, s: Session) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, int):
        if not 1 <= v <= len(ORIGIN_NAMES):
            raise Invalid(f"출처 {v}이 없습니다.")
        return code(ORIGIN_MAJOR, ORIGIN_NAMES[v - 1], session=s)
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        return v
    return code(ORIGIN_MAJOR, v, session=s)


def _origin_max(a: str | None, b: str | None) -> str | None:
    """출처는 코드 순서가 곧 높낮이다(자사 < 발주처 제공 < 라이선서 제공)."""
    return max([x for x in (a, b) if x], default=None)


def _kind_code(v: Any, s: Session) -> str:
    v = str(v).strip()
    return v if len(v) == 7 and v.isdigit() else code(KIND_MAJOR, v, session=s)


def _grade_of(v: Any, s: Session) -> str | None:
    return grade_max(v, None, session=s)


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + n, day=28)


def _new_retain(s: Session) -> date:
    return _add_years(clock.today(), env_int("att.retain_years", 10, session=s))


def _group(s: Session, seq: int | None) -> SyAttachGroup:
    g = s.get(SyAttachGroup, seq) if seq else None
    if g is None:
        raise NotFound("없는 첨부 묶음입니다.")
    return g


def _file(s: Session, group_seq: int, serl: int, *, deleted_ok: bool = False) -> SyAttachFile:
    f = s.get(SyAttachFile, (group_seq, serl))
    if f is None or (f.is_deleted and not deleted_ok):
        raise NotFound("없는 파일입니다.")
    return f


def _norm_ctx(ctx: Any) -> tuple[str | None, str, int]:
    """ctx = 문자열(결재 문서 ID) 또는 {ref, client_ip, page}. → (원천 문서, 접속 IP, 쪽)."""
    ref: Any = None
    ip: Any = None
    page = 1
    if isinstance(ctx, dict):
        ref, ip = ctx.get("ref"), ctx.get("client_ip")
        try:
            page = int(ctx.get("page") or 1)
        except (TypeError, ValueError):
            page = 1
    elif ctx not in (None, ""):
        ref = str(ctx)
    ip = ip or ctxmod.current().client_ip or "-"
    return (str(ref)[:100] if ref else None), str(ip)[:45], max(page, 1)


def _log_view(s: Session, *, user_seq: int, group_seq: int, serl: int, grade: str, result: str, deny_reason: str | None,
              ref: str | None, ip: str) -> None:
    s.add(SyAttachViewLog(viewed_at=clock.now(), user_seq=user_seq, attach_group_seq=group_seq, serl=serl, sec_grade=grade,
                          result=code(VIEW_MAJOR, result, session=s), deny_reason=(deny_reason or None) and deny_reason[:200],
                          ctx_ref=ref, client_ip=ip))
    s.flush()


# ================================================================ attach_put


class PutResult(tuple):
    """`(attach_group_seq, [serl])`처럼 풀어 쓸 수 있고 `.warnings`(같은 해시 경고 문구)를 더 가진다."""

    warnings: list[str]

    def __new__(cls, group_seq: int, serls: list[int], warnings: list[str]):
        o = super().__new__(cls, (group_seq, serls))
        o.warnings = warnings
        return o


def attach_put(attach_group_seq: int | None, files: list[dict], sec_grade: Any, data_origin: Any, owner_doc: str | None,
               src_table: str | None, src_seq: int | None, src_kind: str = "업로드", *,
               session: Session | None = None) -> PutResult:
    """파일들을 묶음(None이면 새로)에 올린다 → (attach_group_seq, [serl]).

    확장자·크기는 파일을 하나라도 어기면 아무것도 저장하지 않고 거절한다. 묶음 등급 = 넘긴 등급과 파일 등급, 기존 묶음 등급 중 가장
    높은 것이고, 올라가면 묶음의 기존 파일도 그 등급으로 올린다(파일 등급·출처는 묶음 아래로 둘 수 없다). 같은 해시의 파일이 같은
    묶음에 이미 있으면 올리되 `.warnings`에 경고를 담는다.
    """
    s = _s(session)
    if not files:
        raise Invalid("올릴 파일이 없습니다.")
    allowed = _allowed_ext(s)
    max_bytes = env_int("att.max_file_mb", 100, session=s) * 1024 * 1024
    kind = _kind_code(src_kind, s)
    base_grade, base_origin = _grade_of(sec_grade, s), _origin_code(data_origin, s)
    prepared: list[dict] = []
    for f in files:
        data = f.get("data")
        if not isinstance(data, (bytes, bytearray)):
            raise Invalid("파일 내용(data)이 바이트가 아닙니다.")
        name = _clean_name(f.get("file_name"))
        _check_file(s, name, len(data), allowed, max_bytes)
        grade = grade_max(f.get("sec_grade"), base_grade, session=s)
        if grade is None:
            raise Invalid("등급을 정하십시오.")
        origin = _origin_max(_origin_code(f.get("data_origin"), s), base_origin)
        if origin is None:
            raise Invalid("출처를 정하십시오.")
        prepared.append(dict(name=name, data=bytes(data), content_type=_content_type(name, f.get("content_type")),
                             grade=grade, origin=origin, hash=hashlib.sha256(data).hexdigest()))
    top_grade, top_origin = prepared[0]["grade"], prepared[0]["origin"]
    for p in prepared[1:]:
        top_grade, top_origin = grade_max(top_grade, p["grade"], session=s), _origin_max(top_origin, p["origin"])
    if attach_group_seq is None:
        g = SyAttachGroup(owner_doc=(owner_doc or None) and owner_doc[:2], src_table=src_table, src_seq=src_seq,
                          sec_grade=top_grade, data_origin=top_origin, retain_until=_new_retain(s))
        s.add(g)
        s.flush()
    else:
        g = _group(s, attach_group_seq)
        if not g.owner_doc and owner_doc:
            g.owner_doc = owner_doc[:2]
        if g.src_table is None and src_table:
            g.src_table, g.src_seq = src_table, src_seq
        g.sec_grade = grade_max(g.sec_grade, top_grade, session=s)
        g.data_origin = _origin_max(g.data_origin, top_origin)
    _sync_file_grades(s, g)
    seen = {h for (h,) in s.execute(select(SyAttachFile.file_hash).where(
        SyAttachFile.attach_group_seq == g.attach_group_seq, SyAttachFile.is_deleted == False))  # noqa: E712
        if h}
    serl = int(s.scalar(select(func.max(SyAttachFile.serl)).where(SyAttachFile.attach_group_seq == g.attach_group_seq)) or 0)
    serls: list[int] = []
    warnings: list[str] = []
    for p in prepared:
        serl += 1
        if p["hash"] in seen:
            warnings.append(f"'{p['name']}'은(는) 같은 묶음에 이미 같은 내용의 파일이 있습니다.")
        seen.add(p["hash"])
        s.add(SyAttachFile(attach_group_seq=g.attach_group_seq, serl=serl, file_name=p["name"], file_size=len(p["data"]),
                           content_type=p["content_type"], storage_key=_store(p["data"]), file_hash=p["hash"],
                           sec_grade=g.sec_grade, data_origin=g.data_origin, src_kind=kind, is_deleted=False))
        serls.append(serl)
    s.flush()
    return PutResult(g.attach_group_seq, serls, warnings)


def _sync_file_grades(s: Session, g: SyAttachGroup) -> None:
    """묶음 등급·출처가 올랐으면 그보다 낮은 파일도 올린다(파일 등급·출처는 묶음 아래로 둘 수 없다, 6.6절)."""
    gl = grade_level(g.sec_grade, session=s)
    for f in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == g.attach_group_seq)):
        if grade_level(f.sec_grade, session=s) < gl:
            f.sec_grade = g.sec_grade
        f.data_origin = _origin_max(f.data_origin, g.data_origin)
    s.flush()


# ================================================================ 목록·삭제·등급·보존·복사


def _row(s: Session, f: SyAttachFile) -> dict:
    return {"attach_group_seq": f.attach_group_seq, "serl": f.serl, "file_name": f.file_name, "file_size": f.file_size,
            "content_type": f.content_type, "file_hash": f.file_hash, "sec_grade": f.sec_grade,
            "sec_grade_name": code_name(f.sec_grade, session=s), "data_origin": f.data_origin,
            "data_origin_name": code_name(f.data_origin, session=s), "src_kind": f.src_kind,
            "src_kind_name": code_name(f.src_kind, session=s), "fetch_status": f.fetch_status, "created_at": f.created_at,
            "created_by": f.created_by}


def attach_list(attach_group_seq: int | None, *, session: Session | None = None) -> list[dict]:
    """묶음의 파일 행(삭제 표시 뺌, 가져오기 상태 포함). 저장소 키·ERP 파일 키는 내지 않는다."""
    if not attach_group_seq:
        return []
    s = _s(session)
    q = select(SyAttachFile).where(SyAttachFile.attach_group_seq == attach_group_seq,
                                   SyAttachFile.is_deleted == False).order_by(SyAttachFile.serl)  # noqa: E712
    return [_row(s, f) for f in s.scalars(q)]


def attach_delete(attach_group_seq: int, serl: int, reason: str | None = None, *, session: Session | None = None) -> None:
    """삭제 표시만 한다. 실제 파일은 보존 기한이 지난 뒤 `SY.ATTACH.PURGE`가 지운다. 이미 삭제 표시면 그대로 둔다.
    상신된 문서의 첨부를 막는 것은 03의 몫이다(7.11절)."""
    s = _s(session)
    f = _file(s, attach_group_seq, serl, deleted_ok=True)
    if f.is_deleted:
        return
    f.is_deleted, f.deleted_by, f.deleted_at = True, ctxmod.current().user_seq, clock.now()
    f.delete_reason = (reason or "")[:200] or None
    s.flush()


def attach_raise_grade(attach_group_seq: int, sec_grade: Any, *, session: Session | None = None) -> None:
    """묶음 등급을 올린다(파일도 함께). 낮추려 하면 거절한다."""
    s = _s(session)
    g = _group(s, attach_group_seq)
    new = _grade_of(sec_grade, s)
    if new is None:
        raise Invalid("등급을 정하십시오.")
    if grade_level(new, session=s) < grade_level(g.sec_grade, session=s):
        raise Invalid(f"등급은 낮출 수 없습니다(지금 {code_name(g.sec_grade, session=s)}).")
    g.sec_grade = new
    _sync_file_grades(s, g)


def _as_date(v: Any) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("보존 기한 날짜가 올바르지 않습니다.") from None


def attach_retain(attach_group_seq: int, until: Any, reason: str, *, session: Session | None = None) -> None:
    """보존 기한을 늘린다. 줄이려 하면 거절하고, 이유는 꼭 적는다."""
    s = _s(session)
    g = _group(s, attach_group_seq)
    new = _as_date(until)
    if g.retain_until and new < g.retain_until:
        raise Invalid(f"보존 기한은 줄일 수 없습니다(지금 {g.retain_until}).")
    if not (reason or "").strip():
        raise Invalid("보존 기한을 늘리는 이유를 적으십시오.")
    if g.retain_until == new:
        return
    g.retain_until, g.retain_reason = new, reason.strip()[:200]
    s.flush()


def attach_copy(attach_group_seq: int, owner_doc: str | None, src_table: str | None, src_seq: int | None, *,
                session: Session | None = None) -> int:
    """삭제되지 않은 파일을 새 묶음으로 복사한다(저장소 파일은 공유하지 않고 새 키로 복사). 등급·출처는 그대로, 보존 기한은 새로 센다.
    ERP 사본을 아직 받지 못한 파일(바이트가 없다)은 건너뛴다."""
    s = _s(session)
    old = _group(s, attach_group_seq)
    g = SyAttachGroup(owner_doc=(owner_doc or None) and owner_doc[:2], src_table=src_table, src_seq=src_seq,
                      sec_grade=old.sec_grade, data_origin=old.data_origin, retain_until=_new_retain(s))
    s.add(g)
    s.flush()
    serl = 0
    for f in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == attach_group_seq,
                                                  SyAttachFile.is_deleted == False).order_by(SyAttachFile.serl)):  # noqa: E712
        if not f.storage_key:
            continue
        serl += 1
        s.add(SyAttachFile(attach_group_seq=g.attach_group_seq, serl=serl, file_name=f.file_name, file_size=f.file_size,
                           content_type=f.content_type, storage_key=_store(_load(f.storage_key)), file_hash=f.file_hash,
                           sec_grade=f.sec_grade, data_origin=f.data_origin, src_kind=f.src_kind, is_deleted=False))
    s.flush()
    return g.attach_group_seq


# ================================================================ attach_get / attach_bytes


class AttachGet(dict):
    """`attach_get`의 결과. 평범한 dict `{mode, url, reason, file_name, content_type, file_size, sec_grade, …}`이면서 `.read()`를 가진다.
    `.read()`: 내려받기면 파일 바이트, 화면보기면 (워터마크를 넣은) 쪽 이미지 PNG, 거부면 `Forbidden`."""

    _reader: Callable[[], bytes] | None = None

    def read(self) -> bytes:
        if self["mode"] == "거부" or self._reader is None:
            raise Forbidden(self.get("reason") or "열 수 없는 파일입니다.")
        return self._reader()


def _font(size: int):
    from PIL import ImageFont

    for path in ("C:/Windows/Fonts/malgun.ttf", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
                 "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
                 "/Library/Fonts/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)  # 한글 글꼴이 없으면 한글이 네모로 보인다(서버에 글꼴을 깔 것)


def _watermark(img, text: str):
    """쪽 이미지 전체에 비스듬한 반투명 글씨를 되풀이해 깐다(7.11절 `attach_get` 워터마크)."""
    from PIL import Image, ImageDraw

    img = img.convert("RGBA")
    w, h = img.size
    size = max(14, min(w, h) // 30)
    font = _font(size)
    tw = int(ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(text, font=font)) + size * 2
    th = size * 4
    side = int((w * w + h * h) ** 0.5) + 2 * th
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    row = 0
    for y in range(0, side, th):
        x = -(tw // 2) * (row % 2)
        while x < side:
            d.text((x, y), text, font=font, fill=(110, 110, 110, 95))
            x += tw
        row += 1
    layer = layer.rotate(30, resample=Image.BICUBIC)
    left, top = (side - w) // 2, (side - h) // 2
    return Image.alpha_composite(img, layer.crop((left, top, left + w, top + h))).convert("RGB")


def _page_count(data: bytes, ext: str) -> int:
    if ext == "pdf":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        try:
            return len(pdf)
        finally:
            pdf.close()
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im.verify()
    return 1


def _render_page(data: bytes, ext: str, page: int, watermark: str) -> bytes:
    """PDF·이미지의 한 쪽을 그려 워터마크를 넣은 PNG로 돌려준다."""
    from PIL import Image

    if ext == "pdf":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        try:
            if page > len(pdf):
                raise Invalid(f"{page}쪽이 없습니다(모두 {len(pdf)}쪽).")
            pg = pdf[page - 1]
            pw, ph = pg.get_size()
            scale = min(2.0, 2200 / max(pw, ph, 1))
            img = pg.render(scale=scale).to_pil()
        finally:
            pdf.close()
    else:
        if page != 1:
            raise Invalid("이미지는 1쪽뿐입니다.")
        img = Image.open(io.BytesIO(data))
        img.load()
        img.thumbnail((2200, 2200))
    out = io.BytesIO()
    _watermark(img, watermark).save(out, format="PNG")
    return out.getvalue()


def _who(s: Session, user_seq: int) -> tuple[str, str]:
    """워터마크의 사번·성명. 사원이 없는 계정은 사용자 ID로 대신한다."""
    emp_no = emp_of_user(user_seq, session=s)
    e = emp_get(emp_no, session=s) if emp_no else None
    if e:
        return e["emp_no"], e["name"]
    u = s.get(SyUser, user_seq)
    return "-", (u.user_id if u else str(user_seq))


def attach_get(attach_group_seq: int, serl: int, user_seq: int, ctx: Any = None, *,
               session: Session | None = None) -> AttachGet:
    """파일 하나를 꺼낼 수 있는지 등급으로 판정하고 열람 기록을 남긴다(7.11절). 문서와의 관계는 부른 쪽이 먼저 판정한다.

    등급 < `att.block_download_grade`면 `내려받기`, 이상이면 `화면보기`(PDF·이미지를 워터마크를 넣은 쪽 이미지로)이고 다른 형식은 `거부`.
    `통제기술`이면 `grade_cleared`도 본다. 거부도 기록한다. 파일이 없거나 삭제 표시면 `NotFound`(기록 없음).
    `ctx` = 결재 문서 ID 문자열 또는 `{ref, client_ip, page}`(화면 보기의 쪽, 1부터).
    """
    s = _s(session)
    f = _file(s, attach_group_seq, serl)
    ref, ip, page = _norm_ctx(ctx)
    grade = f.sec_grade
    base = {"mode": "거부", "url": None, "reason": None, "file_name": f.file_name, "content_type": f.content_type,
            "file_size": f.file_size, "sec_grade": code_name(grade, session=s)}

    def deny(reason: str) -> AttachGet:
        _log_view(s, user_seq=user_seq, group_seq=attach_group_seq, serl=serl, grade=grade, result="거부", deny_reason=reason,
                  ref=ref, ip=ip)
        r = AttachGet({**base, "reason": reason})
        return r

    if not f.storage_key:
        return deny("첨부를 받는 중입니다." if f.fetch_status == "대기" else "받지 못한 첨부 파일입니다.")
    if code_name(grade, session=s) == "통제기술":
        emp_no = emp_of_user(user_seq, session=s)
        ok = grade_cleared(emp_no, grade, session=s) if emp_no else {"ok": False, "reason": "사원 아님"}
        if not ok["ok"]:
            return deny(f"통제기술 등급 파일을 볼 자격이 없습니다({ok['reason']}).")
    block = env_code("att.block_download_grade", None, session=s) or code(GRADE_MAJOR, "대외비", session=s)
    key = f.storage_key
    if grade_level(grade, session=s) < grade_level(block, session=s):
        _log_view(s, user_seq=user_seq, group_seq=attach_group_seq, serl=serl, grade=grade, result="내려받기", deny_reason=None,
                  ref=ref, ip=ip)
        r = AttachGet({**base, "mode": "내려받기"})
        r._reader = lambda: _load(key)
        return r
    ext = _ext(f.file_name)
    if ext not in VIEWABLE_EXT:
        return deny("대외비 이상 파일은 내려받을 수 없습니다")
    try:
        data = _load(key)
        pages = _page_count(data, ext)
    except Exception:  # 깨진 PDF·이미지, 비밀번호가 걸린 PDF
        return deny("화면 보기를 준비하지 못했습니다. 대외비 이상 파일은 내려받을 수 없습니다.")
    if page > pages:
        raise Invalid(f"{page}쪽이 없습니다(모두 {pages}쪽).")
    emp_no, name = _who(s, user_seq)
    mark = f"{env('sy.company_name', '그룹웨어 결재', session=s)} {emp_no} {name} {clock.now():%Y-%m-%d %H:%M}"
    # 같은 화면 보기에서 쪽만 넘기는 요청이 쪽마다 기록을 쌓지 않게 한다. 첫 쪽이거나, 최근 같은 사람·파일·문서의 화면 보기 기록이
    # 없으면 남긴다(쪽을 건너뛰어 직접 불러도 한 번은 남는다).
    recent = None
    if page > 1:
        recent = s.scalar(select(SyAttachViewLog.view_seq).where(
            SyAttachViewLog.user_seq == user_seq, SyAttachViewLog.attach_group_seq == attach_group_seq,
            SyAttachViewLog.serl == serl, SyAttachViewLog.result == code(VIEW_MAJOR, "화면보기", session=s),
            SyAttachViewLog.ctx_ref == ref,
            SyAttachViewLog.viewed_at >= clock.now() - timedelta(minutes=VIEW_RELOG_MIN)).limit(1))
    if recent is None:
        _log_view(s, user_seq=user_seq, group_seq=attach_group_seq, serl=serl, grade=grade, result="화면보기", deny_reason=None,
                  ref=ref, ip=ip)
    r = AttachGet({**base, "mode": "화면보기", "content_type": "image/png", "page": page, "page_count": pages,
                   "watermark": mark})
    r._reader = lambda: _render_page(data, ext, page, mark)
    return r


def attach_response(result: AttachGet) -> Response:
    """`attach_get`의 결과로 HTTP 응답을 만든다(03의 문서 화면 API가 부른다). 거부면 403, 아니면 `Cache-Control: no-store`."""
    body = result.read()  # 거부면 Forbidden
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if result["mode"] == "화면보기":
        headers.update({"Content-Disposition": "inline", "X-Page": str(result["page"]), "X-Page-Count": str(result["page_count"])})
        return Response(content=body, media_type="image/png", headers=headers)
    headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(result['file_name'])}"
    return Response(content=body, media_type=result["content_type"] or "application/octet-stream", headers=headers)


def attach_bytes(attach_group_seq: int, serl: int, purpose: str, ctx: Any = None, *, session: Session | None = None) -> bytes:
    """파일 바이트(서버 안에서만 쓴다. 주소·화면 API를 만들지 않는다). 열람 기록 결과 `출력합성`.
    용도(`purpose`)는 기록의 사유 칸에 `용도: …`로 남긴다(기록 표에 용도 칸이 없다). 등급 판정은 하지 않는다 — 부른 문서가 사람 없이
    서버에서 출력물에 합성하는 일이라서다(직인, 02 7.10절). 사람이 보는 길은 `attach_get`뿐이다."""
    s = _s(session)
    f = _file(s, attach_group_seq, serl)
    if not f.storage_key:
        raise Conflict("아직 받지 못한 첨부 파일입니다.")
    ref, ip, _page = _norm_ctx(ctx)
    uid = ctxmod.current().user_seq or system_user("SYSTEM", session=s)
    data = _load(f.storage_key)
    _log_view(s, user_seq=uid, group_seq=attach_group_seq, serl=serl, grade=f.sec_grade, result="출력합성",
              deny_reason=f"용도: {purpose}", ref=ref, ip=ip)
    return data


def attach_view_list(attach_group_seq: int, *, serl: int | None = None, session: Session | None = None) -> list[dict]:
    """묶음(또는 파일 하나)의 열람 기록 `[{viewed_at, emp_no, name, file_name, result}]` + `serl`·`ctx_ref`·`deny_reason`·`user_seq`.
    오래된 것부터."""
    s = _s(session)
    q = (select(SyAttachViewLog, SyAttachFile.file_name, OgEmp.emp_no, OgEmp.emp_name, SyUser.user_id)
         .join(SyAttachFile, (SyAttachFile.attach_group_seq == SyAttachViewLog.attach_group_seq)
               & (SyAttachFile.serl == SyAttachViewLog.serl))
         .outerjoin(SyUser, SyUser.user_seq == SyAttachViewLog.user_seq)
         .outerjoin(OgEmp, OgEmp.emp_seq == SyUser.emp_seq)
         .where(SyAttachViewLog.attach_group_seq == attach_group_seq)
         .order_by(SyAttachViewLog.viewed_at, SyAttachViewLog.view_seq))
    if serl is not None:
        q = q.where(SyAttachViewLog.serl == serl)
    return [{"viewed_at": v.viewed_at, "emp_no": emp_no, "name": emp_name or user_id, "file_name": fname,
             "result": code_name(v.result, session=s), "serl": v.serl, "ctx_ref": v.ctx_ref, "deny_reason": v.deny_reason,
             "user_seq": v.user_seq} for v, fname, emp_no, emp_name, user_id in s.execute(q)]


# ================================================================ ERP 사본


def _erp_key(url: Any) -> str:
    """IF-GW-02 파일 목록의 조회 주소에서 파일 키를 꺼낸다. 호스트는 보지 않는다(연결은 `if.erp_base_url`로만)."""
    path = urlsplit(str(url or "")).path
    if not path.startswith(ERP_FILE_PATH):
        raise Invalid("첨부 파일의 조회 주소가 올바르지 않습니다.")
    key = path[len(ERP_FILE_PATH):]
    if not _REF_RE.match(key):
        raise Invalid("첨부 파일의 조회 주소가 올바르지 않습니다.")
    return key


def attach_import_erp(file_refs: list[dict], sec_grade: Any, data_origin: Any, owner_doc: str | None, src_table: str | None,
                      src_seq: int | None, *, session: Session | None = None) -> int | None:
    """IF-GW-02의 첨부 파일 목록 `[{file_name, size, hash, url}]`로 묶음과 파일 행(첨부출처 `ERP사본`, 가져오기 상태 `대기`)을 바로 만들고
    묶음 키를 돌려준다. 파일은 `SY.ATTACH.FETCH`가 받는다. 목록이 비면 None. 형식·확장자·크기가 틀리면 `Invalid`(04가 `첨부형식`으로 거절)."""
    s = _s(session)
    if not file_refs:
        return None
    allowed = _allowed_ext(s)
    max_bytes = env_int("att.max_file_mb", 100, session=s) * 1024 * 1024
    grade, origin = _grade_of(sec_grade, s), _origin_code(data_origin, s)
    if grade is None or origin is None:
        raise Invalid("등급과 출처를 정하십시오.")
    prepared = []
    for r in file_refs:
        name = _clean_name(r.get("file_name"))
        try:
            size = int(r.get("size"))
        except (TypeError, ValueError):
            raise Invalid(f"'{name}'의 크기가 올바르지 않습니다.") from None
        h = str(r.get("hash") or "")
        if not _HASH_RE.match(h):
            raise Invalid(f"'{name}'의 해시가 올바르지 않습니다.")
        _check_file(s, name, size, allowed, max_bytes)
        prepared.append((name, size, h.lower(), _erp_key(r.get("url"))))
    g = SyAttachGroup(owner_doc=(owner_doc or None) and owner_doc[:2], src_table=src_table, src_seq=src_seq, sec_grade=grade,
                      data_origin=origin, retain_until=_new_retain(s))
    s.add(g)
    s.flush()
    kind = code(KIND_MAJOR, "ERP사본", session=s)
    for i, (name, size, h, key) in enumerate(prepared, 1):
        s.add(SyAttachFile(attach_group_seq=g.attach_group_seq, serl=i, file_name=name, file_size=size,
                           content_type=_content_type(name), storage_key=None, file_hash=None, sec_grade=grade,
                           data_origin=origin, src_kind=kind, erp_file_ref=key, erp_hash=h, erp_size=size,
                           fetch_status="대기", fetch_try=0, is_deleted=False))
    s.flush()
    return g.attach_group_seq


def attach_import_status(attach_group_seq: int | None, *, session: Session | None = None) -> dict:
    """묶음의 가져오기 상태 `{all_done, pending, failed}`. `pending`·`failed`는 삭제 표시가 아닌 ERP 사본의 건수, `all_done`은 둘 다 0일 때 참.
    04 `ex_draft_check`가 상신 전에 부른다(pending > 0이면 "첨부를 받는 중입니다", failed > 0이면 상신을 막는다)."""
    if not attach_group_seq:
        return {"all_done": True, "pending": 0, "failed": 0}
    s = _s(session)
    rows = s.scalars(select(SyAttachFile.fetch_status).where(
        SyAttachFile.attach_group_seq == attach_group_seq, SyAttachFile.is_deleted == False,  # noqa: E712
        SyAttachFile.fetch_status.is_not(None))).all()
    pending, failed = sum(1 for x in rows if x == "대기"), sum(1 for x in rows if x == "실패")
    return {"all_done": pending == 0 and failed == 0, "pending": pending, "failed": failed}


def attach_refetch(attach_group_seq: int, serl: int, *, session: Session | None = None) -> None:
    """[가져오기 다시](5.18절): 실패한 ERP 사본을 대기로 돌린다. 크기·해시가 달라 실패한 것은 ERP에서 다시 상신해야 하므로 막는다."""
    s = _s(session)
    f = _file(s, attach_group_seq, serl)
    if f.fetch_status != "실패":
        raise Conflict("가져오기에 실패한 파일만 다시 받을 수 있습니다.")
    if (f.fetch_error or "").startswith(MISMATCH_PREFIX):
        raise Conflict("받은 내용이 ERP가 알려 준 크기·해시와 달라 실패한 파일입니다. ERP에서 다시 상신하십시오.")
    f.fetch_status, f.fetch_try, f.fetch_error = "대기", 0, None
    s.flush()


@dataclass
class FetchStats:
    picked: int = 0
    done: int = 0
    retry: int = 0
    failed: int = 0
    waiting: int = 0  # 재시도 간격이 아직 안 된 건
    config_error: str | None = None


def _erp_get(base_url: str, account_id: str, sign_key: bytes, path: str, timeout: float):
    """서명한 GET(본문 자리는 빈 문자열). 공용 `IfClient`는 응답 본문을 JSON·앞 4000자로만 돌려줘 파일 바이트를 받을 수 없어
    같은 서명·같은 전송 장치(`set_transport`)로 따로 부른다. → (상태 또는 None, 바이트, 요청ID, 오류, 소요 ms)."""
    import time

    url = str(httpx.URL(base_url.rstrip("/") + path))  # 실제로 나가는 주소로 서명한다(서명 v2: 메서드·경로·쿼리)
    headers = sign_headers(account_id, sign_key, b"", method="GET", url=url)
    rid = headers["X-IF-Request-Id"]
    t0 = time.perf_counter()
    try:
        with httpx.Client(transport=ifclient._transport, timeout=timeout) as c:
            r = c.get(url, headers=headers)
        return r.status_code, r.content, rid, None, int((time.perf_counter() - t0) * 1000)
    except (httpx.TimeoutException, httpx.TransportError) as e:
        return None, b"", rid, f"{type(e).__name__}: {e}", int((time.perf_counter() - t0) * 1000)


def _result(name: str) -> str:
    return code("1517", name)


def attach_fetch_due(*, limit: int = 50, job_run_seq: int | None = None, session: Session | None = None) -> FetchStats:
    """`SY.ATTACH.FETCH`의 본체(7.11절). 가져오기 `대기`인 ERP 사본을 ERP에서 받아 크기·해시를 대조한다.

    같으면 저장하고 `완료`. 다르면 `실패`(`내용 불일치…`, 다시 받지 않음)와 `IF-FAILED`. ERP가 4xx로 거절해도 `실패`. 연결 오류·시간 초과·5xx는
    연동 재시도와 같은 간격(`if.retry_first_min` × 2^(n−1)분)으로 `if.retry_max`(6)회까지 다시 하고 그래도 안 되면 `실패`. 시도마다 연동 기록
    (`if_log`, 방향 보냄·호출방식 동기)을 남긴다. 연동 계정·키·주소를 쓸 수 없으면 파일은 그대로 두고(설정이 풀리면 이어서 받는다)
    `IF-FAILED`를 한 번 보낸다.
    """
    s = _s(session)
    st = FetchStats()
    now = clock.now()
    max_try = env_int("if.retry_max", 6, session=s)
    first_min = env_int("if.retry_first_min", 1, session=s)
    kind = code(KIND_MAJOR, "ERP사본", session=s)
    cands = list(s.scalars(select(SyAttachFile).where(
        SyAttachFile.src_kind == kind, SyAttachFile.fetch_status == "대기", SyAttachFile.is_deleted == False)  # noqa: E712
        .order_by(SyAttachFile.attach_group_seq, SyAttachFile.serl)))
    due = []
    for f in cands:
        n = f.fetch_try or 0
        if n and (f.updated_at or now) + timedelta(minutes=first_min * 2 ** (n - 1)) > now:
            st.waiting += 1
            continue
        due.append(f)
    due = due[:limit]
    if not due:
        return st
    acct = send_account(s)
    why = keys.unusable_reason(acct)
    base_url = (env("if.erp_base_url", None, session=s) or (acct.base_url if acct else None) or "").strip()
    if not why and not base_url:
        why = "ERP 연동 주소(if.erp_base_url)가 없습니다."
    if why:
        st.config_error = why
        _notify("IF-FAILED", if_no="IF-GW-02", if_key="ERP 파일 가져오기", outbox_seq=None,
                error=f"ERP 첨부를 가져올 수 없습니다: {why}", http_status=None, waiting_later=len(due), receivers=["SYSADMIN"])
        return st
    sign_key = keys.sign_key_for_send(acct)
    timeout = float(env_int("if.http_timeout_sec", 30, session=s))
    for f in due:
        st.picked += 1
        key_ref = f.erp_file_ref or ""
        path = ERP_FILE_PATH + quote(key_ref, safe="")
        started = clock.now_ms()
        status, body, rid, err, ms = _erp_get(base_url, acct.account_id, sign_key, path, timeout)
        f.fetch_try = tries = (f.fetch_try or 0) + 1
        lg = dict(direction=code("1515", "보냄"), call_kind=code("1518", "동기"), if_no="IF-GW-02",
                  if_key=f"GET {ERP_FILE_PATH}{key_ref} {f.file_name}"[:100], request_id=rid, account_id=acct.account_id,
                  job_run_seq=job_run_seq, started_at=started, ended_at=clock.now_ms(), elapsed_ms=ms, http_status=status,
                  created_at=clock.now(), body_is_summary=False)
        outcome, detail = "", ""
        if status is not None and 200 <= status < 300:
            digest = hashlib.sha256(body).hexdigest()
            if len(body) == f.erp_size and digest == (f.erp_hash or "").lower():
                f.storage_key, f.file_hash, f.file_size = _store(body), digest, len(body)
                f.fetch_status, f.fetch_error = "완료", None
                outcome, detail = "완료", "크기·해시 일치, 첨부 완료"
            else:
                f.fetch_status = "실패"
                detail = (f"{MISMATCH_PREFIX}: 받은 파일의 크기·해시가 ERP가 알려 준 값과 다릅니다"
                          f"(받음 {len(body)}바이트, 안내 {f.erp_size}바이트).")
                f.fetch_error = detail[:500]
                outcome = "실패"
        elif status is None or status >= 500:
            detail = err or f"HTTP {status}"
            f.fetch_error = detail[:500]
            outcome = "재시도" if tries <= max_try else "실패"
            if outcome == "실패":
                f.fetch_status = "실패"
                detail = f"재시도 {max_try}회를 다 썼습니다: {detail}"
                f.fetch_error = detail[:500]
        else:  # 4xx: ERP가 거절한 것이라 다시 해 봐야 같다
            f.fetch_status = "실패"
            detail = f"ERP가 파일 조회를 거절했습니다(HTTP {status})."
            f.fetch_error = detail
            outcome = "실패"
        if outcome == "완료":
            st.done += 1
            lg.update(agent_result=_result("성공"), agent_detail=detail, gw_result=_result("성공"), gw_detail=detail,
                      processed_count=1)
        elif outcome == "재시도":
            st.retry += 1
            wait = first_min * 2 ** (tries - 1)
            lg.update(agent_result=_result("실패"), agent_detail=detail[:1000], gw_result=_result("경고"),
                      gw_detail=f"재시도 {tries}회째, {wait}분 뒤", error_count=1)
        else:
            st.failed += 1
            lg.update(agent_result=_result("실패"), agent_detail=detail[:1000], gw_result=_result("실패"),
                      gw_detail="첨부 실패", error_count=1)
            _notify("IF-FAILED", if_no="IF-GW-02", if_key=lg["if_key"], outbox_seq=None,
                    error=f"ERP 첨부 {key_ref} 가져오기 실패: {detail}", http_status=status, waiting_later=0,
                    receivers=["SYSADMIN"])
        s.add(IfLog(**lg))
        s.flush()
    return st


# ================================================================ 첨부 정리 (`SY.ATTACH.PURGE`)


@dataclass
class AttachPurgeStats:
    purged: int = 0  # 저장소 키를 비운(파일을 지운) 행 수
    missing: int = 0  # 그중 저장소에 파일이 이미 없던 건(키만 비움)
    kept_shared: int = 0  # 같은 저장소 키를 쓰는 다른 행이 남아 있어 파일은 두고 키만 비운 건
    skipped: str | None = None  # 작업 자체를 건너뛴 까닭


def attach_purge_due(*, today: date | None = None, session: Session | None = None) -> AttachPurgeStats:
    """`SY.ATTACH.PURGE`의 본체(7.11절). **삭제 표시된** 파일 가운데 묶음의 보존 기한(`retain_until`)이 오늘보다 앞선 것의 저장소 파일을 지운다.

    - 삭제 표시가 없는 파일, 보존 기한이 오늘이거나 이후인 묶음, 보존 기한이 비어 있는 묶음은 지우지 않는다(덜 지우는 쪽, 12절).
    - 행은 남기고 `storage_key`만 비운다(열람 기록·01-18 목록이 이 행을 가리킨다). 비운 행은 다시 세지 않으므로 되풀이해 돌려도 같다.
    - 보관대상 `첨부 파일`의 정리방식이 `파일 삭제`가 아니거나 행이 없으면 건너뛴다. 끝나면 `last_purge_at`·`last_purge_count`를 SQL로 남긴다
      (데이터 변경 기록에 쌓지 않는다, `purge_services`와 같다).
    """
    s = _s(session)
    today = today or clock.today()
    st = AttachPurgeStats()
    try:
        tcd = code("1528", "첨부 파일", session=s)
    except Exception:
        st.skipped = "보관대상 첨부 파일이 없음"
        return st
    ret = s.scalars(select(SyRetention).where(SyRetention.target_cd == tcd)).first()
    if ret is None:
        st.skipped = "sy_retention에 첨부 파일 보관대상이 없음"
        return st
    if code_name(ret.purge_kind, session=s) != "파일 삭제":
        st.skipped = f"정리방식 {code_name(ret.purge_kind, session=s)}"
        return st
    rows = list(s.scalars(select(SyAttachFile).join(
        SyAttachGroup, SyAttachGroup.attach_group_seq == SyAttachFile.attach_group_seq)
        .where(SyAttachFile.is_deleted == True, SyAttachFile.storage_key.is_not(None),  # noqa: E712
               SyAttachGroup.retain_until.is_not(None), SyAttachGroup.retain_until < today)
        .order_by(SyAttachFile.attach_group_seq, SyAttachFile.serl)))
    base = _attach_dir()
    for f in rows:
        key = f.storage_key
        in_use = s.scalar(select(func.count()).select_from(SyAttachFile).where(
            SyAttachFile.storage_key == key,
            ~((SyAttachFile.attach_group_seq == f.attach_group_seq) & (SyAttachFile.serl == f.serl)),
            SyAttachFile.is_deleted == False)) or 0  # noqa: E712
        if in_use:
            st.kept_shared += 1  # 쓰는 행이 있는 파일은 지우지 않는다
        elif not _KEY_RE.match(key or ""):
            st.missing += 1  # 모양이 틀린 키는 경로로 쓰지 않는다
        else:
            p = base / key
            if p.is_file():
                p.unlink()
            else:
                st.missing += 1
        s.execute(update(SyAttachFile).where(SyAttachFile.attach_group_seq == f.attach_group_seq, SyAttachFile.serl == f.serl)
                  .values(storage_key=None))
        st.purged += 1
    s.execute(update(SyRetention).where(SyRetention.ret_seq == ret.ret_seq)
              .values(last_purge_at=clock.now(), last_purge_count=st.purged))
    s.flush()
    s.expire_all()
    return st
