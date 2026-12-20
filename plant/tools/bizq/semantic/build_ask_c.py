"""조건 C(온톨로지를 질의 통로로)의 작업 폴더 도구 `ask.py`를 한 파일로 묶는다(설계 AI 34, 3.1절).

relay/prepare.py의 build_ask_py와 같은 방식이다. sqltool.py의 읽기 전용 도구 부분(글자까지 같음) 뒤에
semantic/compile.py의 번역기, 온톨로지 자료(catalog.json을 압축해 안에 품음), semantic/ask_c_main.py를 잇는다.
표준 라이브러리만 쓰므로 격리 폴더에서 `uv run --no-project python ask.py <명령>`으로 돈다. 폴더에는 ask.py 하나면 된다.
relay/ 파일은 고치지 않는다. C 폴더를 만드는 일(질문·context.md)은 실행기 단계(설계 6절 2단계)에서 이것을 불러 쓴다.

    from build_ask_c import build_ask_c_py, TOOL_TEXT_C
    (folder / "ask.py").write_text(build_ask_c_py(db_dir, qid), encoding="utf-8", newline="\\n")

    uv run python semantic/build_ask_c.py <폴더> [질문 id]     # 손으로 시험할 때 ask.py 하나를 쓴다
"""

from __future__ import annotations

import base64
import json
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
CATALOG = HERE / "catalog.json"
START = "# ---- 묶기 시작"
END = "# ---- 묶기 끝"


def _sqltool_head() -> str:
    """relay/prepare.py의 build_ask_py와 같은 방법으로 sqltool.py의 도구 부분만 떼어 낸다."""
    src = (BIZQ / "sqltool.py").read_text(encoding="utf-8")
    head = src.split("_default: SqlTool | None = None", 1)[0]
    head = head.replace("HERE = Path(__file__).resolve().parent\n", "")
    head = head.replace("self.db_dir = Path(db_dir or HERE / \"db\")", "self.db_dir = Path(db_dir)")
    return head.rstrip()


def _compile_body() -> str:
    src = (HERE / "compile.py").read_text(encoding="utf-8")
    a = src.index(START)
    a = src.index("\n", a) + 1
    b = src.index(END)
    return src[a:b].rstrip()


