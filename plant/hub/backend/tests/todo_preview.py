"""경보 조사 기록 한 건에서 허브가 화면에 보일 조치(`acts`)를 뽑아 JSON으로 낸다(AI 27 5절 지표 3). 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.

    cd plant/hub/backend; uv run python tests/todo_preview.py --db 허브.db --inv-seq N [--sections 파일.json] [--refs 파일.json] [--no-turns]

허브가 상세 화면 자료를 만들 때(`hub/modules/op/screen_api.py investigation_view`) `op.todo.build`에 넘기는 것과 똑같이 만든다:

    todo.build(shown, alerts, evidence + turn_items)
      shown      = 기록 구역을 가명 토큰 되돌리기(`reveal_sections`)한 것
      alerts     = 그 조사 건에 묶인 경보(`alert_json`)
      evidence   = 기록의 근거 ref 목록 → 보관한 조사 자료(`evidence_rows`)
      turn_items = 단계별 조사에서 모델이 고른 조회가 돌려준 기록(`turns_view`의 ref들, 같은 방식)

- `--sections`·`--refs`를 안 주면 DB에 저장된 기록(`op_investigation.body`·`refs`)을 쓴다. 주면 그것으로 갈아 끼운다(규칙만 쓴 기록 R을 같은 함수로 견주려는 용도).
- `--no-turns`는 단계별 조사 자료를 더하지 않는다(모델 조사가 없었던 기록 R).
- 모델을 부르지 않는다. DB는 읽기만 한다. 조사 건의 자료 보관 기한(24시간)이 지났으면 근거가 빠져 `acts`도 줄 수 있다. 출력은 `{"acts": [{kind, target, name, topic}], "keys": [...], "missing_items": n}`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from plant_common.db import Database  # noqa: E402

from hub.modules.bf.screen_api import evidence_rows  # noqa: E402
from hub.modules.bf.services import reveal_sections  # noqa: E402
from hub.modules.lg.investigate import turns_view  # noqa: E402
from hub.modules.op import investigate as inv  # noqa: E402
from hub.modules.op import todo  # noqa: E402
from hub.modules.op.models import OpInvestigation  # noqa: E402
from hub.modules.op.screen_api import _json, alert_json  # noqa: E402


def preview(session, inv_seq: int, sections: list | None = None, refs: list[str] | None = None, turns: bool = True) -> dict:
    v = session.get(OpInvestigation, inv_seq)
    if v is None:
        raise SystemExit(f"조사 기록 {inv_seq}번이 없습니다.")
    scope = inv.scope_of(v)
    sections = _json(v.body) or [] if sections is None else sections
    refs = _json(v.refs) or [] if refs is None else refs
    shown = reveal_sections(session, scope, sections)[0]
    alerts = [alert_json(x) for x in inv.alerts_of(session, inv_seq)]
    evidence = evidence_rows(session, refs, scope)
    seen = list(dict.fromkeys(ref for t in (turns_view(session, scope) if turns else []) for c in t["calls"] for ref in c["refs"]))
    items = evidence + evidence_rows(session, seen, scope)
    out = todo.build(shown, alerts, items)
    acts = [{**a, "topic": t["key"]} for t in out for a in t["acts"]]
    return {"acts": acts, "keys": [t["key"] for t in out], "missing_items": sum(1 for e in items if not e.get("available"))}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", required=True, help="허브 SQLite 파일")
    p.add_argument("--inv-seq", type=int, required=True)
    p.add_argument("--sections", help="기록 구역 JSON 파일(목록이거나 `{\"sections\": [...]}`)")
    p.add_argument("--refs", help="근거 ref 목록 JSON 파일(목록이거나 `{\"evidence\": [...]}`)")
    p.add_argument("--no-turns", action="store_true")
    a = p.parse_args(argv)
    sections = refs = None
    if a.sections:
        raw = json.loads(Path(a.sections).read_text(encoding="utf-8"))
        sections = raw["sections"] if isinstance(raw, dict) else raw
    if a.refs:
        raw = json.loads(Path(a.refs).read_text(encoding="utf-8"))
        refs = raw["evidence"] if isinstance(raw, dict) else raw
    from hub.config import load_settings
    from hub.system import build_system

    database = Database(f"sqlite:///{Path(a.db).resolve().as_posix()}")
    build_system(load_settings(), database)  # 코드표·가명 토큰 되돌리기가 쓰는 시스템 설정(허브 `cli`와 같은 순서). 암호 열쇠는 환경 변수(`HUB_ENC_KEY`)에서 온다
    try:
        with database.session() as s:
            res = preview(s, a.inv_seq, sections, refs, turns=not a.no_turns)
    finally:
        database.dispose()
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
