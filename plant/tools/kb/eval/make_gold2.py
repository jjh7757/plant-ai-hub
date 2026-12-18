"""2차 시험용 질문의 정답(ROUND2.md). 2026-12-18에 **어느 방식도 돌려 보기 전에** 정했다.

정한 방법과 규칙은 1차(`make_gold.py`)와 같다: 검색기를 쓰지 않고 기법 목록과 소제목 목록을 훑어 골랐다.
질문이 하위 기법 하나를 가리키면 그것만, 여러 하위 기법에 걸치면 상위 기법도 넣는다. 정답 카드를 찾지 못해 뺀 질문은 없다.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from make_gold import GTR, LINUX, T9002, TLOG, expand  # noqa: E402

P = "T1055"
TEST2 = {
    "S101": ["T1110", "T1110.001", "T1110.003", "T1110.004"],
    "S102": ["T1110.003"],
    "S103": ["T1190"],
    "S104": ["T1204", "T1204.002", "T1566.001"],
    "S105": ["T1059.001", "T1027.010"],
    "S106": ["T1053", "T1053.003"],
    "S107": ["T1547.001"],
    "S108": ["T1543", "T1543.003"],
    "S109": ["T1505.003"],
    "S110": ["T1548.003"],
    "S111": ["T1548.001"],
    "S112": ["T1574.009"],
    "S113": [P, P + ".001", P + ".002", P + ".003", P + ".004", P + ".005", P + ".008", P + ".009", P + ".011", P + ".012", P + ".013", P + ".014", P + ".015"],
    "S114": ["T1685"],
    "S115": ["T1070", "T1070.003", "T1685.006"],
    "S116": ["T1036", "T1036.005"],
    "S117": ["T1003", "T1003.001"],
    "S118": ["T1003.008"],
    "S119": ["T1552", "T1552.001", "T1552.004", "T1555", "T1555.003"],
    "S120": ["T1046"],
    "S121": ["T1069", "T1069.002", "T1087", "T1087.002"],
    "S122": ["T1021.001", "T1078", "T1078.002", "T1078.003"],
    "S123": ["T1021.002", "T1569.002", "T1570"],
    "S124": ["T1550", "T1550.002"],
    "S125": ["T1560", "T1560.001", "T1074", "T1074.001", "T1039"],
    "S126": ["T1113"],
    "S127": ["T1071", "T1071.001"],
    "S128": ["T1071.004", "T1572", "T1048", "T1048.003"],
    "S129": ["T1041", "T1048", "T1048.001", "T1048.002", "T1048.003", "T1029"],
    "S130": ["T1486", "T1490"],
    "O101": [T9002, "ms-sql/mssqlserver-9002-database-engine-error"],
    "O102": ["ms-sql/manage-the-size-of-the-transaction-log-file"],
    "O103": ["ms-sql/recovery-models-sql-server:01-07", TLOG + ":11-13"],
    "O104": ["ms-sql/mssqlserver-18456-database-engine-error"],
    "O105": ["ms-sql/mssqlserver-1105-database-engine-error"],
    "O106": ["ms-sql/dbcc-opentran-transact-sql", T9002 + ":27-28"],
    "O107": ["ms-sql/tempdb-database:02-05", "ms-sql/tempdb-database:17-17", "ms-sql/tempdb-database:37-41", "ms-sql/manage-the-size-of-the-transaction-log-file:11-11"],
    "O108": ["ms-support/network-related-or-instance-specific-error-occurred-w-a65bbb", "ms-support/resolve-connectivity-errors-checklist", LINUX + ":02-03"],
    "O109": ["ms-support/sql-server-startup-errors", "ms-support/service-cannot-start", "ms-support/manage-error-log:05-05", LINUX + ":04-04", LINUX + ":09-09"],
    "O110": ["ms-support/troubleshoot-high-cpu-usage-issues"],
    "O111": [LINUX],
    "O112": [GTR],
    "O113": ["guacamole/reverse-proxy:01-01", "guacamole/reverse-proxy:09-15"],
    "O114": ["guacamole/mfa"],
    "N101": [], "N102": [], "N103": [], "N104": [], "N105": [], "N106": [], "N107": [], "N108": [],
}


def main() -> None:
    ids = {json.loads(line)["id"] for line in open(HERE.parent / "kb-pack" / "cards.jsonl", encoding="utf-8")}
    lines = ["# 검색 시험 2차의 정답(test2). make_gold2.py가 만든다. 손으로 고치지 않는다.", ""]
    for qid, spec in TEST2.items():
        cards = expand(spec, ids)
        lines += ["[[g]]", f'id = "{qid}"', "cards = [" + ", ".join(f'"{c}"' for c in cards) + "]", ""]
    (HERE / "gold-test2.toml").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("test2", len(TEST2), "질문,", sum(1 for s in TEST2.values() if s), "개에 정답")


if __name__ == "__main__":
    main()
