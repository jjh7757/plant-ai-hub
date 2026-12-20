# ───────────── 조건 C 작업 폴더용 명령(semantic/build_ask_c.py가 읽기 전용 도구·번역기 뒤에 이어 붙임) ─────────────
# 위에 SqlTool(sqltool.py와 같음), Catalog·compile_query(semantic/compile.py), 그리고 build_ask_c.py가 채운
# DB_DIR, QID, CATALOG가 있습니다. 이 도구로는 SQL을 직접 낼 수 없고, 테이블·컬럼 이름은 query·answer-query가
# 보여 주는 번역 SQL에만 나옵니다. 로그(log.jsonl)·답(answer.json)·한도는 relay/ask_main.py와 같은 꼴입니다.

LIMIT_QUERY = 15  # query(조건 A·B의 sql과 같은 자리). answer-query는 A·B의 answer-sql처럼 세지 않는다
LIMIT_LOOK = 40  # classes·describe-class·sample 합계
LOOK_CMDS = ("classes", "describe-class", "sample")
WORK = Path(__file__).resolve().parent
LOG = WORK / "log.jsonl"

USAGE = """명령: classes | describe-class <클래스> | sample <클래스> [행 수] [출처] | query '<개념 질의 JSON>' | answer-query '<개념 질의 JSON>' | no-answer "<까닭>"
개념 질의: {"from": "클래스", "system": "출처", "definitions": [...], "where": [{"path": ..., "op": ..., "value": ...}],
            "group_by": [...], "measures": [{"fn": "count", "path": ..., "as": ...}], "select": [...], "order_by": [...], "limit": n}"""


def _past() -> list[dict]:
    if not LOG.is_file():
        return []
    return [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip()]


def _log(cmd: str, args: list, res: dict, refused: bool = False, sql: str | None = None) -> None:
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "cmd": cmd, "args": args, "ok": bool(res.get("ok")),
           "error": res.get("error"), "rows": res.get("row_count"), "refused": refused}
    if res.get("reason_code"):
        rec["reason_code"] = res["reason_code"]
    if sql is not None:
        rec["sql"] = sql
    with LOG.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _emit(res: dict) -> None:
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))


def _card(ones: list) -> str:
    return "하나" if all(ones) else "여럿"


def _src_note(s: dict) -> str:
    return f"{s['id']}(시스템 {s['system']}, {s['rows']}행)"


def cmd_classes() -> dict:
    out = []
    for name, c in CATALOG.classes.items():
        out.append({"class": name, "label": c["label"], "group": c["group"], "comment": c["comment"],
                    "sources": [_src_note(s) for s in c["sources"]]})
    return {"ok": True, "classes": out,
            "note": "출처는 클래스가 들어 있는 시스템입니다. 한 시스템에 출처가 여럿이면 pms#2처럼 번호가 붙습니다. describe-class로 속성·관계를 보십시오."}


