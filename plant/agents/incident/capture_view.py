"""조사 기록 한 건의 상세 화면(H15) 자료를 파일로 뽑는다. 시연 서버에 옮겨 싣는 용도다(AI 02 9절 "옮겨 실은 기록").

    uv run --directory plant/hub/backend --env-file <허브 env> python ../../agents/incident/capture_view.py <inv_seq> <case> <out.json> [note] [어디서 벌인 것]

- 허브의 가상 환경에서 돈다. 화면 API `GET /api/v1/op/investigations/{seq}`와 같은 함수로 같은 모양을 만든다.
- 조사가 끝난 직후에 뽑는다. 자료 보관함(`tl_item`)과 가명 토큰은 기한이 지나면 지워져 근거 자료가 비기 때문이다.
- 가명 토큰은 화면처럼 사람에게 보이는 값으로 되돌린 것이다. 실습망의 계정·주소는 모두 꾸민 것이다.
- 싣는 쪽: `hub demo load-investigations`(파일 모양 `{"meta": {...}, "view": {...}}`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

WHERE = "실습망(plant/netlab)에서 실제로 벌인 사고를"
SOURCE = "{where} {model}(으)로 조사한 기록"


def main() -> int:
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    inv_seq, case, out = int(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    note = sys.argv[4] if len(sys.argv) > 4 else ""
    where = sys.argv[5] if len(sys.argv) > 5 else WHERE

    from hub.config import load_settings
    from hub.main import discover
    from hub.modules.bf.screen_api import evidence_rows
    from hub.modules.bf.services import reveal_sections
    from hub.modules.lg.investigate import turns_view
    from hub.modules.op import investigate as inv
    from hub.modules.op.models import OpInvestigation
    from hub.modules.op.screen_api import _json, alert_json, inv_json
    from hub.system import build_system
    from plant_common import clock

    cfg = build_system(load_settings())
    discover()
    with cfg.database.session() as s:
        v = s.get(OpInvestigation, inv_seq)
        if v is None or v.status != inv.DONE:
            raise SystemExit(f"조사 기록 {inv_seq}이 없거나 끝나지 않았습니다.")
        scope = inv.scope_of(v)
        sections = _json(v.body) or []
        turns = turns_view(s, scope)
        seen = list(dict.fromkeys(ref for t in turns for c in t["calls"] for ref in c["refs"]))
        view = {**inv_json(s, v), "sections": sections, "shown": reveal_sections(s, scope, sections)[0], "model_note": v.model_note,
                "recipients": _json(v.recipients) or [], "alerts": [alert_json(a) for a in inv.alerts_of(s, inv_seq)],
                "evidence": evidence_rows(s, _json(v.refs) or [], scope),
                "turns": reveal_sections(s, scope, turns)[0], "turn_items": evidence_rows(s, seen, scope)}
        model = next((t["model"] for t in turns if t.get("model")), None) or "모델 없이 규칙 판정"
        meta = {"case": case, "captured_at": clock.now().isoformat(timespec="seconds"), "source": SOURCE.format(where=where, model=model), "note": note}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "view": view}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"뽑음 {out.name}: 차례 {len(turns)} · 근거 {len(view['evidence'])} · 본 기록 {len(view['turn_items'])} · 경보 {len(view['alerts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