def catalog_blob(catalog_path: Path | None = None) -> str:
    cat = json.loads(Path(catalog_path or CATALOG).read_text(encoding="utf-8"))
    cat.pop("gaps", None)  # 만든 쪽의 기록이라 도구에는 필요 없다
    raw = json.dumps(cat, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def build_ask_c_py(db_dir: Path, qid: str, catalog_path: Path | None = None) -> str:
    blob = catalog_blob(catalog_path)
    lines = [blob[i:i + 100] for i in range(0, len(blob), 100)]
    consts = (
        "import base64\nimport re\nimport zlib\n\n"
        f"DB_DIR = Path({json.dumps(Path(db_dir).resolve().as_posix())})\n"
        f"QID = {json.dumps(qid)}\n"
        "# 온톨로지 자료(semantic/catalog.json을 zlib로 압축해 base64로 적음)\n"
        "_CATALOG_B64 = (\n" + "".join(f'    "{x}"\n' for x in lines) + ")\n"
    )
    main = (HERE / "ask_c_main.py").read_text(encoding="utf-8")
    return (_sqltool_head() + "\n\n\n" + consts + "\n\n" + "# ───────────── 개념 질의 번역기(semantic/compile.py) ─────────────\n"
            + _compile_body() + "\n\n\n"
            + "CATALOG = Catalog(json.loads(zlib.decompress(base64.b64decode(\"\".join(_CATALOG_B64))).decode(\"utf-8\")))\n\n\n"
            + main)


TOOL_TEXT_C = """# 질의 도구

`question.txt`의 질문에 답하려면 회사의 업무 데이터(ERP, MES, PMS 세 시스템)를 **업무 개념(온톨로지)으로** 조회합니다.
SQL은 쓰지 않습니다. 클래스(개념)·속성·관계로 개념 질의(JSON)를 쓰면 도구가 SQL로 번역해 실행하고, 번역한 SQL과 결과를 함께 보여 줍니다.

작업 폴더에서 `uv run --no-project python ask.py <명령>`으로 부릅니다.

| 명령 | 하는 일 |
|---|---|
| `classes` | 클래스 목록(이름, 설명, 출처 시스템과 행 수) |
| `describe-class <클래스>` | 데이터 속성(뜻, 코드 속성이면 값 이름 전체), 관계(가는 클래스, 하나·여럿), 거꾸로 가는 관계, 업무 정의, 업무 번호, 출처 |
| `sample <클래스> [행 수] [출처]` | 그 클래스의 앞 몇 행을 개념 이름으로(기본 5행, 출처를 안 주면 출처마다) |
| `query '<개념 질의>'` | 개념 질의를 번역해 실행하고, 번역한 SQL과 결과를 보여 줍니다 |
| `answer-query '<개념 질의>'` | 이 개념 질의를 답으로 냅니다. 한 번 실행해 오류가 없으면 답으로 기록합니다. 여러 번 내면 마지막 것이 답입니다 |
| `no-answer "<까닭>"` | 가진 자료로 답할 수 없을 때 답 없음으로 냅니다 |

## 개념 질의

```json
{
  "from": "WeldJoint",
  "system": "mes",
  "definitions": ["ValidWeldJoint"],
  "where": [{"path": "jointStatus", "op": "=", "value": "합격"}],
  "group_by": ["jointWorkOrder"],
  "measures": [{"fn": "count", "as": "이음 수"}],
  "select": [],
  "order_by": [{"path": "이음 수", "dir": "desc"}],
  "limit": 10
}
```

- `from`(필수): 바탕 클래스. 결과의 한 행은 이 클래스의 개체 하나(또는 묶음 하나)입니다.
- `system`: 출처. 클래스가 여러 시스템에 있으면 필요합니다(`erp`·`mes`·`pms`, 한 시스템에 출처가 여럿이면 `pms#2`처럼). 시스템이 하나뿐이거나 `definitions`가 한 시스템을 가리키면 생략할 수 있습니다.
- `definitions`: 업무 정의(describe-class에 나옴) 이름 목록. 바탕 클래스의 개체 중 그 정의에 드는 것만 남깁니다. 여럿이면 모두 만족.
- `where`: 조건 목록(모두 만족). `op`는 `=` `!=` `<` `<=` `>` `>=` `in` `not in` `like` `is null` `is not null` `between`입니다. `in`·`not in`은 값 목록, `between`은 [작은 값, 큰 값], `is null`·`is not null`은 값 없음. 날짜는 `"2026-12-19"` 꼴 글자, 참거짓 속성은 `true`·`false`.
- `group_by`: 묶을 경로 목록. `measures`: 집계 목록. `fn`은 `count`(path 없으면 바탕 개체 수), `count_distinct`, `sum`, `avg`, `min`, `max`. `as`로 결과 컬럼 이름을 줍니다(안 주면 `fn(path)`).
- `select`: 낼 경로 목록(집계 없이 행을 낼 때). `measures`가 있으면 결과는 `group_by` 경로들과 `measures`이고, `select`에는 `group_by`에 있는 것만 둘 수 있습니다.
- `order_by`: 결과 컬럼 이름이나 경로(문자열이면 오름차순, `{"path": ..., "dir": "desc"}`). `limit`: 행 수.
- 결과 컬럼 이름은 경로 글자 그대로이거나 measures의 이름입니다.

## 경로

경로는 바탕 클래스에서 시작해 속성·관계 이름을 마침표로 잇습니다(예: `jointWorkOrder.woProject.projectName`).

- 데이터 속성(`jointStatus`): 값. 코드 속성은 **이름**으로 나오고, 조건 값도 이름으로 씁니다(`"합격"`). 코드 값이 필요하면 `jointStatus.code`.
- 관계(`jointWorkOrder`): 가리키는 클래스로 갑니다. 경로가 클래스에서 끝나면 그 클래스의 **업무 번호**가 나옵니다. `ident`는 그 자리 클래스의 업무 번호입니다(바탕의 업무 번호는 `ident`).
- 거꾸로 가는 관계(`^unitOfProject`): 호기→프로젝트 관계를 프로젝트에서 호기로 거꾸로 갑니다. 대개 '여럿'입니다.
- 출처 고르기: `jointUnit@pms`(관계가 가는 출처를 고름), `@erp`(같은 개체의 다른 시스템 출처로 옮김. 시스템 사이 업무 번호로 잇습니다). 지금 출처에 없는 속성은 같은 개체의 다른 출처에서 찾아 옵니다.
- where에서 클래스에서 끝나는 경로에 `is not null`을 쓰면 "그 관계의 개체가 있음", `is null`은 "없음"입니다.

## 규칙

- 읽기만 됩니다. 테이블·컬럼 이름은 쓸 수 없고, 온톨로지에 없는 클래스·속성·관계는 거절됩니다.
- '여럿'으로 가는 관계를 조인한 채 그보다 앞쪽(바탕 쪽) 값을 `sum`·`avg`·`count(path)`하면 값이 부풀려지므로 거절됩니다. 여럿 쪽 클래스를 `from`으로 두고 묻거나 `count`(path 없음)·`count_distinct`·`min`·`max`를 쓰십시오.
- 표현할 수 없는 질의(예: "평균보다 큰"처럼 하위 질의가 필요한 비교)는 거절되고 까닭이 나옵니다. 다른 모양으로 다시 묻거나 `no-answer`로 냅니다.
- 한 질의의 결과는 200행까지 보입니다. `query`는 15번까지, `classes`·`describe-class`·`sample`은 합쳐 40번까지 부를 수 있습니다. 넘으면 거절됩니다.
- `answer-query`로 낼 질의의 결과가 200행에서 잘리면 틀린 답입니다.
- 셸에서 JSON은 작은따옴표로 감쌉니다: `uv run --no-project python ask.py query '{"from": "Welder", "select": ["ident"]}'`
"""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    d = Path(sys.argv[1])
    d.mkdir(parents=True, exist_ok=True)
    qid = sys.argv[2] if len(sys.argv) > 2 else "T0"
    (d / "ask.py").write_text(build_ask_c_py(BIZQ / "db", qid), encoding="utf-8", newline="\n")
    print(f"썼습니다: {d / 'ask.py'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
