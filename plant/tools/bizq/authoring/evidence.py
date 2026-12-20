"""근거 줄 찾기 도우미(온톨로지 작성용)."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]  # 저장소 뿌리
DOCDIR = {"erp": ROOT / "docs/설계/10-ERP", "mes": ROOT / "docs/설계/30-MES", "pms": ROOT / "docs/설계/20-PMS"}
MODDIR = {s: ROOT / f"plant/{s}/backend/{s}/modules" for s in ("erp", "mes", "pms")}


@lru_cache(None)
def lines_of(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")


@lru_cache(None)
def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def rel(p: Path) -> str:
    return p.resolve().relative_to(ROOT.resolve()).as_posix()


def E(p: Path, a: int, b: int | None = None) -> dict:
    return {"source": rel(p), "lines": f"{a}" if not b or b == a else f"{a}-{b}", "checked": sha(p)}


def find(path: str, pattern: str, span: int = 1, nth: int = 1, after: str | None = None) -> dict:
    """저장소 뿌리 기준 경로의 파일에서 정규식에 맞는 n번째 줄(after가 있으면 그 줄 뒤에서)부터 span줄."""
    p = ROOT / path
    ls = lines_of(p)
    start = 0
    if after:
        for i, l in enumerate(ls):
            if re.search(after, l):
                start = i + 1
                break
        else:
            raise LookupError(f"after 없음: {path} {after}")
    k = 0
    for i in range(start, len(ls)):
        if re.search(pattern, ls[i]):
            k += 1
            if k == nth:
                return E(p, i + 1, i + span)
    raise LookupError(f"없음: {path} {pattern}")


_HEAD = r"^(?:\*\*`?{t}`?\*\*|#+ (?:[\d.]+ )?`?{t}`? — )"


@lru_cache(None)
def doc_table(system: str, table: str) -> tuple[Path, int] | None:
    for p in sorted(DOCDIR[system].glob("*.md")):
        for i, l in enumerate(lines_of(p)):
            if re.match(_HEAD.format(t=re.escape(table)), l):
                return p, i
    return None


def doc_col(system: str, table: str, col: str) -> tuple[dict, str] | None:
    """설계서 테이블 표에서 컬럼 줄. (근거, 줄 글)."""
    hit = doc_table(system, table)
    if not hit:
        return None
    p, s = hit
    ls = lines_of(p)
    for j in range(s + 1, min(s + 220, len(ls))):
        l = ls[j]
        if j > s + 2 and (re.match(r"^(\*\*|#)", l)):
            break
        m = re.match(r"^\| ([^|]+) \|", l)
        if m:
            names = [x.strip().strip("`").strip() for x in re.split(r"[,·]", m.group(1))]
            names = [re.sub(r"\s.*$", "", n) for n in names]
            if col in names:
                return E(p, j + 1), l
    return None


def doc_head(system: str, table: str) -> tuple[dict, str] | None:
    hit = doc_table(system, table)
    if not hit:
        return None
    p, s = hit
    return E(p, s + 1), lines_of(p)[s]


@lru_cache(None)
def model_class(system: str, table: str) -> tuple[Path, int, int] | None:
    for p in sorted(MODDIR[system].rglob("models*.py")):
        if "__pycache__" in p.parts:
            continue
        ls = lines_of(p)
        for i, l in enumerate(ls):
            if re.match(rf"^\s+__tablename__\s*=\s*[\"']{re.escape(table)}[\"']", l):
                a = i
                while a > 0 and not ls[a].startswith("class "):
                    a -= 1
                b = i + 1
                while b < len(ls) and not ls[b].startswith("class ") and not ls[b].startswith("def ") and not ls[b].startswith("# ----"):
                    b += 1
                while b > i and not ls[b - 1].strip():
                    b -= 1
                return p, a, b
    return None


def model_col(system: str, table: str, col: str) -> tuple[dict, str] | None:
    hit = model_class(system, table)
    if not hit:
        return None
    p, a, b = hit
    ls = lines_of(p)
    for j in range(a, b):
        if re.match(rf"^\s+{re.escape(col)}\s*[:=]", ls[j]):
            return E(p, j + 1), ls[j]
    return None


def model_head(system: str, table: str) -> dict | None:
    hit = model_class(system, table)
    if not hit:
        return None
    p, a, b = hit
    return E(p, a + 1, b)


def seed_major(system: str, major: str) -> dict | None:
    base = ROOT / f"plant/{system}/backend/{system}"
    pat = re.compile(rf"[\"']{major}[\"']\s*,\s*[\"']")
    for p in sorted(base.rglob("*.py")):
        if "__pycache__" in p.parts or "seed" not in p.parts:
            continue
        for i, l in enumerate(lines_of(p)):
            if pat.search(l):
                return E(p, i + 1)
    return None
