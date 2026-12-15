"""메일 한 통을 열어 본다: 첨부의 형식, 압축·문서 안의 글, 표시·주민등록번호·등록 문서와의 일치.
결과(Findings)에는 글의 내용을 담지 않는다(찾은 개인정보, 제목, 본문은 밖으로 나가지 않는다).
판정(막을지)은 rules.py 가 한다. 이 모듈은 파일을 디스크에 풀지 않는다(전부 메모리, 상한 안에서)."""

from __future__ import annotations

import codecs
import email
import email.header
import hashlib
import html
import io
import json
import logging
import re
import unicodedata
import zipfile
from dataclasses import asdict, dataclass, field
from xml.parsers import expat

from .config import GRADES, Policy, Registry
from .textscan import find_markers, find_rrns, fingerprints, marker_pattern

logging.disable(logging.CRITICAL)  # pypdf 등이 표준 오류로 내는 말이 판정 기록과 섞이지 않게


class _Limit(Exception):
    """상한을 넘었다. 이 메일은 내용을 다 볼 수 없다(검사불가)."""


class _Unsafe(Exception):
    """열면 위험한 내용(XML 외부 엔티티·DOCTYPE 등)."""


# ---------------------------------------------------------------- 결과

@dataclass
class Findings:
    subject_len: int = 0
    files: list[dict] = field(default_factory=list)   # 첨부(맨 위 단계): name, bytes, type
    bytes: int = 0
    markers: list[str] = field(default_factory=list)  # 글에서 찾은 표시의 등급
    docs: list[dict] = field(default_factory=list)    # 등록 문서와 일치: id, grade
    rrn: int = 0                                      # 서로 다른 유효 주민등록번호 개수
    unscannable: list[str] = field(default_factory=list)
    mislabeled: list[str] = field(default_factory=list)
    error: str = ""                                   # 분석 중 뜻밖의 예외(종류만). 있으면 오류 줄을 남긴다

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(s: str) -> "Findings":
        return Findings(**json.loads(s))


# ---------------------------------------------------------------- 형식 판별

_OFFICE = ("docx", "xlsx", "pptx", "hwpx")
_ZIPS = ("zip",) + _OFFICE
_OPAQUE_ARCHIVES = {"7z": "7z", "rar": "rar", "gzip": "gzip", "bzip2": "bzip2", "xz": "xz", "tar": "tar"}

EXT_KINDS: dict[str, set[str]] = {
    ".pdf": {"pdf"}, ".docx": {"docx"}, ".xlsx": {"xlsx"}, ".pptx": {"pptx"}, ".hwpx": {"hwpx"},
    ".zip": {"zip", *_OFFICE}, ".jpg": {"jpg"}, ".jpeg": {"jpg"}, ".png": {"png"}, ".gif": {"gif"}, ".webp": {"webp"},
    ".txt": {"text"}, ".csv": {"text"}, ".tsv": {"text"}, ".md": {"text"}, ".log": {"text"}, ".json": {"text"},
    ".xml": {"text"}, ".html": {"text"}, ".htm": {"text"}, ".dxf": {"text"}, ".rtf": {"text"},
    ".dwg": {"dwg"}, ".doc": {"ole2"}, ".xls": {"ole2"}, ".ppt": {"ole2"}, ".hwp": {"ole2"},
    ".7z": {"7z"}, ".rar": {"rar"}, ".gz": {"gzip"}, ".exe": {"exe"}, ".dll": {"exe"},
}


def is_text(data: bytes) -> bool:
    if not data:
        return True
    sample = data[:8192]
    if sample.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return True
    if b"\x00" in sample:
        return False
    if sum(1 for b in sample if b < 9 or 13 < b < 32 and b != 27) / len(sample) > 0.02:
        return False
    for enc in ("utf-8", "cp949"):
        try:
            codecs.getincrementaldecoder(enc)("strict").decode(sample, final=False)
            return True
        except UnicodeDecodeError:
            continue
    return False


