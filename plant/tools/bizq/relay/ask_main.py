# ───────────── 작업 폴더용 질의 명령(relay/prepare.py가 위의 읽기 전용 도구 뒤에 이어 붙임) ─────────────
# 아래 DB_DIR, QID는 prepare.py가 채웁니다.

LIMIT_SQL = 15
LIMIT_LOOK = 40  # tables·describe·sample 합계
WORK = Path(__file__).resolve().parent
LOG = WORK / "log.jsonl"


def _past() -> list[dict]:
    if not LOG.is_file():
        return []
    return [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip()]


def _log(cmd: str, args: list, res: dict, refused: bool = False, sql: str | None = None) -> None:
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "cmd": cmd, "args": args, "ok": bool(res.get("ok")),
           "error": res.get("error"), "rows": res.get("row_count"), "refused": refused}
    if sql is not None:
        rec["sql"] = sql
    with LOG.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _emit(res: dict) -> None:
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not argv:
        print("명령: tables <시스템> | describe <시스템> <테이블> | sample <시스템> <테이블> [행 수] | sql \"<SQL>\" | answer-sql \"<SQL>\" | no-answer \"<까닭>\"")
        return 2
    cmd, args = argv[0], argv[1:]
    past = [p for p in _past() if not p["refused"]]
    n_sql = sum(1 for p in past if p["cmd"] == "sql")
    n_look = sum(1 for p in past if p["cmd"] in ("tables", "describe", "sample"))
    try:
        if cmd in ("sql", "answer-sql") and len(args) == 1 or cmd == "no-answer" and len(args) == 1:
            pass
        elif cmd == "tables" and len(args) == 1 or cmd == "describe" and len(args) == 2 or cmd == "sample" and len(args) in (2, 3):
            pass
        else:
            print("명령 모양이 맞지 않습니다. 인자 없이 부르면 쓰는 법이 나옵니다.")
            return 2
        if cmd == "no-answer":
            (WORK / "answer.json").write_text(json.dumps({"id": QID, "no_answer": True, "reason": args[0]}, ensure_ascii=False) + "\n", encoding="utf-8")
            _log(cmd, args, {"ok": True})
            print("답 없음으로 냈습니다.")
            return 0
        if cmd == "sql" and n_sql >= LIMIT_SQL:
            res = {"ok": False, "error": f"sql 질의는 {LIMIT_SQL}번까지입니다. 더 부를 수 없습니다."}
            _log(cmd, args, res, refused=True, sql=args[0])
            _emit(res)
            return 1
        if cmd in ("tables", "describe", "sample") and n_look >= LIMIT_LOOK:
            res = {"ok": False, "error": f"tables·describe·sample은 합쳐 {LIMIT_LOOK}번까지입니다. 더 부를 수 없습니다."}
            _log(cmd, args, res, refused=True)
            _emit(res)
            return 1
        tool = SqlTool(DB_DIR)
        try:
            if cmd == "tables":
                res = tool.list_tables(args[0])
            elif cmd == "describe":
                res = tool.describe(args[0], args[1])
            elif cmd == "sample":
                res = tool.sample(args[0], args[1], int(args[2]) if len(args) == 3 else 5)
            else:
                res = tool.run_sql(args[0])
        finally:
            tool.close()
        _log(cmd, args, res, sql=args[0] if cmd in ("sql", "answer-sql") else None)
        if cmd == "answer-sql":
            if res["ok"]:
                (WORK / "answer.json").write_text(json.dumps({"id": QID, "final_sql": args[0]}, ensure_ascii=False) + "\n", encoding="utf-8")
                print(f"이 SQL을 답으로 냈습니다(오류 없이 {res['row_count']}행{', 200행에서 잘림' if res['truncated'] else ''}). 더 낫게 고치려면 다시 answer-sql을 부르십시오. 마지막 것이 답입니다.")
            else:
                print(f"이 SQL은 오류가 나서 답으로 내지 않았습니다: {res['error']}")
            return 0 if res["ok"] else 1
        _emit(res)
        return 0 if res["ok"] else 1
    except Exception as e:  # 도구 안의 뜻밖의 오류도 기록하고 알린다
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        _log(cmd, args, res)
        _emit(res)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
