"""`plantkb map-skeleton`: 짝 표 `sources/kb-map.toml`의 뼈대를 만든다(기록 요소를 기법 수가 많은 순으로 나열)."""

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
# 줄 위의 주석은 기록 요소 설명 첫 줄과, 그 요소로 탐지하는 기법 수다(기법 수가 많은 것부터).
# 관계에 있는 기록 요소가 이 표에 없으면 build가 실패한다. 그때는 `plantkb map-skeleton --force`로 새 요소만 보태 다시 만든다.
"""


def render(components: list[dict], old: dict[str, dict] | None = None) -> str:
    old = old or {}
    out = [HEAD]
    for c in sorted(components, key=lambda c: (-c["techniques"], c["id"])):
        first = (c.get("description") or "").strip().split("\n")[0][:160]
        prev = old.get(c["id"], {})
        out.append(f"\n# {first}  (기법 {c['techniques']}개)\n[[component]]\nid = {_q(c['id'])}\nname = {_q(c['name'])}\n"
                   f"record = {_q(prev.get('record', ''))}\nnote = {_q(prev.get('note', ''))}\n")
    return "".join(out)


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def make_skeleton(target: Path, force: bool, log=print) -> int:
    """임시 폴더에 build(짝 표 없이)를 돌려 기록 요소 목록을 얻고 뼈대를 쓴다. 이미 있으면 --force일 때만, 적힌 값은 지키며 다시 쓴다."""
    import json
    import tomllib
    from .build import build_pack
    old: dict[str, dict] = {}
    if target.exists():
        if not force:
            log(f"이미 있다: {target.name} (--force를 주면 새 기록 요소만 보태 다시 쓴다. 적어 둔 record·note는 지킨다)")
            return 1
        with open(target, "rb") as f:
            old = {r["id"]: r for r in tomllib.load(f).get("component", [])}
    with tempfile.TemporaryDirectory() as td:
        build_pack(out_dir=Path(td), log=lambda *_: None, map_path=None)
        comps = json.loads((Path(td) / "components.json").read_text(encoding="utf-8"))
    target.write_text(render(comps, old), encoding="utf-8")
    log(f"{target.name}: 기록 요소 {len(comps)}개")
    return 0
