"""문서 등록 도구: 파일 → SHA-256 과 글 조각 해시를 registry.toml 에 올린다. 원문은 남기지 않는다.

    uv run --with pypdf python register.py add 도면.pdf --id GP-HRSG-0412 --grade 대외비 --title "배치도 RevC"
    uv run --with pypdf python register.py check 의심파일.docx      # 어느 등록 문서와 얼마나 겹치나
    python register.py list | remove GP-HRSG-0412
    uv run --with pypdf python register.py demo                      # 시험·재현용 데모 문서(fixtures.py)를 처음부터 다시 등록

같은 번호를 다시 올리면 판본이 늘어난다(해시를 더하고 조각을 합친다). PDF 의 글을 읽으려면 pypdf 가 있어야 한다.
검사 서버가 읽는 파일이라 등록·삭제는 메일을 받는 중에도 바로 반영된다(수정 시각을 본다).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from dlpgate.config import GRADES, ConfigError, Registry, load_policy, load_registry  # noqa: E402
from dlpgate.scan import Scanner  # noqa: E402

HEADER = """# 등록한 문서의 지문. 원문은 없다: 파일 SHA-256 과, 글에서 고른 조각의 해시(fp)뿐이다.
# register.py 로만 고친다. 설계: docs/설계/50-AI/07-자료-유출-방지.md 2절
"""


def fingerprint(path: Path, policy_path: Path) -> tuple[str, set[int], int]:
    """(파일 SHA-256, 글 조각 해시 집합, 읽지 못한 까닭 개수)."""
    policy = load_policy(policy_path)
    data = path.read_bytes()
    sc = Scanner(policy, Registry())
    sc.analyze(path.name, data, depth=1, label_check=False)
    return hashlib.sha256(data).hexdigest(), sc.fps, len(sc.unscannable)


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def read_raw(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return list(tomllib.loads(path.read_text(encoding="utf-8")).get("doc", []))


def write_raw(path: Path, docs: list[dict]) -> None:
    out = [HEADER]
    for d in docs:
        out.append("[[doc]]")
        out.append(f"id = {_q(d['id'])}")
        out.append(f"grade = {_q(d['grade'])}")
        out.append(f"title = {_q(d.get('title', ''))}")
        out.append(f"registered = {_q(d.get('registered', ''))}")
        out.append("sha256 = [" + ", ".join(_q(h) for h in sorted(d["sha256"])) + "]")
        fps = sorted(int(x, 16) for chunk in d.get("fp", []) for x in chunk.split())
        out.append(f"chunks = {len(fps)}")
        if fps:
            words = [f"{x:08x}" for x in fps]
            out.append("fp = [")
            out += [f"  {_q(' '.join(words[i:i + 12]))}," for i in range(0, len(words), 12)]
            out.append("]")
        out.append("")
    path.write_text("\n".join(out), encoding="utf-8", newline="\n")


def add(registry: Path, policy: Path, file: Path, doc_id: str, grade: str, title: str = "", today: str | None = None) -> str:
    if grade not in GRADES:
        raise SystemExit(f"등급은 {', '.join(GRADES)} 중 하나")
    sha, fps, unread = fingerprint(file, policy)
    docs = read_raw(registry)
    cur = next((d for d in docs if d["id"] == doc_id), None)
    if cur is None:
        cur = {"id": doc_id, "grade": grade, "title": title, "registered": today or date.today().isoformat(), "sha256": [], "fp": []}
        docs.append(cur)
    cur["grade"] = grade
    if title:
        cur["title"] = title
    cur["sha256"] = sorted(set(cur["sha256"]) | {sha})
    merged = {int(x, 16) for chunk in cur.get("fp", []) for x in chunk.split()} | fps
    words = [f"{x:08x}" for x in sorted(merged)]
    cur["fp"] = [" ".join(words[i:i + 12]) for i in range(0, len(words), 12)]
    write_raw(registry, docs)
    note = f" (글을 읽지 못한 까닭 {unread}건: 글 조각 없이 해시로만 잡힌다)" if unread else ""
    return f"{doc_id} 등록: 해시 {len(cur['sha256'])}개, 글 조각 {len(merged)}개{note}"


def check(registry: Path, policy: Path, file: Path) -> list[str]:
    reg = load_registry(registry)
    pol = load_policy(policy)
    sha, fps, _ = fingerprint(file, policy)
    out = []
    for d in reg.docs:
        n = len(fps & d.fps)
        ratio = n / len(d.fps) if d.fps else 0.0
        same = sha in d.sha256
        if same or n >= pol.fp_min_hits and ratio >= pol.fp_ratio:
            out.append(f"{d.id} [{d.grade}] {'파일이 똑같음' if same else ''}{' ' if same else ''}글 조각 {n}/{len(d.fps)} ({ratio:.0%})")
    return out or ["일치하는 등록 문서 없음"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--registry", type=Path, default=HERE / "registry.toml")
    ap.add_argument("--policy", type=Path, default=HERE / "policy.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("file", type=Path)
    p.add_argument("--id", required=True)
    p.add_argument("--grade", required=True, choices=GRADES)
    p.add_argument("--title", default="")
    p = sub.add_parser("check")
    p.add_argument("file", type=Path)
    sub.add_parser("list")
    p = sub.add_parser("remove")
    p.add_argument("id")
    sub.add_parser("demo")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "add":
            print(add(a.registry, a.policy, a.file, a.id, a.grade, a.title))
        elif a.cmd == "check":
            print("\n".join(check(a.registry, a.policy, a.file)))
        elif a.cmd == "list":
            for d in read_raw(a.registry):
                print(f"{d['id']} [{d['grade']}] 해시 {len(d['sha256'])}개 · 조각 {d.get('chunks', 0)}개 · {d.get('title', '')}")
        elif a.cmd == "remove":
            docs = read_raw(a.registry)
            keep = [d for d in docs if d["id"] != a.id]
            write_raw(a.registry, keep)
            print(f"{a.id} 삭제" if len(keep) < len(docs) else f"{a.id} 없음")
        elif a.cmd == "demo":
            import tempfile

            import fixtures
            a.registry.write_text(HEADER, encoding="utf-8", newline="\n")
            with tempfile.TemporaryDirectory() as tmp:
                for d in fixtures.demo_documents():
                    f = Path(tmp) / d["name"]
                    f.write_bytes(d["data"])
                    print(add(a.registry, a.policy, f, d["id"], d["grade"], d["title"], today="2026-12-14"))
    except ConfigError as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
