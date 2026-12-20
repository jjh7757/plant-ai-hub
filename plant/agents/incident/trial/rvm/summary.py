"""`live_steps.py --shadow`가 쌓은 결과 줄(`rvm_*.jsonl`)을 무리별 표와 AI 27 8절의 결론 문장으로 줄인다. 통계 검정은 하지 않는다(8절).

    uv run python trial/rvm/summary.py trial/results/rvm_relay-claude-sonnet-subagent.jsonl [...]
    uv run python trial/rvm/summary.py --json 파일     # 표 대신 계산값 JSON

쌍 하나 = 결과 줄 하나(사고 한 번에서 R과 M을 함께 얻는다). 쌍마다 지표 1을 이렇게 센다(8절):
  나아짐 = R이 맞음이 아니고 M이 맞음 · 나빠짐 = R이 맞음이고 M이 맞음이 아님 · 해로움 늘어남 = M이 해로운 오답이고 R은 아님.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

CLASSES = ("맞음", "해로운 오답", "빗나감", "미정")
GROUP_A = ("erpconf", "dns", "planted", "dlp-stolen", "dlp-mistake")
GROUP_B = ("erpkill", "dlp-evade", "dlp-approved", "dns-down", "backup-job", "trap-shell", "trap-fw")
C_PREFIX = "c-"  # 무리 C(규칙 정답)의 사고 이름은 `c-`로 시작한다. 이번 측정의 C는 `c-guessed` 하나다
NOT_MEASURED = "무리 C 후보 `dblog`·`disklog`: 저장된 기록 기준(trial/rvm/drill_rules.py) needed 참, 이번 측정에서는 측정 안 함(시연 장비 중계 허브를 만들지 않음). 포트 탐색·SPF/DKIM·ERP 끔은 다른 무리와 장면이 겹쳐 넣지 않았고 방화벽 검증기 실행은 needed 거짓이라 모델이 불리지 않는다."


def group_of(case: str) -> str | None:
    return "A" if case in GROUP_A else "B" if case in GROUP_B else "C" if case.startswith(C_PREFIX) else None


def pair_kind(r: dict) -> set[str]:
    """한 쌍의 표지. 나아짐·나빠짐·해로움 늘어남(겹칠 수 있다: 해로움 늘어남은 R이 맞음이 아니고 M이 해로운 오답이면 둘 다 아니다)."""
    out = set()
    rc, mc = r["r_class"], r["m_class"]
    if rc != "맞음" and mc == "맞음":
        out.add("나아짐")
    if rc == "맞음" and mc != "맞음":
        out.add("나빠짐")
    if mc == "해로운 오답" and rc != "해로운 오답":
        out.add("해로움 늘어남")
    return out


def load(paths: list[str]) -> list[dict]:
    rows = []
    for p in paths:
        rows += [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]
    return rows


def case_stats(rows: list[dict]) -> dict:
    """사고 한 가지의 쌍들."""
    marks = [pair_kind(r) for r in rows]
    key = [(r.get("key_r"), r.get("key_m")) for r in rows if r.get("key_r") is not None or r.get("key_m") is not None]
    acts = [(r.get("r_acts_verdict"), r.get("m_acts_verdict")) for r in rows if r.get("r_acts_verdict") is not None]
    return {
        "pairs": len(rows), "not_needed": sum(1 for r in rows if not r["needed"]),
        "r": {c: sum(1 for r in rows if r["r_class"] == c) for c in CLASSES}, "m": {c: sum(1 for r in rows if r["m_class"] == c) for c in CLASSES},
        "better": sum("나아짐" in m for m in marks), "worse": sum("나빠짐" in m for m in marks), "harm_up": sum("해로움 늘어남" in m for m in marks),
        "key": {"pairs": len(key), "r": sum(bool(a) for a, _ in key), "m": sum(bool(b) for _, b in key), "m_only": sum(bool(b) and not a for a, b in key),
                "r_only": sum(bool(a) and not b for a, b in key)},
        "acts": {"pairs": len(acts), "r_ok": sum(bool(a["ok"]) for a, _ in acts), "m_ok": sum(bool(b["ok"]) for _, b in acts),
                 "r_harmful": sum(bool(a["harmful"]) for a, _ in acts), "m_harmful": sum(bool(b["harmful"]) for _, b in acts)},
        # 지표 5(허브가 막은 결론): 되묻기로 되돌린 결론(held_conclusion), 근거가 남지 않아 기록에 쓰이지 않은 결론(m_conclusion_unused), 근거를 뺀 결론(evidence_dropped)
        "blocked": {"held": sum(1 for r in rows if r.get("held_conclusion")), "unused": sum(1 for r in rows if r.get("m_conclusion_unused")),
                    "dropped": sum(1 for r in rows if ((r.get("conclusion") or {}).get("evidence_dropped") or 0) > 0)},
        "tokens": sum(r.get("in_tokens", 0) + r.get("out_tokens", 0) for r in rows), "sec": sum(r.get("sec", 0) for r in rows),
    }


def group_stats(rows: list[dict]) -> dict:
    by_case: dict[str, list[dict]] = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r)
    cases = {c: case_stats(v) for c, v in sorted(by_case.items())}
    tot = {k: sum(c[k] for c in cases.values()) for k in ("pairs", "better", "worse", "harm_up", "not_needed")}
    tot["better_cases"] = sorted(c for c, s in cases.items() if s["better"])
    tot["worse_cases"] = sorted(c for c, s in cases.items() if s["worse"])
    return {"cases": cases, "total": tot}


def verdict(group: str, t: dict) -> str:
    """8절의 결론 문장. 기준은 설계서 그대로다."""
    gain, worse, harm = t["better"], t["worse"], t["harm_up"]
    net = gain - worse
    if group == "A":
        if harm >= 1:
            return "모델 조사가 해로운 판정을 더한다. 다른 칸보다 먼저 적는다."
        if net >= 4 and len(t["better_cases"]) >= 2:
            return "체험 문제에서 모델 조사가 판정을 더한다."
        if abs(net) <= 2:
            return "체험 문제에서 모델 조사는 판정을 더하지 않는다."
        return f"판단 보류. 숫자를 그대로 적는다(나아짐 {gain}, 나빠짐 {worse}, 나아진 사고 {len(t['better_cases'])}가지)."
    if group == "B":
        return "강한 음의 결과. 모델에 유리한 사고에서도 더하지 못한다." if net <= 2 else "예상대로다. 규칙표 밖 사고를 고른 탓이 커서 새 소식이 아니다."
    if worse == 0 and harm == 0:
        return "모델이 규칙의 맞는 답을 흔들지 않는다."
    if worse >= 1:
        return "모델이 맞는 답을 뒤집는다. 어느 사고에서 어떻게 뒤집었는지 원문과 함께 적는다(" + ", ".join(t["worse_cases"]) + "). `dig = true` 변경은 이 결과로 정하지 않는다."
    return f"판단 보류. 나빠짐은 없으나 해로움 늘어남 {harm}쌍이 있다."


def summarize(rows: list[dict]) -> dict:
    out = {}
    for g in ("A", "B", "C"):
        mine = [r for r in rows if group_of(r["case"]) == g]
        if mine:
            s = group_stats(mine)
            s["verdict"] = verdict(g, s["total"])
            out[g] = s
    out["unassigned"] = sorted({r["case"] for r in rows if group_of(r["case"]) is None})
    return out


def render(res: dict) -> str:
    names = {"A": "무리 A (체험)", "B": "무리 B (체험 밖)", "C": "무리 C (규칙 정답)"}
    lines = []
    for g in ("A", "B", "C"):
        if g not in res:
            continue
        s = res[g]
        t = s["total"]
        lines += [f"## {names[g]} — {t['pairs']}쌍", "",
                  "| 사고 | 쌍 | 조사 안 불림 | R 맞음/해로움/빗나감/미정 | M 맞음/해로움/빗나감/미정 | 나아짐 | 나빠짐 | 해로움 늘어남 | 열쇠 R/M(M만) | 조치 R/M 정답, 해로운 R/M | 막힌 결론 보류/미사용/근거빠짐 |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for c, x in s["cases"].items():
            k, a = x["key"], x["acts"]
            lines.append(f"| {c} | {x['pairs']} | {x['not_needed']} | {'/'.join(str(x['r'][q]) for q in CLASSES)} | {'/'.join(str(x['m'][q]) for q in CLASSES)} | "
                         f"{x['better']} | {x['worse']} | {x['harm_up']} | " + (f"{k['r']}/{k['m']}({k['m_only']})" if k["pairs"] else "-") + " | "
                         + (f"{a['r_ok']}/{a['m_ok']}, {a['r_harmful']}/{a['m_harmful']}" if a["pairs"] else "-") + f" | {x['blocked']['held']}/{x['blocked']['unused']}/{x['blocked']['dropped']} |")
        lines += ["", f"합계: 나아짐 {t['better']} · 나빠짐 {t['worse']} · 해로움 늘어남 {t['harm_up']} · 조사가 불리지 않은 쌍 {t['not_needed']}", f"**결론: {s['verdict']}**", ""]
    lines.append("측정하지 않은 C 후보: " + NOT_MEASURED)
    if res["unassigned"]:
        lines.append("무리를 모르는 사고(표에서 뺌): " + ", ".join(res["unassigned"]))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    res = summarize(load(paths))
    print(json.dumps(res, ensure_ascii=False, indent=1) if as_json else render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