def cmd_describe(cls_name: str) -> dict:
    cls = CATALOG.cls(cls_name)
    c = CATALOG.classes[cls]
    srcs = c["sources"]
    sids = [s["id"] for s in srcs]
    out = {"ok": True, "class": cls, "label": c["label"], "group": c["group"], "comment": c["comment"], "sources": []}
    for s in srcs:
        ident_prop = None
        if s.get("ident"):
            for pname, d in CATALOG.data.items():
                if any(m["class"] == cls and m["source"] == s["id"] and m["table"] == s["table"] and m["column"] == s["ident"] for m in d["maps"]):
                    ident_prop = pname
                    break
        if not s.get("ident"):
            ident = "없음(이 출처의 행은 업무 번호로 부를 수 없습니다. 클래스에서 끝나는 경로는 쓸 수 없고 속성을 고르십시오)"
        elif ident_prop:
            ident = f"속성 {ident_prop}과 같은 값(경로가 이 클래스에서 끝나거나 ident를 쓰면 이 값이 나옵니다)"
        else:
            ident = "있음(경로가 이 클래스에서 끝나거나 ident를 쓰면 나옵니다)"
        out["sources"].append({"source": s["id"], "system": s["system"], "rows": s["rows"], "business_number": ident})
    props = []
    for pname, d in CATALOG.data.items():
        maps = [m for m in d["maps"] if m["class"] == cls]
        if not maps and d["domain"] != cls:
            continue
        p = {"name": pname, "label": d["label"], "type": d["range"], "sources": [m["source"] for m in maps]}
        if d["comment"]:
            p["comment"] = d["comment"]
        code = next((m["code"] for m in maps if m.get("code")), None)
        if code:
            p["code"] = True
            by_src = {}
            for m in maps:
                if m.get("code"):
                    by_src.setdefault(json.dumps(m["code"]["values"], ensure_ascii=False), []).append(m["source"])
            if len(by_src) == 1:
                p["values"] = [f"{v} = {n}" for v, n in code["values"]]
            else:
                p["values_by_source"] = {", ".join(ss): [f"{v} = {n}" for v, n in json.loads(k)] for k, ss in by_src.items()}
            if code.get("meaning"):
                p["meaning"] = code["meaning"]
        if not maps:
            p["sources"] = []
            p["note"] = "대응한 컬럼이 없어 쓸 수 없습니다."
        props.append(p)
    out["properties"] = props
    rels = []
    for oname, o in CATALOG.objects.items():
        if o["domain"] == cls:
            ways = []
            for m in o["maps"]:
                card = "하나" if m["same_row"] else ("여럿" if sum(1 for x in o["maps"] if x["from_source"] == m["from_source"] and x["to_source"] == m["to_source"]) > 1 else _card(m["fwd_one"]))
                w = f"{m['from_source']} → {o['range']}/{m['to_source']} ({card})"
                if w not in ways:
                    ways.append(w)
            r = {"name": oname, "label": o["label"], "to": o["range"], "ways": ways}
            if o["comment"]:
                r["comment"] = o["comment"]
            rels.append(r)
    out["relations"] = rels
    inv = []
    for oname, o in CATALOG.objects.items():
        if o["range"] == cls:
            ways = []
            for m in o["maps"]:
                card = "하나" if m["same_row"] else ("여럿" if sum(1 for x in o["maps"] if x["from_source"] == m["from_source"] and x["to_source"] == m["to_source"]) > 1 or m.get("from_header") else _card(m["rev_one"]))
                w = f"{m['to_source']} → {o['domain']}/{m['from_source']} ({card})"
                if w not in ways:
                    ways.append(w)
            inv.append({"name": "^" + oname, "label": f"{o['label']}(거꾸로: 이 {c['label']}을(를) 가리키는 {CATALOG.classes[o['domain']]['label']})",
                        "to": o["domain"], "ways": ways})
    out["inverse_relations"] = inv
    same = []
    for l in CATALOG.links:
        if l["class"] == cls:
            same.append(f"{l['a']} → {l['b']} ({_card(l['fwd_one'])}), {l['b']} → {l['a']} ({_card(l['rev_one'])})")
    out["same_entity_between_sources"] = same
    defs = []
    for d in CATALOG.defs.values():
        if d["class"] == cls:
            usable = [s["id"] for s in srcs if d["system"] == s["system"] and set(s["key"]) <= set(d["columns"])]
            defs.append({"name": d["id"], "label": d["label"], "meaning": d["meaning"], "sources": usable})
    out["definitions"] = defs
    out["how_to"] = ("경로는 속성·관계 이름을 마침표로 잇습니다(예: 관계.속성). 출처를 고르려면 관계@출처, 같은 개체의 다른 출처로 옮기려면 @출처, "
                     "거꾸로 가는 관계는 ^관계입니다. 코드 속성은 이름으로 나오고 .code를 붙이면 코드 값입니다. "
                     "'여럿'인 관계를 조인한 채 그 앞쪽 값을 sum·avg하면 거절됩니다.")
    return out


def cmd_sample(cls_name: str, n: int, sid: str | None) -> dict:
    cls = CATALOG.cls(cls_name)
    srcs = CATALOG.sources(cls) if sid is None else CATALOG.match_sources(cls, sid)
    if not srcs:
        return {"ok": False, "error": f"클래스 {cls}에 출처 '{sid}'이(가) 없습니다. 출처: {', '.join(s['id'] for s in CATALOG.sources(cls))}",
                "reason_code": "unknown_source"}
    if sid is not None:
        srcs = srcs[:1]
    n = max(1, min(int(n), 50))
    out = {"ok": True, "class": cls, "samples": []}
    tool = SqlTool(DB_DIR)
    try:
        for s in srcs:
            sel = []
            if s.get("ident"):
                sel.append("ident")
            for pname, d in CATALOG.data.items():
                if any(m["class"] == cls and m["source"] == s["id"] for m in d["maps"]):
                    sel.append(pname)
            for oname, o in CATALOG.objects.items():
                if o["domain"] != cls:
                    continue
                groups = CATALOG.fwd_groups(oname, cls, s["id"])
                for to_sid, maps in groups:
                    to_src = CATALOG.source(o["range"], to_sid)
                    one = len(maps) == 1 and (maps[0]["same_row"] or all(maps[0]["fwd_one"]))
                    if one and to_src.get("ident"):
                        sel.append(oname if len(groups) == 1 else f"{oname}@{to_sid}")
            r = compile_query({"from": cls, "system": s["id"], "select": sel, "limit": n}, CATALOG)
            if not r["ok"]:
                out["samples"].append({"source": s["id"], "ok": False, "error": r["error"]})
                continue
            x = tool.run_sql(r["sql"])
            if not x["ok"]:
                out["samples"].append({"source": s["id"], "ok": False, "error": x["error"]})
                continue
            out["samples"].append({"source": s["id"], "columns": x["columns"], "rows": x["rows"], "row_count": x["row_count"]})
    finally:
        tool.close()
    out["note"] = "ident는 업무 번호, 관계 칸은 가리키는 개체의 업무 번호입니다. 코드 속성은 이름으로 보입니다."
    return out


