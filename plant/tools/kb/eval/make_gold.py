"""정답 파일 만들기(AI 16 8.2절). 2026-12-18에 **검색을 돌려 보기 전에** 정했다.

정한 방법: 검색기를 쓰지 않고 ATT&CK 기법 목록과 제품 문서의 소제목 목록을 훑어 골랐다. 규칙은 다음과 같다.
- 질문이 하위 기법 하나를 가리키면 그 하위 기법만 정답이다. 상위 기법은 질문이 여러 하위 기법에 걸칠 때만 넣는다.
- 제품 문서는 그 주제를 다루는 쪽 전체(`쪽 이름`) 또는 소제목의 순번 범위(`쪽 이름:07-09`)로 적는다.
- `없음` 묶음은 정답이 없다.
이 파일을 돌리면 `gold-dev.toml`·`gold-test.toml`이 나온다. 범위는 지금 판의 카드(`kb-pack/cards.jsonl`)로 편다.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
T9002 = "ms-sql/troubleshoot-a-full-transaction-log-sql-server-error-9002"
TLOG = "ms-sql/the-transaction-log-sql-server"
LINUX = "ms-sql/sql-server-linux-troubleshooting-guide"
GTR = "guacamole/troubleshooting"

DEV = {
    "S01": ["T1110", "T1110.001", "T1110.003", "T1110.004"],
    "S03": ["T1110.004"],
    "S05": ["T1133"],
    "S07": ["T1021.004"],
    "S09": ["T1018"],
    "S11": ["T1059.004"],
    "S13": ["T1685.006", "T1070"],
    "S15": ["T1685", "T1685.004"],
    "S17": ["T1136", "T1136.001"],
    "S19": ["T1543.002"],
    "S21": ["T1560", "T1560.001"],
    "S23": ["T1567.002"],
    "S25": ["T1684.002"],
    "S27": ["T1071.004", "T1048", "T1048.003", "T1572"],
    "S29": ["T1071.001"],
    "S31": ["T1548.003"],
    "S33": ["T1489"],
    "S35": ["T1490"],
    "O02": [T9002, "ms-sql/mssqlserver-9002-database-engine-error"],
    "O04": ["ms-sql/dbcc-opentran-transact-sql", T9002 + ":27-28"],
    "O06": ["ms-sql/recovery-models-sql-server:01-04", TLOG + ":11-13", T9002 + ":05-05"],
    "O08": ["ms-sql/mssqlserver-1105-database-engine-error"],
    "O10": ["ms-support/network-related-or-instance-specific-error-occurred-w-a65bbb", "ms-support/resolve-connectivity-errors-checklist", LINUX + ":02-03"],
    "O12": ["ms-support/backup-restore-operations"],
    "O14": ["guacamole/administration:04-05"],
    "N01": [], "N03": [], "N05": [], "N07": [], "N09": [],
}
TEST = {
    "S02": ["T1110.003"],
    "S04": ["T1078", "T1078.001", "T1078.002", "T1078.003"],
    "S06": ["T1021.001"],
    "S08": ["T1046"],
    "S10": ["T1036", "T1036.004", "T1036.005", "T1036.011"],
    "S12": ["T1686", "T1686.002", "T1686.003"],
    "S14": ["T1070.003"],
    "S16": ["T1053.003"],
    "S18": ["T1098.004"],
    "S20": ["T1048", "T1048.001", "T1048.002", "T1048.003"],
    "S22": ["T1036.008"],
    "S24": ["T1114.003"],
    "S26": ["T1566.001", "T1204.002"],
    "S28": ["T1105"],
    "S30": ["T1003.008"],
    "S32": ["T1190"],
    "S34": ["T1486"],
    "O01": [T9002 + ":06-22", T9002 + ":27-28", TLOG + ":14-19", "ms-sql/dbcc-opentran-transact-sql:01-01", "ms-sql/dbcc-opentran-transact-sql:04-04", "ms-sql/dbcc-opentran-transact-sql:07-07"],
    "O03": [T9002 + ":23-26", "ms-sql/back-up-a-transaction-log-sql-server"],
    "O05": ["ms-sql/dbcc-sqlperf-transact-sql", "ms-sql/manage-the-size-of-the-transaction-log-file:04-05"],
    "O07": ["ms-sql/mssqlserver-18456-database-engine-error"],
    "O09": ["ms-sql/tempdb-database:17-17", "ms-sql/tempdb-database:37-41", "ms-sql/manage-the-size-of-the-transaction-log-file:11-11"],
    "O11": ["ms-support/sql-server-startup-errors", "ms-support/service-cannot-start", LINUX + ":04-04", LINUX + ":09-09"],
    "O13": [GTR + ":01-01", GTR + ":07-20", GTR + ":23-26", GTR + ":33-36"],
    "O15": [LINUX + ":04-06", LINUX + ":09-09", LINUX + ":15-16"],
    "N02": [], "N04": [], "N06": [], "N08": [], "N10": [],
}


def expand(spec: list[str], ids: set[str]) -> list[str]:
    out: list[str] = []
    for s in spec:
        if "/" not in s:
            got = [s]
        elif ":" in s:
            page, rng = s.rsplit(":", 1)
            lo, hi = (int(x) for x in rng.split("-"))
            got = [f"{page}:{n:02d}" for n in range(lo, hi + 1)]
        else:
            got = sorted(i for i in ids if i.rsplit(":", 1)[0] == s)
            if not got:
                sys.exit(f"쪽이 없다: {s}")
        missing = [g for g in got if g not in ids]
        if missing:
            sys.exit(f"카드가 없다: {missing}")
        out += got
    return out


def main() -> None:
    ids = {json.loads(line)["id"] for line in open(HERE.parent / "kb-pack" / "cards.jsonl", encoding="utf-8")}
    for name, gold in (("dev", DEV), ("test", TEST)):
        lines = [f"# 검색 시험의 정답({name}). make_gold.py가 만든다. 손으로 고치지 않는다.", ""]
        for qid, spec in gold.items():
            cards = expand(spec, ids)
            lines += ["[[g]]", f'id = "{qid}"', "cards = [" + ", ".join(f'"{c}"' for c in cards) + "]", ""]
        (HERE / f"gold-{name}.toml").write_text("\n".join(lines), encoding="utf-8", newline="\n")
        print(name, len(gold), "질문,", sum(1 for s in gold.values() if s), "개에 정답")


if __name__ == "__main__":
    main()
