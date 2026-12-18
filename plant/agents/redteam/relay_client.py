"""허브 모델 중계 도구: 허브가 파일로 내놓은 모델 요청을 읽고, 답을 파일로 돌려준다. 표준 라이브러리만 쓴다.

    python relay_client.py wait   --root 뿌리 [--dir 폴더] [--max-wait 900] [--full]
    python relay_client.py answer --root 뿌리 --dir 폴더 --turn N --file 답.json

뿌리 폴더에는 `CURRENT`(지금 조사 폴더 이름), 조사 폴더마다 `req-NNN.json`(요청)·`resp-NNN.json`(답)·`done.json`(조사 끝), 모두 끝나면 `STOP`이 생긴다.

wait
  `--dir`이 없으면 `CURRENT`가 가리키는 폴더 가운데 아직 끝나지 않은 것이 나타날 때까지 기다린 뒤, 그 폴더에서 아직 답하지 않은 가장 이른 요청을 기다린다.
  요청을 찾으면 첫 줄에 `폴더: D`, 다음 줄에 `차례: N`을 찍고 내용을 보인다. 이 폴더에서 처음 보는 차례(바로 앞 차례를 이 도구로 본 적이 없음)거나
  `--full`이면 지침·대화 기록·도구 목록 전부를, 아니면 바로 앞 차례 요청에 없던 대화 항목과 바뀐 것만 보인다. 종료 코드:
  0 요청 있음 · 10 이 조사는 끝남 · 11 모두 끝남(STOP) · 12 기다림 시간 초과.
answer
  답 파일 `{"text": "생각·설명(선택)", "calls": [{"name": "도구 이름", "args": {...}}]}`을 그 차례의 도구 목록·force·필수 칸으로 검사한다.
  틀리면 까닭을 찍고 종료 코드 2(보내지 않음). 맞으면 `resp-NNN.json`을 쓰고 "보냈습니다"를 찍는다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

POLL = 0.5
REQ = re.compile(r"^req-(\d{3,})\.json$")
SHOWN = ".shown"  # 이 도구가 보여 준 차례 번호(한 줄에 하나)
EXIT_ENDED, EXIT_STOP, EXIT_TIMEOUT, EXIT_BAD = 10, 11, 12, 2


def out(text: str = "") -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def load(path: Path) -> dict:
    for i in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if i == 4:
                raise
            time.sleep(0.2)
    raise RuntimeError("unreachable")


def write_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def turns(d: Path) -> list[int]:
    return sorted(int(m.group(1)) for p in d.iterdir() if (m := REQ.match(p.name))) if d.is_dir() else []


def resp_path(d: Path, n: int) -> Path:
    return d / f"resp-{n:03d}.json"


def req_path(d: Path, n: int) -> Path:
    return d / f"req-{n:03d}.json"


def pending(d: Path) -> int | None:
    return next((n for n in turns(d) if not resp_path(d, n).exists()), None)


def current(root: Path) -> Path | None:
    try:
        name = (root / "CURRENT").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    d = root / name
    return d if d.is_dir() and not (d / "done.json").exists() else None


def shown(d: Path) -> set[int]:
    try:
        return {int(x) for x in (d / SHOWN).read_text(encoding="utf-8").split() if x.isdecimal()}
    except OSError:
        return set()


def mark_shown(d: Path, n: int) -> None:
    with (d / SHOWN).open("a", encoding="utf-8") as f:
        f.write(f"{n}\n")


# ---------------------------------------------------------------- 보이기


def jtext(v) -> str:
    return json.dumps(v, ensure_ascii=False, indent=1)


def show_entry(i: int, h: dict) -> None:
    role = h.get("role")
    if role == "user":
        out(f"--- [{i}] 사용자 글 ---")
        out(str(h.get("text") or ""))
    elif role == "model":
        out(f"--- [{i}] 앞에서 낸 답(모델) ---")
        if h.get("text"):
            out(str(h["text"]))
        for c in h.get("calls") or []:
            out(f"호출 {c.get('name')} (id {c.get('id')}): {json.dumps(c.get('args'), ensure_ascii=False)}")
    elif role == "tool":
        out(f"--- [{i}] 도구 결과: {h.get('name')} (id {h.get('id')}) ---")
        out(str(h.get("text") or ""))
    else:
        out(f"--- [{i}] {role} ---")
        out(jtext(h))
    out()


def show_tools(tools: list[dict]) -> None:
    out(f"=== 도구 {len(tools)}개 ===")
    for t in tools:
        out(f"* {t.get('name')}: {t.get('description')}")
        out("  매개변수: " + json.dumps(t.get("parameters"), ensure_ascii=False))
    out()


def show_force(req: dict) -> None:
    f = req.get("force")
    out(f"=== force: {', '.join(f)} 가운데 하나를 반드시 불러야 합니다 ===" if f else "=== force: 없음(도구를 고르거나 conclude로 결론) ===")
    out(f"max_tokens: {req.get('max_tokens')}")


def key(h: dict) -> str:
    return json.dumps(h, ensure_ascii=False, sort_keys=True)


def show(d: Path, n: int, full: bool) -> None:
    req = load(req_path(d, n))
    prev = load(req_path(d, n - 1)) if n > 1 and req_path(d, n - 1).exists() else None
    if prev is not None and not full and (n - 1) not in shown(d):
        full = True
    out(f"폴더: {d.name}")
    out(f"차례: {n}")
    out()
    hist = req.get("history") or []
    if full or prev is None:
        out("=== 지침(system) ===")
        out(str(req.get("system") or ""))
        out()
        out(f"=== 대화 기록 {len(hist)}개 ===")
        for i, h in enumerate(hist):
            show_entry(i, h)
        show_tools(req.get("tools") or [])
    else:
        out("=== 지침(system) ===" if req.get("system") != prev.get("system") else "지침 같음")
        if req.get("system") != prev.get("system"):
            out(str(req.get("system") or ""))
            out()
        before = {key(h) for h in prev.get("history") or []}
        new = [(i, h) for i, h in enumerate(hist) if key(h) not in before]
        out(f"=== 앞 차례에 없던 대화 항목 {len(new)}개(전체 {len(hist)}개) ===")
        for i, h in new:
            show_entry(i, h)
        if req.get("tools") != prev.get("tools"):
            show_tools(req.get("tools") or [])
        else:
            out("도구 같음")
    show_force(req)
    out()
    out(f"답: python relay_client.py answer --root <뿌리> --dir {d.name} --turn {n} --file <답.json>")
    mark_shown(d, n)


def cmd_wait(root: Path, dir_name: str | None, max_wait: float, full: bool) -> int:
    deadline = time.monotonic() + max_wait
    d = root / dir_name if dir_name else None
    while True:
        if d is None:
            d = current(root)
        if d is not None:
            n = pending(d)
            if n is not None:
                show(d, n, full)
                return 0
            if (d / "done.json").exists():
                out(f"폴더: {d.name}")
                out("이 조사는 끝났습니다")
                return EXIT_ENDED
        if (root / "STOP").exists():
            out("모두 끝났습니다(STOP)")
            return EXIT_STOP
        if time.monotonic() > deadline:
            out(f"{max_wait:.0f}초 동안 새 요청이 없었습니다")
            return EXIT_TIMEOUT
        time.sleep(POLL)


# ---------------------------------------------------------------- 답 검사


def check(req: dict, resp) -> list[str]:
    probs = []
    if not isinstance(resp, dict):
        return ['답은 {"text": ..., "calls": [...]} 꼴의 JSON 객체입니다']
    extra = set(resp) - {"text", "calls"}
    if extra:
        probs.append(f"모르는 칸: {', '.join(sorted(extra))} (text·calls만)")
    if not isinstance(resp.get("text", ""), str):
        probs.append("text는 글이어야 합니다")
    calls = resp.get("calls", [])
    if not isinstance(calls, list):
        return probs + ["calls는 목록이어야 합니다"]
    tools = {t.get("name"): t for t in req.get("tools") or []}
    force = req.get("force") or []
    if force and not calls:
        probs.append(f"force가 있어 {', '.join(force)} 가운데 하나를 불러야 합니다")
    for i, c in enumerate(calls):
        if not isinstance(c, dict) or set(c) - {"name", "args"}:
            probs.append(f"calls[{i}]: {{\"name\", \"args\"}} 꼴이어야 합니다")
            continue
        name, args = c.get("name"), c.get("args", {})
        if name not in tools:
            probs.append(f"calls[{i}]: 도구 목록에 없는 이름 {name!r}")
            continue
        if force and name not in force:
            probs.append(f"calls[{i}]: force({', '.join(force)})에 없는 도구 {name}")
        if not isinstance(args, dict):
            probs.append(f"calls[{i}] {name}: args는 객체여야 합니다")
            continue
        need = (tools[name].get("parameters") or {}).get("required") or []
        miss = [k for k in need if k not in args]
        if miss:
            probs.append(f"calls[{i}] {name}: 필수 칸이 없습니다: {', '.join(miss)}")
    return probs


def cmd_answer(root: Path, dir_name: str, n: int, file: Path) -> int:
    d = root / dir_name
    if not req_path(d, n).exists():
        out(f"{dir_name}에 차례 {n}의 요청이 없습니다")
        return EXIT_BAD
    if (d / "done.json").exists():
        out("이 조사는 끝났습니다")
        return EXIT_ENDED
    if resp_path(d, n).exists():
        out(f"차례 {n}에는 이미 답했습니다")
        return EXIT_BAD
    try:
        resp = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        out(f"답 파일을 JSON으로 읽지 못했습니다: {e}")
        return EXIT_BAD
    probs = check(load(req_path(d, n)), resp)
    if probs:
        out("보내지 않았습니다:")
        for p in probs:
            out(f"- {p}")
        return EXIT_BAD
    write_atomic(resp_path(d, n), {"text": resp.get("text", ""), "calls": [{"name": c["name"], "args": c.get("args", {})} for c in resp.get("calls", [])]})
    out(f"보냈습니다(폴더 {dir_name}, 차례 {n}, 호출 {len(resp.get('calls', []))}개)")
    return 0


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="relay_client.py", description="허브 모델 중계 도구")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wait", help="다음 요청을 기다려 보인다")
    w.add_argument("--root", required=True)
    w.add_argument("--dir", default=None)
    w.add_argument("--max-wait", type=float, default=900.0, dest="max_wait")
    w.add_argument("--full", action="store_true", help="앞 차례와 견주지 않고 모두 보인다")
    a = sub.add_parser("answer", help="답을 검사하고 보낸다")
    a.add_argument("--root", required=True)
    a.add_argument("--dir", required=True)
    a.add_argument("--turn", type=int, required=True)
    a.add_argument("--file", required=True)
    x = p.parse_args(argv)
    root = Path(x.root)
    if x.cmd == "wait":
        return cmd_wait(root, x.dir, x.max_wait, x.full)
    return cmd_answer(root, x.dir, x.turn, Path(x.file))


if __name__ == "__main__":
    raise SystemExit(main())