def _run_query(arg: str) -> tuple[dict, str | None]:
    r = compile_query(arg, CATALOG)
    if not r["ok"]:
        return r, None
    tool = SqlTool(DB_DIR)
    try:
        x = tool.run_sql(r["sql"])
    finally:
        tool.close()
    if not x["ok"]:
        return {"ok": False, "error": f"번역한 SQL을 실행하지 못했습니다: {x['error']}", "reason_code": "exec_error", "sql": r["sql"]}, r["sql"]
    return {"ok": True, "sql": r["sql"], "columns": x["columns"], "rows": x["rows"], "row_count": x["row_count"],
            "truncated": x["truncated"]}, r["sql"]


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not argv:
        print(USAGE)
        return 2
    cmd, args = argv[0], argv[1:]
    past = [p for p in _past() if not p["refused"]]
    n_query = sum(1 for p in past if p["cmd"] == "query")
    n_look = sum(1 for p in past if p["cmd"] in LOOK_CMDS)
    try:
        if cmd in ("query", "answer-query", "no-answer", "describe-class") and len(args) == 1 or cmd == "classes" and not args:
            pass
        elif cmd == "sample" and len(args) in (1, 2, 3):
            pass
        else:
            print("명령 모양이 맞지 않습니다. 인자 없이 부르면 쓰는 법이 나옵니다.")
            return 2
        if cmd == "no-answer":
            (WORK / "answer.json").write_text(json.dumps({"id": QID, "no_answer": True, "reason": args[0]}, ensure_ascii=False) + "\n", encoding="utf-8")
            _log(cmd, args, {"ok": True})
            print("답 없음으로 냈습니다.")
            return 0
        if cmd == "query" and n_query >= LIMIT_QUERY:
            res = {"ok": False, "error": f"query는 {LIMIT_QUERY}번까지입니다. 더 부를 수 없습니다."}
            _log(cmd, args, res, refused=True)
            _emit(res)
            return 1
        if cmd in LOOK_CMDS and n_look >= LIMIT_LOOK:
            res = {"ok": False, "error": f"classes·describe-class·sample은 합쳐 {LIMIT_LOOK}번까지입니다. 더 부를 수 없습니다."}
            _log(cmd, args, res, refused=True)
            _emit(res)
            return 1
        if cmd == "classes":
            res = cmd_classes()
        elif cmd == "describe-class":
            try:
                res = cmd_describe(args[0])
            except QueryError as e:
                res = {"ok": False, "error": e.msg, "reason_code": e.code}
        elif cmd == "sample":
            try:
                n = int(args[1]) if len(args) >= 2 else 5
            except ValueError:
                res = {"ok": False, "error": "행 수는 정수입니다.", "reason_code": "bad_shape"}
            else:
                try:
                    res = cmd_sample(args[0], n, args[2] if len(args) == 3 else None)
                except QueryError as e:
                    res = {"ok": False, "error": e.msg, "reason_code": e.code}
        else:  # query, answer-query
            res, sql = _run_query(args[0])
            _log(cmd, args, res, sql=sql)
            if cmd == "answer-query":
                if res["ok"]:
                    (WORK / "answer.json").write_text(json.dumps({"id": QID, "final_sql": sql}, ensure_ascii=False) + "\n", encoding="utf-8")
                    print(f"이 개념 질의를 답으로 냈습니다(번역한 SQL이 오류 없이 {res['row_count']}행{', 200행에서 잘림' if res['truncated'] else ''}). "
                          "더 낫게 고치려면 다시 answer-query를 부르십시오. 마지막 것이 답입니다.")
                    print("번역한 SQL: " + sql)
                else:
                    print(f"이 개념 질의는 답으로 내지 않았습니다({res.get('reason_code')}): {res['error']}")
                return 0 if res["ok"] else 1
            _emit(res)
            return 0 if res["ok"] else 1
        _log(cmd, args, res)
        _emit(res)
        return 0 if res["ok"] else 1
    except Exception as e:  # 도구 안의 뜻밖의 오류도 기록하고 알린다
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        _log(cmd, args, res)
        _emit(res)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
