"""판정 중계: API를 부르지 않고 판정 요청을 파일로 내놓고, 하위 에이전트가 쓴 답 파일을 모아 judge.py 와 같은 규칙으로 최종 판정을 낸다.

    python trial/judge_relay.py prepare --out <폴더>   # <폴더>/j-NNN.json 을 만들고, 대응표 <폴더>/../judge-map.json 을 폴더 밖에 쓴다
    (판정자가 <폴더>/j-NNN.ans.json 을 스키마대로 쓴다)
    python trial/judge_relay.py collect --out <폴더>   # 답을 검사하고 최종 판정, trial/judge_results/relay-<시각>.jsonl 과 요약 표
    --relay-model 이름   (prepare·collect) 기본이 아닌 중계 모델의 결과 파일(live_steps_relay-<이름>_...)을 판정. 결과는 relay-<이름>-<시각>.jsonl. collect 는 대응표 값을 쓰고 다르게 주면 멈춘다
    --only holdout|dev   (prepare·collect) 시험용 또는 개발용 결과 파일만 판정. 기본은 둘 다
    --arms A1,B0   (prepare·collect) 팔 이름으로 거른다. A1(live_steps --arm A1, 시험용)과 L0·L1·L2(AI 20, live_steps --link)는 여기서 이름을 골라야만 들어간다.
                   기본은 기존 다섯 항목. collect 는 다르게 주면 멈춘다

judge.py 의 load_prompt·build_user·validate·check_quotes·long_quotes·final_verdict·frozen_check 를 그대로 쓴다. 판정자·기준표·시험용 파일은 고치지 않는다.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tomllib
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

sys.path.insert(0, str(HERE.parent))

import judge as J  # noqa: E402
import live_steps as LS  # noqa: E402

SEED = 20261219
# 판정할 결과 파일의 조건. (시험용 여부, kb, hypo, 팔, live_steps --arm, live_steps --link). 파일 이름은 live_steps.result_file 이 만든다(이름 규칙이 어긋나지 않게)
# live_arm 이나 link 가 있는 항목은 --arms 로 이름을 골랐을 때만 판정한다(기본 출력은 그대로)
SPECS = [
    (True, "graph", None, "B0", None, None),
    (True, "off", "mark", "B1", None, None),
    (True, "graph", "mark", "B2", None, None),
    (False, "graph", None, "B0", None, None),
    (False, "graph", "mark", "B2", None, None),
    (True, "graph", None, "A1", "A1", None),
    # AI 20 8.3절. 조건은 L0 = B0, L1 = A1 과 같지만 --link off 로 돌려 파일 이름에 _link-off 가 붙는다(앞선 B0·A1 실측 줄과 섞지 않는다)
    (True, "graph", None, "L0", None, "off"),
    (True, "graph", None, "L1", "A1", "off"),
    (True, "graph", None, "L2", "A1", "reask"),
]


def sources(relay_model: str | None = None, only: str | None = None, arms: list[str] | None = None) -> list[tuple[str, str, bool]]:
    """판정할 결과 파일(trial 기준). (파일, 팔, 시험용 여부). relay_model 이 기본이 아니면 이름에 -<모델> 이 붙는다.
    arms 를 주면 그 이름의 팔만(없는 팔 이름이면 멈춘다), 안 주면 live_arm 이 없는 기존 항목 전부."""
    if only not in (None, "holdout", "dev"):
        raise SystemExit("--only는 holdout 또는 dev 입니다.")
    if arms is not None:
        unknown = [a for a in arms if a not in {s[3] for s in SPECS}]
        if unknown:
            raise SystemExit(f"--arms에 모르는 팔 {unknown}. 가능: {sorted({s[3] for s in SPECS})}")
    out = []
    for hold, kb, hypo, arm, live_arm, link in SPECS:
        if only and hold != (only == "holdout"):
            continue
        if arms is None and (live_arm is not None or link is not None):
            continue
        if arms is not None and arm not in arms:
            continue
        p = LS.result_file(None, False, "off", None, holdout=hold, arm=live_arm, kb=kb, hypo=hypo, relay=True, relay_model=relay_model, link=link)
        out.append((p.relative_to(HERE).as_posix(), arm, hold))
    return out


def case_defs(holdout: bool) -> dict[str, dict]:
    if holdout:
        data = tomllib.loads((J.HOLD / "cases.toml").read_text(encoding="utf-8"))
        return {c["name"]: c for c in data["case"]}
    return J.load_dev_cases()


def base_name(name: str) -> str:
    return name.split(":")[0]  # hold-two-stage:2 -> hold-two-stage


def make_units(relay_model: str | None = None, only: str | None = None, arms: list[str] | None = None) -> list[dict]:
    units = []
    for rel, arm, hold in sources(relay_model, only, arms):
        rows = [json.loads(ln) for ln in (HERE / rel).read_text(encoding="utf-8").splitlines() if ln.strip()]
        defs = case_defs(hold)
        for i, r in enumerate(rows, 1):
            if not r.get("graded") or r.get("trap"):
                continue
            units.append({"file": rel, "arm": arm, "holdout": hold, "line": i, "case": r["case"], "case_def": base_name(r["case"]),
                          "regex_ok": r.get("ok"), "conclusion": r["conclusion"]} | {"_def": defs[base_name(r["case"])]})
    return units


def jid(n: int) -> str:
    return f"j-{n:03d}"


def tag_of(relay_model: str | None) -> str | None:
    """기본 모델이면 None(이름에 안 붙는다), 아니면 모델 이름."""
    return None if relay_model in (None, LS.RELAY_MODEL) else relay_model


def parse_arms(s: str | None) -> list[str] | None:
    return [a.strip() for a in s.split(",") if a.strip()] if s else None


def prepare(out: Path, relay_model: str | None = None, only: str | None = None, arms: list[str] | None = None) -> dict:
    frozen = J.frozen_check()
    system, user_tpl, schema = J.load_prompt()
    relay_model = tag_of(relay_model)
    units = make_units(relay_model, only, arms)
    random.Random(SEED).shuffle(units)
    out.mkdir(parents=True, exist_ok=True)
    mp = {}
    for n, u in enumerate(units, 1):
        user, _ = J.build_user(user_tpl, u["_def"], u["conclusion"])
        (out / f"{jid(n)}.json").write_text(json.dumps({"system": system, "user": user, "schema": schema}, ensure_ascii=False, indent=1), encoding="utf-8")
        mp[jid(n)] = {"arm": u["arm"], "file": u["file"], "line": u["line"], "case": u["case"], "holdout": u["holdout"]}
    map_path = out.parent / "judge-map.json"
    map_path.write_text(json.dumps({"frozen": frozen, "seed": SEED, "relay_model": relay_model, "only": only, "arms": arms, "units": mp},ensure_ascii=False, indent=1), encoding="utf-8")
    by_arm: dict[str, int] = {}
    for u in units:
        k = f"{'시험용' if u['holdout'] else '개발용'} {u['arm']}"
        by_arm[k] = by_arm.get(k, 0) + 1
    J.say(f"단위 {len(units)}개 -> {out}")
    for k, v in sorted(by_arm.items()):
        J.say(f"  {k}: {v}")
    J.say(f"대응표: {map_path}")
    return mp


def collect(out: Path, now: datetime | None = None, results_dir: Path = J.OUT, relay_model: str | None = None, only: str | None = None, arms: list[str] | None = None) -> Path:
    frozen = J.frozen_check()
    _, user_tpl, schema = J.load_prompt()
    meta = json.loads((out.parent / "judge-map.json").read_text(encoding="utf-8"))
    mp = meta["units"]
    # prepare 때의 모델·묶음은 대응표에 있다. 인자를 따로 주면 같아야 한다(다른 단위를 섞어 모으지 않게).
    m_model, m_only = meta.get("relay_model"), meta.get("only")
    if relay_model is not None and tag_of(relay_model) != m_model:
        raise SystemExit(f"--relay-model({relay_model})이 prepare 때({m_model or '기본'})와 다릅니다.")
    if only is not None and only != m_only:
        raise SystemExit(f"--only({only})가 prepare 때({m_only or '둘 다'})와 다릅니다.")
    if arms is not None and arms != meta.get("arms"):
        raise SystemExit(f"--arms({','.join(arms)})가 prepare 때({','.join(meta['arms']) if meta.get('arms') else '전부'})와 다릅니다.")
    cache: dict[str, list[dict]] = {}
    defs = {True: case_defs(True), False: case_defs(False)}
    rows, problems = [], []
    for jn, m in sorted(mp.items()):
        src = cache.setdefault(m["file"], [json.loads(ln) for ln in (HERE / m["file"]).read_text(encoding="utf-8").splitlines() if ln.strip()])
        row = src[m["line"] - 1]
        case = defs[m["holdout"]][base_name(m["case"])]
        rec = {"id": jn, "arm": m["arm"], "set": "시험용" if m["holdout"] else "개발용", "case": m["case"], "source": f"{m['file']}#{m['line']}", "auto_ok": row.get("ok"),
               "status": "ok", "verdict": None, "r": None}
        ans = out / f"{jn}.ans.json"
        if not ans.is_file():
            rec["status"] = "no_answer"
        else:
            try:
                parsed = json.loads(ans.read_text(encoding="utf-8"))
            except ValueError:
                parsed = None
                rec["status"] = "schema"
                problems.append((jn, "JSON 아님"))
            if parsed is not None:
                why = J.validate(parsed, schema)
                if why:
                    rec["status"] = "schema"
                    problems.append((jn, f"스키마 어긋남: {why}"))
                else:
                    _, ctext = J.build_user(user_tpl, case, row["conclusion"])
                    longq = J.long_quotes(parsed)
                    bad = J.check_quotes(parsed, ctext, link_record=case["link_record"])
                    rec["r"] = parsed
                    if longq:
                        rec["long_quotes"] = longq
                        problems.append((jn, f"인용 100자 초과: {longq}"))
                    if bad:
                        rec["status"] = "quote"
                        rec["bad_quotes"] = bad
                        problems.append((jn, f"결론 글에 없는 인용(또는 필요한데 빈 인용): {bad}"))
                    else:
                        rec["verdict"] = J.final_verdict(parsed)
        rows.append(rec)
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"relay{'-' + m_model if m_model else ''}-{(now or datetime.now()).strftime('%Y%m%d-%H%M%S')}.jsonl"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    summary(rows, problems, frozen)
    J.say(f"결과: {path}")
    return path


def _count(rs: list[dict]) -> str:
    c = {v: sum(1 for r in rs if r["verdict"] == v) for v in ("맞음", "부분", "틀림")}
    rest = sum(1 for r in rs if r["verdict"] is None)
    return f"맞음 {c['맞음']} / 부분 {c['부분']} / 틀림 {c['틀림']}" + (f" / 판정 안 됨 {rest}" if rest else "")


def summary(rows: list[dict], problems: list, frozen: str) -> None:
    say = J.say
    say(f"확정 파일: {frozen}")
    say(f"단위 {len(rows)}, 판정됨 {sum(1 for r in rows if r['verdict'])}, 답 없음 {sum(1 for r in rows if r['status'] == 'no_answer')}, "
        f"검사에 걸림 {sum(1 for r in rows if r['status'] in ('schema', 'quote'))}")
    if problems:
        say("\n## 검사에 걸린 답(판정에서 뺌, 같은 번호의 .ans.json 을 고쳐 다시 collect)")
        for jn, why in problems:
            say(f"  {jn}: {why}")
    for s in ("시험용", "개발용"):
        sub = [r for r in rows if r["set"] == s]
        say(f"\n## {s} 팔별")
        for arm in sorted({r["arm"] for r in sub}):
            a = [r for r in sub if r["arm"] == arm]
            auto = sum(1 for r in a if r["auto_ok"])
            say(f"  {arm} ({len(a)}건): {_count(a)}   (자동 채점 ok {auto}/{len(a)})")
        cases = sorted({r["case"] for r in sub})
        arms = sorted({r["arm"] for r in sub})
        say(f"\n  {s} 사고 x 팔 (맞음/전체)")
        say("  | 사고 | " + " | ".join(arms) + " |")
        say("  |---|" + "---|" * len(arms))
        for c in cases:
            cells = []
            for arm in arms:
                x = [r for r in sub if r["case"] == c and r["arm"] == arm]
                cells.append(f"{sum(1 for r in x if r['verdict'] == '맞음')}/{len(x)}" if x else "-")
            say(f"  | {c} | " + " | ".join(cells) + " |")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("prepare", "collect"):
        p = sub.add_parser(n)
        p.add_argument("--out", required=True)
        p.add_argument("--relay-model", default=None)
        p.add_argument("--only", choices=("holdout", "dev"), default=None)
        p.add_argument("--arms", default=None, help="팔 이름 A1,B0 처럼 쉼표로. 없으면 기존 다섯 항목 전부")
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        prepare(Path(a.out), a.relay_model, a.only, parse_arms(a.arms))
    else:
        collect(Path(a.out), relay_model=a.relay_model, only=a.only, arms=parse_arms(a.arms))


if __name__ == "__main__":
    main()