def sniff(data: bytes) -> str:
    """내용으로 본 형식. 이름(확장자)은 믿지 않는다."""
    h = data[:1024]
    if data.find(b"%PDF-", 0, 1024) >= 0:
        return "pdf"
    if h.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if h.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole2"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h[:3] == b"\xff\xd8\xff":
        return "jpg"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp"
    if h[:2] == b"MZ" or h[:4] == b"\x7fELF":
        return "exe"
    if h.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if h.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if h[:2] == b"\x1f\x8b":
        return "gzip"
    if h[:3] == b"BZh":
        return "bzip2"
    if h.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if data[257:262] == b"ustar":
        return "tar"
    if re.match(rb"AC1[0-9]{3}", h):
        return "dwg"
    return "text" if is_text(data) else "bin"


def zip_kind(zf: zipfile.ZipFile) -> str:
    names = set(zf.namelist())
    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"
    if "ppt/presentation.xml" in names:
        return "pptx"
    if "Contents/content.hpf" in names or any(n.startswith("Contents/section") for n in names):
        return "hwpx"
    return "zip"


def ext_of(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return "." + base.rsplit(".", 1)[1].lower() if "." in base.strip(".") else ""


def clean_name(raw: str | None, limit: int = 100) -> str:
    """RFC 2047/2231 로 인코딩된 이름을 풀고, 제어·서식 문자(줄바꿈, 글 방향 바꾸기 등)와 경로를 지운다."""
    if not raw:
        return "(이름 없음)"
    s = raw
    if "=?" in s:
        try:
            s = str(email.header.make_header(email.header.decode_header(s)))
        except Exception:
            pass
    s = unicodedata.normalize("NFC", s)
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"))
    s = re.split(r"[\\/]", s)[-1].strip()
    return (s or "(이름 없음)")[:limit]


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


_TAGS = re.compile(r"<(script|style)\b.*?</\1\s*>|<[^>]+>", re.I | re.S)


def html_text(s: str) -> str:
    return html.unescape(_TAGS.sub("\n", s))


# ---------------------------------------------------------------- XML 글 꺼내기(외부 엔티티·DOCTYPE 거부)

_BLOCKS = {"p", "si", "is", "tc", "row", "oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter"}
_HF = {"oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter"}
_SKIP_PARTS = ("theme", "styles", "fontTable", "settings", "webSettings", "numbering", "presProps", "viewProps", "tableStyles")


def _hf_lines(s: str) -> list[str]:
    s = re.sub(r"&[LCR]", "\n", s)
    s = re.sub(r'&"[^"]*"', "", s)
    s = re.sub(r"&\d+|&[A-Za-z]", "", s).replace("&&", "&")
    return s.split("\n")


def parse_xml_text(data: bytes, emit, emit_num) -> None:
    """XML 에서 글(`t` 요소와 머리글·바닥글)을 한 단락(줄)씩 emit 한다. DOCTYPE·엔티티 선언이 있으면 _Unsafe.
    외부 엔티티는 파서가 처음부터 풀지 않는다(핸들러를 달지 않음)."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in data[:64]:
        raise _Unsafe("XML 인코딩")
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise _Unsafe("DOCTYPE")

    stack: list[str] = []
    buf: list[str] = []
    state = {"text": 0, "hf": 0, "num": False}
    hf_buf: list[str] = []

    def flush() -> None:
        if buf:
            line = "".join(buf)
            buf.clear()
            if line.strip():
                emit(line)

    def start(name: str, attrs: dict) -> None:
        local = name.rsplit(":", 1)[-1]
        stack.append(local)
        if local == "t":
            state["text"] += 1
        elif local in _HF:
            state["hf"] += 1
            hf_buf.clear()
        elif local == "c":
            state["num"] = attrs.get("t") in (None, "n")

    def end(name: str) -> None:
        local = stack.pop() if stack else name.rsplit(":", 1)[-1]
        if local == "t":
            state["text"] -= 1
        elif local in _HF:
            state["hf"] -= 1
            for ln in _hf_lines("".join(hf_buf)):
                if ln.strip():
                    emit(ln)
            hf_buf.clear()
        if local in _BLOCKS and local not in _HF:
            flush()

    def chars(s: str) -> None:
        if state["hf"]:
            hf_buf.append(s)
        elif state["text"]:
            buf.append(s)
        elif state["num"] and stack and stack[-1] == "v":
            emit_num(s)

    def forbidden(*_a) -> None:
        raise _Unsafe("DOCTYPE")

    p = expat.ParserCreate()
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
    p.StartDoctypeDeclHandler = forbidden
    p.EntityDeclHandler = forbidden
    p.buffer_text = True
    try:
        p.Parse(data, True)
    except expat.ExpatError as e:
        raise _Unsafe("깨진 XML") from e
    flush()


# ---------------------------------------------------------------- 스캐너

class Scanner:
    def __init__(self, policy: Policy, registry: Registry):
        self.pol, self.reg, self.lim = policy, registry, policy.limits
        self.patterns = marker_pattern(policy.markers, policy.marker_labels)
        self.unpacked = 0
        self.entries = 0
        self.chars = 0
        self.markers: set[str] = set()
        self.rrns: set[str] = set()
        self.fps: set[int] = set()
        self.docs: dict[str, str] = {}
        self.unscannable: list[str] = []
        self.mislabeled: list[str] = []
        self._stream: list[str] | None = None

    # -- 기록
    def flag(self, why: str) -> None:
        if why not in self.unscannable:
            self.unscannable.append(why)

    # -- 글 한 갈래(파일 하나, 문서 XML 한 부분, 본문 한 부분)
    def begin(self) -> None:
        self._stream = []

    def end(self) -> None:
        if self._stream:
            self.fps |= fingerprints("".join(self._stream), self.pol.fp_ngram, self.pol.fp_window)
        self._stream = None

    def add_text(self, text: str) -> None:
        self.chars += len(text)
        if self.chars > self.lim.text_chars:
            raise _Limit("글 분량 상한 초과")
        self.markers |= find_markers(text, self.patterns)
        self.rrns |= find_rrns(text)
        if self._stream is not None:
            self._stream.append(text)
            self._stream.append("\n")

    def add_number(self, s: str) -> None:
        if len(s) in (12, 13):  # 엑셀 숫자 칸의 주민등록번호(앞의 0이 빠질 수 있다)
            self.rrns |= find_rrns(s.zfill(13)[:6] + "-" + s.zfill(13)[6:])

    def as_text(self, text: str) -> None:
        self.begin()
        try:
            self.add_text(text)
        finally:
            self.end()

    # -- 메일
    def scan(self, raw: bytes) -> Findings:
        f = Findings()
        try:
            self._scan_message(raw, f)
        except _Limit as e:
            self.flag(str(e))
        except (RecursionError, MemoryError):
            self.flag("분석 자원 초과")
        except Exception as e:  # 해석기 버그나 뜻밖의 입력. 통과시키지 않고 보류하고, 오류 줄을 남기게 알린다
            self.flag("분석 오류")
            f.error = f"{type(e).__name__}"
        f.markers = sorted(self.markers, key=GRADES.index)
        self._match_registry()
        f.docs = [{"id": i, "grade": g} for i, g in sorted(self.docs.items())]
        f.rrn = len(self.rrns)
        f.unscannable, f.mislabeled = self.unscannable, self.mislabeled
        return f

    def _match_registry(self) -> None:
        hits: dict[int, int] = {}
        for fp in self.fps:
            for di in self.reg.by_fp.get(fp, ()):
                hits[di] = hits.get(di, 0) + 1
        for di, n in hits.items():
            d = self.reg.docs[di]
            if n >= self.pol.fp_min_hits and n / len(d.fps) >= self.pol.fp_ratio:
                self.docs[d.id] = d.grade

    def _scan_message(self, raw: bytes, f: Findings) -> None:
        msg = email.message_from_bytes(raw)
        subject = msg.get("Subject", "")
        try:
            subject = str(email.header.make_header(email.header.decode_header(str(subject))))
        except Exception:
            subject = str(subject)
        f.subject_len = len(subject)
        self.as_text(subject)
        count = 0
        for part in msg.walk():
            count += 1
            if count > self.lim.parts:
                raise _Limit("메일 부분 수 초과")
            if part.is_multipart():
                continue
            ctype = part.get_content_type()
            name = part.get_filename() or part.get_param("name")
            disp = (part.get_content_disposition() or "")
            payload = part.get_payload(decode=True) or b""
            if name is None and disp != "attachment" and ctype in ("text/plain", "text/html"):
                charset = part.get_content_charset() or "utf-8"
                try:
                    text = payload.decode(charset, "replace")
                except LookupError:
                    text = payload.decode("utf-8", "replace")
                self.as_text(html_text(text) if ctype == "text/html" else text)
                continue
            if not payload and name is None:
                continue
            cname = clean_name(name if isinstance(name, str) else None, self.lim.name_chars)
            try:
                kind = self.analyze(cname, payload, depth=1)
            except _Limit as e:  # 한 첨부가 상한을 넘겨도 나머지 첨부는 계속 본다
                self.flag(str(e))
                kind = sniff(payload)
            f.files.append({"name": cname, "bytes": len(payload), "type": kind})
            f.bytes += len(payload)

    # -- 파일 하나
    def analyze(self, name: str, data: bytes, depth: int, label_check: bool = True, embedded: bool = False) -> str:
        kind = sniff(data)
        zf = None
        if kind == "zip":
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
                kind = zip_kind(zf)
            except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
                self.flag("깨진 압축")
        digest = hashlib.sha256(data).hexdigest()
        for d in self.reg.by_sha.get(digest, ()):
            self.docs[d.id] = d.grade
        ext = ext_of(name)
        if label_check and ext in EXT_KINDS and kind not in EXT_KINDS[ext]:
            self.mislabeled.append(f"{ext}!={kind}")
        try:
            if zf is not None:
                self._scan_zip(zf, kind, name, depth)
            elif kind == "pdf":
                self._scan_pdf(data)
            elif kind == "text":
                text = decode_text(data)
                self.as_text(html_text(text) if ext in (".html", ".htm") else text)
            elif kind == "ole2" and not embedded:
                self.flag("구형 문서 형식 또는 암호 문서")
            elif kind in _OPAQUE_ARCHIVES and not embedded:
                self.flag(f"{_OPAQUE_ARCHIVES[kind]} 압축은 열지 않음")
        except _Unsafe as e:
            self.flag(f"열 수 없는 문서({e})")
        return kind

    def _read_entry(self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int | None = None) -> bytes:
        limit = min(cap or self.lim.entry_bytes, self.lim.entry_bytes, self.lim.unpacked_bytes - self.unpacked)
        buf = bytearray()
        with zf.open(info) as fh:
            while chunk := fh.read(65536):
                buf += chunk
                if len(buf) > limit:
                    raise _Limit("푼 크기 상한 초과")
        self.unpacked += len(buf)
        return bytes(buf)

    def _scan_zip(self, zf: zipfile.ZipFile, kind: str, name: str, depth: int) -> None:
        if depth > self.lim.depth:
            self.flag(f"겹친 압축 {self.lim.depth}단계 초과")
            return
        infos = [i for i in zf.infolist() if not i.is_dir()]
        self.entries += len(infos)
        if self.entries > self.lim.entries:
            self.flag("압축 안 파일 수 상한 초과")
            return
        if self.unpacked + sum(i.file_size for i in infos) > self.lim.unpacked_bytes:
            self.flag("푼 크기 상한 초과")  # 겹쳐 놓은 압축 폭탄도 선언한 크기 합계로 풀기 전에 걸린다
            return
        office = kind in _OFFICE
        for info in infos:
            if info.flag_bits & 0x1:
                self.flag("암호 압축")
                continue
            low = info.filename.lower()
            try:
                if office:
                    self._scan_office_entry(zf, info, low, depth)
                else:
                    self.analyze(clean_name(info.filename, self.lim.name_chars), self._read_entry(zf, info), depth + 1)
            except _Limit:
                raise
            except _Unsafe as e:
                self.flag(f"열 수 없는 문서({e})")
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, ValueError, EOFError):
                self.flag("읽을 수 없는 압축 항목")
            except Exception as e:  # zlib.error 등. 한 항목 때문에 전체가 멈추거나 그냥 통과하지 않게
                if e.__class__.__module__ == "zlib":
                    self.flag("읽을 수 없는 압축 항목")
                else:
                    raise

    def _scan_office_entry(self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, low: str, depth: int) -> None:
        base = low.rsplit("/", 1)[-1]
        if low.endswith(".xml") and not any(base.startswith(s.lower()) for s in _SKIP_PARTS):
            data = self._read_entry(zf, info, self.lim.xml_bytes)
            self.begin()
            try:
                parse_xml_text(data, self.add_text, self.add_number)
            finally:
                self.end()
        elif low.endswith(".txt") and low.startswith(("preview/", "contents/")):
            self.as_text(decode_text(self._read_entry(zf, info, self.lim.xml_bytes)))
        elif "/embeddings/" in low or low.startswith("bindata/"):
            self.analyze(clean_name(info.filename, self.lim.name_chars), self._read_entry(zf, info), depth + 1,
                         label_check=False, embedded=True)

    def _scan_pdf(self, data: bytes) -> None:
        try:
            from pypdf import PdfReader
        except ImportError:
            self.flag("PDF 해석기 없음")
            return
        try:
            reader = PdfReader(io.BytesIO(data), strict=False)
            if reader.is_encrypted:
                self.flag("암호 PDF")
                return
            pages = reader.pages
            if len(pages) > self.lim.pdf_pages:
                self.flag("PDF 쪽수 상한 초과")
                return
            self.begin()
            try:
                for page in pages:
                    self.add_text(page.extract_text() or "")
            finally:
                self.end()
        except _Limit:
            raise
        except Exception:
            self.flag("읽을 수 없는 PDF")


def scan_message(raw: bytes, policy: Policy, registry: Registry) -> Findings:
    return Scanner(policy, registry).scan(raw)


def scan_file(path: str, policy: Policy, registry: Registry) -> Scanner:
    """등록 도구용: 파일 하나를 같은 방식으로 읽는다. 해시와 글 조각을 모은 스캐너를 돌려준다."""
    sc = Scanner(policy, Registry())
    with open(path, "rb") as fh:
        data = fh.read()
    from pathlib import Path
    sc.analyze(Path(path).name, data, depth=1, label_check=False)
    return sc


def quick_files(raw: bytes, name_chars: int = 100, max_parts: int = 400) -> list[dict]:
    """내용을 풀지 않고 첨부 목록만(검사가 시간 초과로 끝났을 때 기록에 파일 이름이라도 남기려고). 실패하면 빈 목록."""
    try:
        out = []
        for i, part in enumerate(email.message_from_bytes(raw).walk()):
            if i > max_parts:
                break
            if part.is_multipart():
                continue
            name = part.get_filename() or part.get_param("name")
            if name is None and part.get_content_type() in ("text/plain", "text/html"):
                continue
            data = part.get_payload(decode=True) or b""
            out.append({"name": clean_name(name if isinstance(name, str) else None, name_chars), "bytes": len(data), "type": sniff(data[:1024])})
        return out
    except Exception:
        return []
