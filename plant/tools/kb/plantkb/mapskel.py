"""`plantkb map-skeleton`: 짝 표 `sources/kb-map.toml`의 뼈대를 만든다(기록 요소를 기법 수가 많은 순으로 나열).

다시 만들 때(`--force`) 지키는 것: 적어 둔 `[[component]]`의 record·method·note, 첫 `[[component]]` 앞의 머리 주석, `[[pair]]` 구역 전부(파일 끝에 다시 쓴다)."""

from __future__ import annotations

import tempfile
from pathlib import Path

HEAD = """# 기록 요소 ↔ 우리 기록 종류 짝 표. 사람이 손으로 채운다. `plantkb build`가 검사해서 kb-pack/map.json에 싣는다.
#
# 칸의 뜻
#   id      ATT&CK 기록 요소 번호(DC…). 바꾸지 않는다.
#   name    기록 요소 이름(참고용).
#   record  이 기록 요소를 우리가 보려면 어느 기록을 봐야 하나. 아래 일곱 값 가운데 하나.
#             로그 · 변경 · 프로세스 · 로그인 · 통신 · 반출   우리 기록 여섯 종류
#             없음                                          우리 기록으로는 볼 수 없다
#           빈 글("")이면 아직 안 정한 것이다(map.json에는 "미정"으로 실리고 manifest.graph.unmapped에 수가 적힌다).
#   note    그 기록으로 어디까지 보이는지 한 문장(선택).
#
# (기법, 기록 요소) 짝 `[[pair]]`(선택): technique(T…)·component(DC…)·record·note. 그 기법에서만 [[component]]의 짝보다 앞선다.
#   그 기법 → 그 기록 요소의 탐지 관계가 ATT&CK에 직접 있어야 한다(build가 검사한다). 하위 기법이 물려받을 때는 상위 기법 번호의 짝을 쓴다.
#
# 수집 방법 조건 `method`(선택, [[component]]와 [[pair]] 어디에나): 그 기록 종류 가운데 이 수집 방법으로 모을 때만 이 요소를 담는다.
#   값은 수집기가 그 기록 종류에 쓰는 방법 낱말이다(plantkb/build.py의 METHODS). record가 없음·빈 글이면 쓸 수 없다.
#
# 줄 위의 주석은 기록 요소 설명 첫 줄과, 그 요소로 탐지하는 기법 수다(기법 수가 많은 것부터).
# 관계에 있는 기록 요소가 이 표에 없으면 build가 실패한다. 그때는 `plantkb map-skeleton --force`로 새 요소만 보태 다시 만든다.
"""


PAIR_SECTION = "\n# ---------------------------------------------------------------- (기법, 기록 요소) 짝\n"


def render(components: list[dict], old: dict[str, dict] | None = None, pairs: list[dict] | None = None, head: str | None = None) -> str:
    old = old or {}
    out = [head or HEAD]
    for c in sorted(components, key=lambda c: (-c["techniques"], c["id"])):
        first = (c.get("description") or "").strip().split("\n")[0][:160]
        prev = old.get(c["id"], {})
        out.append(f"\n# {first}  (기법 {c['techniques']}개)\n[[component]]\nid = {_q(c['id'])}\nname = {_q(c['name'])}\n"
                   f"record = {_q(prev.get('record', ''))}\n{_method(prev)}note = {_q(prev.get('note', ''))}\n")
    if pairs:
        out.append(PAIR_SECTION)
        for p in pairs:
            out.append(f"\n[[pair]]\ntechnique = {_q(p.get('technique', ''))}\ncomponent = {_q(p.get('component', ''))}\n"
                       f"record = {_q(p.get('record', ''))}\n{_method(p)}note = {_q(p.get('note', ''))}\n")
    return "".join(out)


def old_head(text: str) -> str | None:
    """첫 `[[component]]` 앞의 머리 주석(그 요소의 설명 주석 줄은 뺀다). 찾지 못하면 None."""
    lines = text.splitlines(keepends=True)
    first = next((i for i, ln in enumerate(lines) if ln.strip() == "[[component]]"), None)
    if first is None:
        return None
    cut = first
    while cut > 0 and lines[cut - 1].startswith("#"):  # 그 요소의 설명 주석
        cut -= 1
    while cut > 0 and not lines[cut - 1].strip():  # 그 앞의 빈 줄
        cut -= 1
    head = "".join(lines[:cut])
    return head if head.strip() else None


def _method(row: dict) -> str:
    """적어 둔 `method` 줄(없으면 빈 글이라 칸이 생기기 전과 같은 줄)."""
    return f"method = {_q(row['method'])}\n" if isinstance(row.get("method"), str) else ""


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def make_skeleton(target: Path, force: bool, log=print) -> int:
    """임시 폴더에 build(짝 표 없이)를 돌려 기록 요소 목록을 얻고 뼈대를 쓴다. 이미 있으면 --force일 때만, 적힌 값은 지키며 다시 쓴다."""
    import json
    import tomllib
    from .build import build_pack
    old: dict[str, dict] = {}
    pairs: list[dict] = []
    head = None
    if target.exists():
        if not force:
            log(f"이미 있다: {target.name} (--force를 주면 새 기록 요소만 보태 다시 쓴다. 적어 둔 record·method·note와 [[pair]]는 지킨다)")
            return 1
        with open(target, "rb") as f:
            data = tomllib.load(f)
        old = {r["id"]: r for r in data.get("component", [])}
        pairs = data.get("pair", [])
        head = old_head(target.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as td:
        build_pack(out_dir=Path(td), log=lambda *_: None, map_path=None)
        comps = json.loads((Path(td) / "components.json").read_text(encoding="utf-8"))
    target.write_text(render(comps, old, pairs, head), encoding="utf-8")
    log(f"{target.name}: 기록 요소 {len(comps)}개" + (f", (기법, 기록 요소) 짝 {len(pairs)}개는 그대로" if pairs else ""))
    return 0
