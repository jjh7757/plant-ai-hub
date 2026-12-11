"""실연동 점검 (다): 사용자가 화면에서 새로 만드는 거래를 네 시스템 사이에 끝까지 흘려 본다.

떠 있는 네 서버(ERP 8100, PMS 8200, MES 8300, 그룹웨어 8400. `plant/docs/실연동-점검.md` 1절)에 화면이 부르는 것과 같은
HTTP API를 로그인한 사용자로 부르고, 보내는 쪽 대기열 송신은 `live_run.py`를 하위 프로세스로 부른다. 저장소 루트에서::

    python plant/tools/live_e2e.py              # 흐름 1~9 전부(의존 순서 1 2 4 3 5 6 7 8 9)
    python plant/tools/live_e2e.py 1 3          # 흐름 1과 3만
    python plant/tools/live_e2e.py call erp 170031 GET /api/v1/auth/me     # 손으로 API 한 번(점검용)

- 표준 라이브러리만 쓴다(각 시스템 가상 환경 밖에서 돈다). 세션 쿠키는 시스템·사용자마다 따로 둔다(쿠키는 포트를 가리지 않는다).
- 시험 계정의 비밀번호·POP PIN은 각 시스템 seed 파일의 `DEMO_PASSWORD`·`DEMO_PIN`을 **읽어서** 쓴다. 비밀번호·인증키·등록 코드는 출력하지 않는다.
- 흐름이 만든 문서 번호는 `plant/.live/e2e_state.json`에 남기고, 다시 돌리면 이미 한 단계는 건너뛰고 이어 간다(새 시험용 DB에서
  처음부터 돌리려면 이 파일을 지운다). 시험용 DB(`*_live.db`)에서만 쓴다.
- 흐름 사이의 의존: 2는 1(헤더 취부 작업지시), 4는 2(부적합), 3은 4(재작업지시)가 만든 것을 쓴다. 순서대로 `1 2 4 3 5 6 7 8 9`가 안전하다.
  흐름 5는 2호기 납품품목의 재고가 없으면 1과 같은 길(생산계획 → MES 실적 → 생산입고)로 만든 뒤 거래명세서 출고·출고취소를 한다(2026-12-11).
- POP는 관리 화면 [등록 코드 발급]으로 받은 코드로 단말을 다시 등록한다(그 단말의 앞 키는 무효가 된다). 첨부·서명본·종이 성적서 사진은
  1픽셀 PNG로 대신한다.
- 각 흐름 앞뒤로 `live_check.py snapshot`을 떠 두면 `live_check.py diff`·`log`로 받는 쪽의 반영을 볼 수 있다(흐름 함수가 단계마다
  필요한 확인을 직접 출력한다). 결과와 찾은 결함은 `plant/docs/실연동-점검.md` 4.2·4.3절.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PLANT = Path(__file__).resolve().parent.parent
# 환경 변수로 다른 환경을 가리킨다: PLANT_LIVE_ENV(각 백엔드 폴더 기준 환경 파일, 기본 live.env),
# PLANT_LIVE_STATE(상태 파일 이름, 기본 e2e_state.json). 환경 파일의 DB URL이 mssql이면 확인용 조회를 SQL Server에서 한다
# (pymssql이 필요하므로 `uv run --extra mssql --directory plant/erp/backend python ../../tools/live_e2e.py`로 돌린다).
ENV_FILE = os.environ.get("PLANT_LIVE_ENV", "live.env")
PORTS = {"erp": 8100, "pms": 8200, "mes": 8300, "gw": 8400}
API_BASE = {"erp": "/api/v1", "pms": "/api/v1/pms", "mes": "/api/v1/mes", "gw": "/api/v1/gw"}  # 각 화면 앱의 apiBase
SEED_PW = {
    "erp": "erp/backend/erp/modules/hr/seed/s400_people.py",
    "gw": "gw/backend/gw/modules/og/seed/s310_people.py",
    "mes": "mes/backend/mes/modules/md/seed/s310_accounts.py",
    "pms": "pms/backend/pms/modules/sy/seed/s800_demo_org.py",
}


def seed_value(sysname: str, name: str, path: str | None = None) -> str:
    """seed(설정) 파일에서 `NAME = "값"`을 읽는다(값을 이 파일에 적지 않기 위해)."""
    rel = path or SEED_PW[sysname]
    text = (PLANT / rel).read_text(encoding="utf-8")
    m = re.search(rf'^{name}\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise SystemExit(f"{rel}에서 {name}을(를) 찾지 못했습니다.")
    return m.group(1)


class ApiFail(Exception):
    def __init__(self, status: int, body):
        super().__init__(f"HTTP {status}: {json.dumps(body, ensure_ascii=False)[:600]}")
        self.status, self.body = status, body


@dataclass
class Client:
    """한 시스템의 한 사용자 세션(쿠키 + CSRF)."""

    sysname: str
    user_id: str
    csrf: str = ""
    user: dict = field(default_factory=dict)

    def __post_init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.base = f"http://127.0.0.1:{PORTS[self.sysname]}"

    def req(self, method: str, path: str, body=None, *, ok=(200,), headers: dict | None = None):
        data = None if body is None else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        h = {"Accept": "application/json"}
        if data is not None:
            h["Content-Type"] = "application/json"
        if method != "GET" and self.csrf:
            h["X-CSRF-Token"] = self.csrf
        h.update(headers or {})
        url = path if path.startswith("http") else self.base + path
        url = urllib.parse.quote(url, safe=":/?&=%#,@")  # 쿼리의 한글(검사 방식 `자주` 등)
        r = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with self.opener.open(r, timeout=120) as res:
                status, raw = res.status, res.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        for ck in self.jar:  # MES는 쿠키에 Secure를 붙인다(MES_SECURE_COOKIE 기본 켜짐). 브라우저처럼 로컬 http에서도 싣는다
            ck.secure = False
        try:
            out = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            out = raw.decode("utf-8", "replace")[:400]
        if ok and status not in ok:
            raise ApiFail(status, out)
        return out if ok else (status, out)

    def upload(self, path: str, fields: dict, file_name: str, data: bytes):
        """첨부 올리기(multipart). 화면 틀의 첨부파일관리 탭과 같은 주소·칸."""
        b = "----liveE2E" + __import__("secrets").token_hex(8)
        parts = []
        for k, v in fields.items():
            if v is None:
                continue
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{file_name}"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        body = b"".join(parts)
        r = urllib.request.Request(self.base + path, data=body, method="POST",
                                   headers={"Content-Type": f"multipart/form-data; boundary={b}", "X-CSRF-Token": self.csrf,
                                            "Accept": "application/json"})
        try:
            with self.opener.open(r, timeout=120) as res:
                status, raw = res.status, res.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        out = json.loads(raw.decode("utf-8")) if raw else None
        if status != 200:
            raise ApiFail(status, out)
        return out

    @property
    def api(self) -> str:
        """화면 API의 앞부분(각 화면 앱의 `apiBase`)."""
        return API_BASE[self.sysname]

    def login(self, password: str | None = None) -> "Client":
        pw = password or seed_value(self.sysname, "DEMO_PASSWORD")
        res = self.req("POST", self.api + "/auth/login", {"user_id": self.user_id, "password": pw})
        if res.get("next") != "done":
            raise SystemExit(f"{self.sysname} {self.user_id} 로그인 다음 단계가 {res.get('next')}입니다(점검 도구는 done만 다룬다).")
        self.csrf = res.get("csrf_token") or ""
        self.user = res.get("user") or {}
        return self

    # ---- 화면 API (plant/docs/화면-정의-규격.md 2절). `prog`는 `sy_program.api_prefix`의 apiBase 뒤 부분(예: `pd/FrmWPDPlan`) ----
    def prefix(self, prog: str) -> str:
        return f"{self.api}/{prog.strip('/')}"

    def query(self, prog, cond=None, key=None, **kw):
        body = {"cond": cond or {}}
        if key is not None:
            body["key"] = key
        body.update(kw)
        return self.req("POST", self.prefix(prog) + "/query", body)

    def save(self, prog, head=None, sheets=None):
        return self.req("POST", self.prefix(prog) + "/save", {"head": head, "sheets": sheets or {}})

    def action(self, prog, aid, **body):
        return self.req("POST", self.prefix(prog) + f"/actions/{aid}", body)

    def jump(self, prog, jid, rows):
        return self.req("POST", self.prefix(prog) + f"/jump/{jid}", {"rows": rows})


class PopClient(Client):
    """MES POP 단말 하나(쿠키 `pop_term`·`pop_sess`, 경로 `/api/v1/pop`). 관리 화면의 [등록 코드 발급]으로 받은 코드로 등록한다."""

    def __init__(self, term_no: str, admin: str):
        super().__init__("mes", term_no)
        t = one("mes", "select term_seq from sy_pop_terminal where term_no = ?", term_no)
        res = c("mes", admin).action("sy/01-06", "enroll_code", rows=[{"term_seq": t["term_seq"]}])
        code = res["show"][0]["value"]  # 한 번만 보이는 등록 코드(출력하지 않는다)
        self.req("POST", "/api/v1/pop/terminal/enroll", {"code": code})
        self.worker = None

    def login_worker(self, emp_no: str) -> dict:
        res = self.req("POST", "/api/v1/pop/auth/login", {"emp_no": emp_no, "pin": seed_value("mes", "DEMO_PIN")})
        self.worker = emp_no
        return res

    def pop(self, method: str, path: str, body=None, **kw):
        return self.req(method, "/api/v1/pop/" + path.lstrip("/"), body, **kw)


_clients: dict[tuple[str, str], Client] = {}


def c(sysname: str, user_id: str) -> Client:
    k = (sysname, user_id)
    if k not in _clients:
        _clients[k] = Client(sysname, user_id).login()
    return _clients[k]


# ---------------------------------------------------------------- 대기열·확인 도구

def live_run(sysname: str, *args: str, quiet: bool = False) -> str:
    cmd = ["uv", "run", "--directory", str(PLANT / sysname / "backend"), "--env-file", ENV_FILE, "python",
           "../../tools/live_run.py", sysname, *args]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    out = (p.stdout or "") + (("\n" + p.stderr[-2000:]) if p.returncode else "")
    if not quiet:
        say(f"  [{sysname} {' '.join(args)}]")
        lines = out.strip().splitlines()
        if args and args[0] == "dispatch" and not p.returncode:  # 회차 줄과 실패 사유만(누적 건수 표는 길다)
            lines = [x for x in lines if "회차" in x or x.strip().startswith("!")]
        for line in lines[-25:]:
            say("    " + line)
    return out


def dispatch(*systems: str) -> None:
    for s in systems:
        live_run(s, "dispatch")


def _db_url(sysname: str) -> str:
    key = f"{sysname.upper()}_DATABASE_URL"
    for line in (PLANT / sysname / "backend" / ENV_FILE).read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip()
    return f"sqlite:///data/{sysname}_live.db"


def db(sysname: str) -> sqlite3.Connection:
    p = PLANT / sysname / "backend" / "data" / f"{sysname}_live.db"
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _to_tsql(sql: str) -> str:
    """이 스크립트의 조회문은 SQLite 글꼴이다. SQL Server에서는 `limit N`만 다르다(`select top N`)."""
    sql = re.sub(r"\(select (?!top )((?:(?!\(select ).)*?) limit (\d+)\)", r"(select top \2 \1)", sql, flags=re.S)
    return re.sub(r"^select (?!top )(.*) limit (\d+)\s*$", r"select top \2 \1", sql, flags=re.S)


def _mssql_rows(sysname: str, sql: str, args: tuple) -> list[dict]:
    import pymssql  # SQL Server 환경에서만 필요하다

    u = urllib.parse.urlparse(_db_url(sysname).replace("mssql+pymssql://", "mssql://"))
    con = pymssql.connect(server=u.hostname, port=u.port or 1433, user=urllib.parse.unquote(u.username or ""),
                          password=urllib.parse.unquote(u.password or ""), database=u.path.lstrip("/"), as_dict=True, autocommit=True)
    try:
        cur = con.cursor()
        cur.execute(_to_tsql(sql).replace("?", "%s"), args)
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def rows(sysname: str, sql: str, *args) -> list[dict]:
    if _db_url(sysname).startswith("mssql"):
        return _mssql_rows(sysname, sql, args)
    with db(sysname) as con:
        return [dict(r) for r in con.execute(sql, args)]


def one(sysname: str, sql: str, *args) -> dict | None:
    r = rows(sysname, sql, *args)
    return r[0] if r else None


def max_log(sysname: str) -> int:
    return (one(sysname, "select coalesce(max(log_seq),0) m from if_log") or {}).get("m", 0)


def new_logs(sysname: str, since: int, if_no: str | None = None) -> list[dict]:
    sql = "select * from if_log where log_seq > ?"
    args: list = [since]
    if if_no:
        sql += " and if_no like ?"
        args.append(if_no + "%")
    return rows(sysname, sql + " order by log_seq", *args)


def show_logs(sysname: str, since: int, if_no: str | None = None) -> list[dict]:
    out = new_logs(sysname, since, if_no)
    for r in out:
        det = " ".join(f"{k}={str(v)[:140]}" for k, v in r.items() if k.endswith("_detail") and v and v != "서명 확인")
        say(f"    {sysname} if_log #{r['log_seq']} {r['if_no']} {r.get('if_key') or ''} HTTP {r.get('http_status')} {det}")
    return out


LOG: list[str] = []


def say(msg: str) -> None:
    LOG.append(msg)
    print(msg, flush=True)


def step(title: str) -> None:
    say(f"\n-- {title}")


# ---------------------------------------------------------------- 흐름

FLOWS: dict[int, tuple[str, callable]] = {}


def flow(n: int, title: str):
    def deco(fn):
        FLOWS[n] = (title, fn)
        return fn
    return deco


PJT1 = "HRS-260302-001"
STATE: dict = {}  # 흐름 사이에 넘기는 값(흐름 2는 흐름 1이 만든 작업지시를 쓴다). 파일에 남는다
RT: dict = {}  # 이번 실행에서만 쓰는 것(POP 단말 세션)
STATE_FILE = PLANT / ".live" / os.environ.get("PLANT_LIVE_STATE", "e2e_state.json")


def load_state() -> None:
    if STATE_FILE.is_file():
        STATE.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))


def save_state() -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(STATE, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def erp_item(item_no: str) -> dict:
    r = one("erp", "select item_seq, item_no, item_name from da_item where item_no = ?", item_no)
    if r is None:
        raise RuntimeError(f"ERP 품목 {item_no}이 없습니다.")
    return r


def erp_pjt_seq(pjt_no: str) -> int:
    return one("erp", "select pjt_seq from pj_project where pjt_no = ? order by pjt_seq desc", pjt_no)["pjt_seq"]


ERP_PLANNER = "170031"  # 오세훈(생산관리팀): 생산계획·작업지시, MES 배분
ERP_STOCK = "200031"  # 이하늘(구매팀): 프로젝트자재출고


def erp_setup_item(item: dict, routing_seq: int, wc_by_step: dict, wh_seq: int, dept_seq: int) -> None:
    """생산계획이 없던 호기 품목은 생산 기준정보(품목별 공정흐름·공정별 워크센터·생산품목)가 없다. 화면으로 넣는다(IF-MES-01 즉시).
    공정 순서마다 워크센터는 `wc_by_step`(순서 → 워크센터), 없는 순서는 첫 값."""
    erp = c("erp", ERP_PLANNER)
    seq = item["item_seq"]
    if not one("erp", "select 1 x from pd_item_routing where item_seq=?", seq):
        r = erp.save("pd/FrmWPDItemRouting", None, {"sheet1": [
            {"_state": "A", "item_seq": seq, "routing_seq": routing_seq, "is_default": True}]})
        say(f"  품목별공정흐름유형등록: {r.get('message')}")
    if not one("erp", "select 1 x from pd_item_proc_wc where item_seq=? and routing_seq=?", seq, routing_seq):
        steps = rows("erp", "select step_no from pd_routing_step where routing_seq=? order by step_no", routing_seq)
        r = erp.save("pd/FrmWPDItemProcWc", {"_state": "A", "item_seq": seq, "routing_seq": routing_seq}, {"sheet1": [
            {"_state": "A", "step_no": st["step_no"], "wc_seq": wc_by_step.get(st["step_no"], next(iter(wc_by_step.values()))),
             "is_default": True, "std_time_min": 2400} for st in steps]})
        say(f"  제품별공정별워크센터등록: {r.get('message')}")
    if not one("erp", "select 1 x from pd_site_item where item_seq=?", seq):
        r = erp.save("pd/FrmWPDSiteItem", None, {"sheet1": [
            {"_state": "A", "biz_unit_seq": 1, "item_seq": seq, "routing_seq": routing_seq, "prod_dept_seq": dept_seq,
             "in_wh_seq": wh_seq, "is_final_insp": False, "is_auto_in": False}]})
        say(f"  생산사업장별생산품목등록: {r.get('message')}")


@flow(1, "ERP 작업지시 → MES 배분·POP 실적 → ERP 실적·입고 → PMS 승인 → ERP 진척보고")
def flow1():
    # 가: 2호기 고압 증기 드럼(아직 생산계획이 없는 2호기 품목). WBS 4.8은 PMS에서 이미 완료(100%)라 PMS가 IF-PMS-06을 무시한다(정상).
    production_chain("flow1", unit_order=2, item_sfx="HPDR", wbs_order="4.8", routing_cd="HWELD",
                     drawing=("D-HRS260302-HPDR-001", "고압 증기 드럼 조립도"), title="2호기 고압 증기 드럼")
    # 나: 2호기 고압 헤더 조립체의 헤더 취부(WBS 4.5.2 "고압 모듈 조립(헤더 취부)", PMS에서 열린 작업)를 새 생산계획으로 → 승인 요청 → PM 승인 → IF-PMS-05.
    #     (3호기로 하려 했으나 용접재료의 프로젝트 재고가 2호기에만 있고 ERP 1차에는 호기 사이 대체 화면이 없어 MES가 project_mismatch로 막는다)
    production_chain("flow1c", unit_order=2, item_sfx="HPHD", wbs_order="4.5.2", routing_cd="HWELD",
                     drawing=("D-HRS260302-HPHD-001", "고압 헤더 조립체 조립도"), title="2호기 고압 헤더 취부")
    pms_approve_actual("flow1c")


def production_chain(sk: str, *, unit_order: int, item_sfx: str, wbs_order: str, routing_cd: str, drawing: tuple[str, str],
                     title: str, item_no: str | None = None) -> None:
    """ERP 생산계획·작업지시 → MES 배분 → ERP 자재출고 → MES 수령·대조·ITP → POP 용접 실적 → ERP 실적·(최종공정이면)생산입고 → IF-PMS-06.
    `item_no`를 주면 `{프로젝트}-0{호기}-{item_sfx}` 대신 그 품목을 만든다(흐름 5: 호기 납품품목)."""
    erp = c("erp", ERP_PLANNER)
    pjt_seq = erp_pjt_seq(PJT1)
    unit = one("erp", "select unit_seq, unit_no from pj_unit where pjt_seq=? and unit_order=?", pjt_seq, unit_order)
    item = erp_item(item_no or f"{PJT1}-0{unit_order}-{item_sfx}")
    wbs = one("erp", "select wbs_key, wbs_order, wbs_name from pj_wbs where pjt_seq=? and wbs_order=? and is_deleted=0", pjt_seq, wbs_order)
    routing = one("erp", "select routing_seq from pd_routing_type where routing_cd=?", routing_cd)
    proto = one("erp", "select in_wh_seq, prod_dept_seq from pd_site_item where item_seq=(select item_seq from da_item where item_no=?)",
                f"{PJT1}-02-HPHD")
    wc150 = one("erp", "select wc_seq from pd_workcenter where wc_cd='WC150'")["wc_seq"]
    wc170 = one("erp", "select wc_seq from pd_workcenter where wc_cd='WC170'")["wc_seq"]
    S = STATE.setdefault(sk, {})
    say(f"\n## {title}: WBS {wbs['wbs_order']} {wbs['wbs_name']}, 공정흐름 {routing_cd}")

    step(f"{sk} ① ERP 생산 기준정보(품목별 공정흐름·공정별 워크센터·생산품목) → IF-MES-01 즉시")
    m0 = max_log("mes")
    erp_setup_item(item, routing["routing_seq"], {10: wc150, 20: wc170}, proto["in_wh_seq"], proto["prod_dept_seq"])
    dispatch("erp")
    show_logs("mes", m0)

    step(f"{sk} ② ERP 주간생산계획입력: 새 계획 저장 → 일괄확정처리 → 작업지시생성 (IF-MES-02)")
    plan = one("erp", "select * from pd_plan where item_seq=? and pjt_seq=? and wbs_key=? order by plan_seq desc", item["item_seq"], pjt_seq,
               wbs["wbs_key"])
    if plan is None:
        r = erp.save("pd/FrmWPDPlan", None, {"sheet1": [{
            "_state": "A", "biz_unit_seq": 1, "item_seq": item["item_seq"], "routing_seq": routing["routing_seq"], "plan_qty": 1,
            "plan_start": "2027-01-19", "plan_end": "2027-01-29", "due_date": "2027-02-05", "prod_dept_seq": proto["prod_dept_seq"],
            "pjt_seq": pjt_seq, "unit_seq": unit["unit_seq"], "wbs_key": wbs["wbs_key"], "remark": f"실연동 점검(live_e2e {sk})"}]})
        say(f"  저장: {r.get('message')}")
        plan = one("erp", "select * from pd_plan where item_seq=? and pjt_seq=? and wbs_key=? order by plan_seq desc", item["item_seq"], pjt_seq,
               wbs["wbs_key"])
    say(f"  생산계획 {plan['plan_no']}")
    if not plan["is_confirmed"]:
        say("  " + erp.action("pd/FrmWPDPlan", "confirm", rows=[{"plan_seq": plan["plan_seq"]}])["message"])
    if not plan["is_wo_created"]:
        say("  " + erp.action("pd/FrmWPDPlan", "create_wo", rows=[{"plan_seq": plan["plan_seq"]}])["message"])
    wos = rows("erp", "select wo_seq, wo_no, step_no, is_last_proc, wc_seq from pd_workorder where plan_seq=? order by step_no", plan["plan_seq"])
    S.update({"plan_no": plan["plan_no"], "wo_nos": [w["wo_no"] for w in wos], "item_no": item["item_no"], "wbs_key": wbs["wbs_key"],
              "unit_no": unit["unit_no"], "pjt_no": PJT1})
    save_state()
    say(f"  작업지시 {[(w['wo_no'], w['step_no'], '최종' if w['is_last_proc'] else '') for w in wos]}")
    m0 = max_log("mes")
    dispatch("erp")
    show_logs("mes", m0, "IF-MES-02")
    weld_wo = next(w for w in wos if w["wc_seq"] == wc150)  # 이 점검은 용접 공정 작업지시를 POP으로 끝낸다
    S["weld_wo_no"] = weld_wo["wo_no"]

    step(f"{sk} ③ MES 작업지시배분(02-02): 용접 작업지시를 용접 1작업장 A반에, 대표 용접사 박서준")
    mes = c("mes", ERP_PLANNER)
    mw = {w["erp_wo_no"]: w for w in mes_wos(S["wo_nos"])}
    say(f"  MES 접수: {list(mw.values())}")
    wcm = one("mes", "select wc_seq from md_workcenter where wc_cd='WC150'")["wc_seq"]
    crew = one("mes", "select crew_seq, leader_worker_seq from md_crew where crew_cd='WC150-A'")
    w = mw[weld_wo["wo_no"]]
    if w["status"] == "접수":
        q = mes.query("wo/02-02", {"plant_seq": 1}, key={"wo_seq": w["wo_seq"]})
        head = dict(q["head"] or {})
        head.update({"_state": "U", "disp_wc_seq": wcm, "crew_seq": crew["crew_seq"], "plan_start": "2027-01-18", "plan_end": "2027-01-22",
                     "plan_shift": mes_code("2505", "주간"), "dispatch_note": "실연동 점검"})
        r = mes.save("wo/02-02", head, {"assign": [{"_state": "A", "worker_seq": crew["leader_worker_seq"],
                                                     "role": mes_code("2506", "용접사"), "is_lead": True}]})
        say(f"  배분 {w['erp_wo_no']}: {r.get('message')}")
    S["mes_wo_seq"] = w["wo_seq"]
    save_state()

    step(f"{sk} ④ ERP 프로젝트자재출고: 용접 작업지시 앞으로 강판 SA-516 1 (IF-MES-09)")
    if not S.get("out_no"):
        S["out_no"] = erp_issue(ERP_STOCK, pjt_seq, None, "PL-SA516G70-P1", 1, wo_seq=weld_wo["wo_seq"], wbs_key=wbs["wbs_key"],
                                note=f"실연동 점검({sk})")
        save_state()
    m0 = max_log("mes")
    dispatch("erp")
    show_logs("mes", m0, "IF-MES-09")

    step(f"{sk} ⑤ MES POP(용접 1작업장 A반 단말): 박서준 로그인 → 자재 수령·식별표·용해번호 대조 (IF-MES-05 ①)")
    pop = pop_terminal()
    S["tags"] = mes_receive_and_verify(pop, S["out_no"])
    save_state()

    step(f"{sk} ⑥ MES ITP관리(05-02): ITP 작성 → 검토 요청 → 승인 → 공인검사원 검토 기록(→ 발주처 승인 기록)")
    mes_itp_confirm(S["plan_no"])

    step(f"{sk} ⑦ MES POP: 생산품목 선택 → 실적 시작 → 자재투입 → 이음일람표·취부·패스·용접 완료 → 자주검사 → 종료(양품 1, 공정완료)")
    mwo = S["mes_wo_seq"]
    pop.pop("POST", "pp/select", {"wo_seq": mwo})
    res = one("mes", "select result_seq, result_no, status from pp_result where wo_seq=? order by result_seq desc", mwo)
    if res is None:
        try:
            st = pop.pop("POST", "pp/results/start", {"wo_seq": mwo})
        except ApiFail as e:  # 조업 시간 밖이면 MES가 잔업 확인을 묻는다(409 confirm_required). 화면의 [예]와 같이 확인을 실어 다시 부른다
            if "confirm_required" not in str(e) or "overtime" not in str(e):
                raise
            say("  조업 시간 밖: 잔업으로 시작(확인)")
            st = pop.pop("POST", "pp/results/start", {"wo_seq": mwo, "confirm_overtime": True})
        say(f"  시작: 실적 {st.get('result_no') or st.get('result_seq')}")
        res = one("mes", "select result_seq, result_no, status from pp_result where wo_seq=? order by result_seq desc", mwo)
    rseq = res["result_seq"]
    inp = pop.pop("GET", f"mt/inputs?wo={mwo}")
    if not inp["inputs"]:
        cand = inp["candidates"]
        for x in [x for x in cand if x.get("tag_no") in S["tags"] and x["can_input"]][:1]:  # 대조한 식별표
            a = pop.pop("POST", "mt/inputs", {"wo_seq": mwo, "result_seq": rseq, "src": {"tag_seq": x["tag_seq"]},
                                              "qty": str(x.get("remain_qty") or 1)})
            say(f"  투입: 식별표 {x['tag_no']} (투입 {a['input_seq']})")
    if mes_code_name(res["status"]) == "작업중":
        joint = mes_weldmap(weld_wo["wo_no"], S["tags"][-1], *drawing)
        mes_weld_joint(pop, mwo, joint)
        mes_self_check(pop, mwo)
        chk = pop.pop("GET", f"pp/proc-done-check?wo={mwo}&result={rseq}")
        say(f"  공정완료 판정: ok={chk['ok']} {chk['reasons']}")
        cl = pop.pop("POST", f"pp/results/{rseq}/close", {"good_qty": "1", "bad_qty": "0", "is_proc_done": True, "remark": "실연동 점검"})
        say(f"  종료: {cl.get('result', {}).get('status_name')}")
    r = one("mes", "select result_no, good_qty, is_proc_done from pp_result where result_seq=?", rseq)
    S["result_no"] = r["result_no"]
    save_state()
    say(f"  MES 실적 {r}, 작업지시 {mes_wos([weld_wo['wo_no']])}")

    step(f"{sk} ⑧ MES 송신(IF-MES-03·04·06·05·07) → ERP 반영")
    e0 = max_log("erp")
    dispatch("mes")
    show_logs("erp", e0)
    say(f"  ERP 실적: {rows('erp', 'select result_no, good_qty, is_proc_done, in_status, is_canceled from pd_work_result where result_no=?', r['result_no'])}")
    say(f"  ERP 작업지시: {rows('erp', 'select wo_no, status, good_qty_sum, is_proc_done from pd_workorder where wo_no=?', weld_wo['wo_no'])}")

    if weld_wo["is_last_proc"]:
        step(f"{sk} ⑨ ERP 생산입고대기조회 → [생산입고입력] Jump → 저장 (최종공정 작업지시 완료 판정)")
        if not one("erp", "select 1 x from pd_prod_in_row x join pd_work_result w on w.result_seq=x.result_seq where w.result_no=?", r["result_no"]):
            wait = erp.query("pd/FrmWPDProdInWait", {"biz_unit_seq": 1})["sheets"]["list"]["rows"]
            mine = [x for x in wait if x["result_no"] == r["result_no"]]
            say(f"  입고대기: {[(x['result_no'], x.get('wait_qty'), x.get('open_ncr_cnt')) for x in mine]}")
            init = erp.jump("pd/FrmWPDProdInWait", "to_prod_in", mine)["init"]
            head = {**init["head"], "_state": "A", "remark": f"실연동 점검({sk})"}
            say("  " + erp.save("pd/FrmWPDProdIn", head, {"items": [{**x, "_state": "A"} for x in init["sheets"]["items"]]})["message"])
        say(f"  ERP 작업지시: {rows('erp', 'select wo_no, status, good_qty_sum from pd_workorder where wo_no=?', weld_wo['wo_no'])}")

    step(f"{sk} ⑩ ERP 송신 IF-PMS-06(제작 실적)·IF-MES-02(완료) → PMS·MES")
    p0, m0 = max_log("pms"), max_log("mes")
    dispatch("erp")
    show_logs("pms", p0, "IF-PMS-06")
    show_logs("mes", m0)
    say(f"  PMS 받은 실적: {rows('pms', 'select notice_no, rate_raw, rate, wo_done, wo_total, result_cd from wk_erp_actual where task_key=? order by notice_no', wbs['wbs_key'])}")
    say(f"  MES 작업지시: {mes_wos(S['wo_nos'])}")


INSPECTOR, INSP_TERM = "210044", "POP-P1-009"  # 최유진(검사원), 비파괴검사실 단말(자기 작업반)


def pop_inspector() -> PopClient:
    if "insp" not in RT:
        p = PopClient(INSP_TERM, MES_ADMIN)
        p.login_worker(INSPECTOR)
        RT["insp"] = p
    return RT["insp"]


@flow(2, "MES 검사(합격·불합격)·부적합 → IF-MES-07 → ERP 품질 → 밤 배치 IF-PMS-08 → PMS 검사·부적합·이슈")
def flow2():
    S1 = STATE["flow1c"]
    S = STATE.setdefault("flow2", {})
    w = one("mes", "select wo_seq, erp_wo_no from wo_workorder where erp_wo_no=?", S1["weld_wo_no"])
    joint = one("mes", "select joint_seq, joint_no from wd_joint where wo_seq=? and is_void=0", w["wo_seq"])
    say(f"  대상: 흐름 1의 작업지시 {w['erp_wo_no']}(2호기 헤더 취부 용접), 이음 {joint['joint_no']}")
    insp = pop_inspector()

    step("2-1 MES POP 순회검사(P05-03, 검사원 최유진): 중물 합격 1건, 종물 불합격 1건")
    if not S.get("pass_insp"):
        S["pass_insp"] = mes_inspect(insp, w["wo_seq"], "순회", "중물", "합격")["insp_no"]
        save_state()
    if not S.get("fail_insp"):
        res = mes_inspect(insp, w["wo_seq"], "순회", "종물", "불합격", note="용접부 언더컷 깊이 0.8mm(허용 0.5mm 초과)")
        S["fail_insp"], S["open_ncr"] = res["insp_no"], res.get("open_ncr")
        save_state()

    step("2-2 MES 부적합 발행(P05-07): 불합격 검사에서 부적합 보고")
    if not S.get("ncr_no"):
        fi = one("mes", "select insp_seq from qi_insp where insp_no=?", S["fail_insp"])
        ctx = dict(S.get("open_ncr") or {"channel": "POP", "wo_seq": w["wo_seq"], "src": "QI"})
        ctx["found_insp_seq"] = fi["insp_seq"]
        form = insp.pop("POST", "nc/ncrs/form", {"ctx": ctx})  # 화면처럼 확정 응답의 open_ncr 맥락 그대로 연다(확정이 만든 초안이 existing)
        if not form.get("targets") or form.get("error"):
            ctx["targets"] = [{"target_kind": "이음", "joint_seq": joint["joint_seq"]}]
            form = insp.pop("POST", "nc/ncrs/form", {"ctx": ctx})
        say(f"  발행 창: 대상 {form.get('target_text')} 결함 작업지시 {form.get('defect_wo')} 오류 {form.get('error')} 버튼 {form.get('buttons')}")
        dt = next((d for d in form["defect_types"] if "언더컷" in d["defect_type_name"]), form["defect_types"][0])
        dc = form["defect_causes"][0]
        r = insp.pop("POST", "nc/ncrs", {"ctx": form["ctx"], "act": "발행", "defect_type_seq": dt["defect_type_seq"],
                                         "defect_cause_cd": dc["defect_cause_cd"], "content": f"{S['fail_insp']} {joint['joint_no']} 언더컷 0.8mm",
                                         "found_via": "검사", "proposed_disp": "보수"})
        say(f"  {r['message']} ({r.get('status_name')} / {r.get('detail_step_name')}, 대상 {r.get('target_text')})")
        S["ncr_no"] = r["ncr_no"]
        save_state()

    step("2-3 MES 송신 IF-MES-07(검사·부적합) → ERP 품질")
    e0 = max_log("erp")
    dispatch("mes")
    show_logs("erp", e0)
    say(f"  ERP 공정검사: {rows('erp', 'select mes_insp_no, insp_item_seq, item_judge, insp_judge, ncr_seq, wo_seq from qc_proc_insp where mes_insp_no in (?, ?)', S['pass_insp'], S['fail_insp'])}")
    say(f"  ERP 부적합: {rows('erp', 'select ncr_no, status, disp_kind, disp_confirmed, wo_seq, unit_seq, wbs_key from qc_ncr where ncr_no=?', S['ncr_no'])}")

    step("2-4 ERP 밤 배치 IF-PMS-08.QC.DAILY → PMS 검사·부적합·이슈")
    p0 = max_log("pms")
    live_run("erp", "job", "IF-PMS-08.QC.DAILY")
    dispatch("erp")
    show_logs("pms", p0, "IF-PMS-08")
    say(f"  PMS 검사: {rows('pms', 'select insp_no, judge_raw, task_key, ncr_no, last_batch_id from mf_insp where insp_no in (?, ?)', S['pass_insp'], S['fail_insp'])}")
    say(f"  PMS 부적합: {rows('pms', 'select ncr_no, status_raw, is_open, task_key, issue_seq, gr_blocker, last_batch_id from mf_ncr where ncr_no=?', S['ncr_no'])}")
    n = one('pms', 'select issue_seq from mf_ncr where ncr_no=?', S['ncr_no'])
    if n and n['issue_seq']:
        say(f"  PMS 이슈: {one('pms', 'select issue_no, title, status_cd, severity_cd, is_gr_blocker from is_issue where issue_seq=?', n['issue_seq'])}")


@flow(3, "ERP 프로젝트자재출고(프로젝트 재고)·출고취소 → IF-MES-09 → MES 자재 수령·식별(성적서 파일 조회)")
def flow3():
    if not STATE.get("flow4", {}).get("rework_wo_no"):
        raise RuntimeError("흐름 4(재작업지시)가 끝나지 않았습니다. 순서대로 1 2 4 3을 돌리십시오.")
    S = STATE.setdefault("flow3", {})
    pjt_seq = erp_pjt_seq(PJT1)
    unit = one("erp", "select unit_seq, unit_no from pj_unit where pjt_seq=? and unit_order=2", pjt_seq)

    step("3-1 ERP 프로젝트자재출고: 2호기 보일러 튜브(SA-210 A1) 2 — 재작업지시 앞으로")
    rw = STATE.get("flow4", {}).get("rework_wo_no")
    wo = one("erp", "select wo_seq from pd_workorder where wo_no=?", rw) if rw else None
    if not S.get("out_no"):
        S["out_no"] = erp_issue(ERP_STOCK, pjt_seq, unit["unit_seq"], "RM-TB-210A1-3832", 2, wo_seq=wo["wo_seq"] if wo else None,
                                note="실연동 점검(흐름 3)")
        save_state()
    lot = one("erp", "select l.lot_no, l.heat_no, l.mill_cert_no, l.attach_group_seq from pj_mat_out o join pj_mat_out_row r on r.out_seq=o.out_seq "
                     "join lg_lot l on l.lot_seq=r.lot_seq where o.out_no=?", S["out_no"])
    say(f"  출고 {S['out_no']}: Lot {lot}")
    if not lot["attach_group_seq"]:
        say("  이 Lot에는 자재성적서 파일이 없다(수입검사입력의 성적서첨부로 올린다). 본문의 files는 빈 목록이고 MES는 종이 성적서 사진으로 대조한다")

    step("3-2 ERP 출고취소: 취소해 볼 출고를 하나 더 만들어 MES에 보낸 뒤 그 행을 삭제 (IF-MES-09 구분 출고취소)")
    if not S.get("cancel_out_no"):
        S["cancel_out_no"] = erp_issue(ERP_STOCK, pjt_seq, unit["unit_seq"], "RM-TB-210A1-3832", 1, wo_seq=wo["wo_seq"] if wo else None,
                                       note="실연동 점검(흐름 3, 출고취소용)")
        save_state()
        dispatch("erp")  # 출고 통지를 먼저 MES에 보낸다
        pop0 = pop_terminal()
        mes_receive_and_verify(pop0, S["cancel_out_no"])  # 수령·식별표까지 만들어 두어야 취소 때 식별표가 무효가 되는지 볼 수 있다
    CANCEL = S["cancel_out_no"]
    dup = one("erp", "select o.out_seq, o.updated_at, r.serl from pj_mat_out o join pj_mat_out_row r on r.out_seq=o.out_seq where o.out_no=?", CANCEL)
    if dup:
        erp = c("erp", ERP_STOCK)
        q = erp.query("pj/FrmWPJMatOut", {}, key={"out_seq": dup["out_seq"]})
        row = next(x for x in q["sheets"]["items"]["rows"] if x["serl"] == dup["serl"])
        say("  " + erp.save("pj/FrmWPJMatOut", {**q["head"], "_state": "U"}, {"items": [{**row, "_state": "D"}]})["message"])

    step("3-3 ERP 송신 IF-MES-09 → MES 출고 통지·수령")
    e0, m0 = max_log("erp"), max_log("mes")
    dispatch("erp")
    show_logs("mes", m0, "IF-MES-09")
    say(f"  MES 출고 통지: {rows('mes', 'select erp_out_no, erp_out_serl, seq_no, erp_wo_no, unit_no, lot_no, heat_no, qty, file_count, recv_status from mt_issue where erp_out_no in (?, ?)', S['out_no'], CANCEL)}")
    say(f"  MES 식별표(취소된 출고): {rows('mes', 'select tag_no, status, remain_qty, void_reason from mt_idtag where issue_seq in (select issue_seq from mt_issue where erp_out_no=?)', CANCEL)}")
    show_logs("erp", e0)

    step("3-4 MES POP 자재식별: ERP 성적서 사본 가져오기(SY.ATTACH.FETCH) → 수령 → 식별표 → 용해번호 대조 → IF-MES-05 ① → ERP Lot 대조")
    pop = pop_terminal()
    S["tags"] = mes_receive_and_verify(pop, S["out_no"])
    save_state()
    e0 = max_log("erp")
    dispatch("mes")
    show_logs("erp", e0, "IF-MES-05")
    say(f"  ERP Lot: {one('erp', 'select lot_no, heat_checked, mes_verify_result, mes_tag_no, mes_out_seq, mes_out_serl from lg_lot where lot_no=?', lot['lot_no'])}")


SALES = "220018"  # 1호기 거래명세서를 만든 사람


DELIV_UNIT = 2  # 흐름 5가 출고·출고취소해 보는 호기(2호기: 납품예정 2027-03-31, 세금계산서가 없다)


def deliv_candidates() -> list[dict]:
    """잔량이 있는 납품품목과 그 호기 납품품목 품목의 프로젝트·호기 재고(창고별 합이 가장 큰 곳)."""
    return rows("erp", "select d.pjt_seq, d.serl, d.unit_seq, u.unit_no, u.unit_order, d.item_seq, i.item_no, i.is_stock, d.qty - d.deliv_qty rest, "
                       "(select coalesce(sum(s.qty),0) from lg_stock s where s.item_seq=d.item_seq and s.pjt_seq=d.pjt_seq and s.unit_seq=d.unit_seq) stock, "
                       "(select s.wh_seq from lg_stock s where s.item_seq=d.item_seq and s.pjt_seq=d.pjt_seq and s.unit_seq=d.unit_seq "
                       " group by s.wh_seq order by sum(s.qty) desc limit 1) wh_seq "
                       "from pj_deliv_item d join pj_unit u on u.unit_seq=d.unit_seq join da_item i on i.item_seq=d.item_seq "
                       "where d.qty > d.deliv_qty order by u.unit_order")


def show_pms_unit(unit_no: str, label: str) -> None:
    """PMS 호기(`mf_unit`)의 납품·납기 판정 칸. 판정 코드는 PMS 코드표 이름을 곁들인다."""
    r = rows("pms", "select erp_unit_no, deliv_plan_date, ship_status, deliv_date, deliv_inv_no, base_due_date, judge_ship_date, "
                    "judge_float_days, due_judge_cd, judged_at from mf_unit where erp_unit_no=?", unit_no)
    for x in r:
        nm = one("pms", "select code_name from sy_code where code_cd=?", x["due_judge_cd"]) if x.get("due_judge_cd") else None
        x["due_judge"] = (nm or {}).get("code_name")
    say(f"  PMS 호기({label}): {r}")


@flow(5, "ERP 프로젝트거래명세서 출고·출고취소 → IF-PMS-09 → PMS 호기 납품·납기 판정")
def flow5():
    """2호기 납품품목을 거래명세서로 출고 → IF-PMS-09(출고) → PMS 호기 납품·납기 판정 → 출고취소 →
    IF-PMS-09(출고취소) → PMS 되돌림. 세금계산서는 만들지 않는다(세금계산서가 걸리면 출고취소가 막힌다. 1호기가 그 경우라 5-6에서 막히는 것만 본다).
    납품품목 `HRS-260302-001`은 재고관리 품목이 아니라(`da_item.is_stock = 0`) 생산 없이 출고한다. 재고관리 품목이고 재고가 모자랄 때만
    흐름 안에서 생산한다. 흐름이 끝나면 2호기는 납품 전으로 돌아가고 출고취소된 거래명세서가 시험용 DB에 남는다."""
    S = STATE.setdefault("flow5", {})
    erp = c("erp", SALES)

    step("5-1 납품할 호기 찾기: 2호기 납품품목의 잔량과 그 품목의 프로젝트·호기 재고")
    cand = deliv_candidates()
    say(f"  잔량 있는 납품품목: {[(x['unit_no'], x['item_no'], x['rest'], x['stock']) for x in cand]}")
    d = next((x for x in cand if x["unit_order"] == DELIV_UNIT), None)
    if d is None and not S.get("inv_no"):
        raise RuntimeError(f"{DELIV_UNIT}호기 납품품목에 잔량이 없습니다(이미 납품했거나 납품품목이 없다).")
    if d is not None and not d["is_stock"]:
        # 호기 납품품목(프로젝트 완제품 `HRS-260302-001`)은 재고관리 품목이 아니다(`da_item.is_stock = 0`): 거래명세서 출고는 원장에만
        # 남고 현재고를 보지 않는다(1호기 시연 출고와 같다). 창고는 시연 seed `d80_sales.py`처럼 P1 제품창고.
        d["wh_seq"] = one("erp", "select wh_seq from da_wh where wh_cd='P1-FG'")["wh_seq"]
        say(f"  {d['unit_no']} 납품품목 {d['item_no']}은 재고관리 품목이 아니라 생산 없이 출고한다(창고 P1-FG)")
    elif d is not None and d["stock"] < d["rest"] and not S.get("inv_no"):
        step(f"5-2 {d['unit_no']} 납품품목 {d['item_no']}의 재고가 없다({d['stock']}) → 흐름 안에서 생산: 생산계획·작업지시 → MES 실적 → ERP 생산입고")
        production_chain("flow5p", unit_order=DELIV_UNIT, item_sfx="DELIV", item_no=d["item_no"], wbs_order="4.5.2", routing_cd="HWELD",
                         drawing=("D-HRS260302-U02-001", "2호기 HRSG 납품 조립도"), title=f"{d['unit_no']} 납품품목 생산(흐름 5)")
        d = next(x for x in deliv_candidates() if x["unit_order"] == DELIV_UNIT)
        say(f"  생산 뒤 재고: {d['stock']} (창고 {d['wh_seq']})")
        if d["stock"] < d["rest"]:
            raise RuntimeError(f"{d['unit_no']} 납품품목 재고가 아직 모자랍니다({d['stock']} < {d['rest']}).")

    step("5-3 ERP 납품예정내역조회 → [프로젝트거래명세서] Jump → 저장")
    if not S.get("inv_no"):
        init = erp.jump("pj/FrmWPJDelivPlanList", "to_invoice", [{"pjt_seq": d["pjt_seq"], "serl": d["serl"]}])["init"]
        keep_cd = ("local_cd", "out_kind_cd", "consign_cd", "sales_point_cd", "curr_cd")  # 시연 seed `d80_sales.py`와 같은 칸만 보낸다
        head = {k: v for k, v in init["head"].items() if not k.endswith("_nm") and (not k.endswith("_cd") or k in keep_cd)}
        head.update({"_state": "A", "inv_date": erp.user["today"]})  # 거래명세서일 = 시연 기준일(출고일·납품일이 된다)
        items = [{k: v for k, v in x.items() if not k.endswith("_nm")} | {"_state": "A", "wh_seq": d["wh_seq"]}
                 for x in init["sheets"]["items"]]
        r = erp.save("pj/FrmWPJInvoice", head, {"items": items})
        say(f"  {r.get('message')}")
        inv = one("erp", "select inv_seq, inv_no from sl_pjt_invoice where inv_seq=?", r["key"]["inv_seq"])
        S.update({"inv_seq": inv["inv_seq"], "inv_no": inv["inv_no"], "unit_no": d["unit_no"]})
        save_state()
    say(f"  거래명세서 {S['inv_no']} ({S['unit_no']})")
    show_pms_unit(S["unit_no"], "출고 전")

    def ship(label: str) -> None:
        p0 = max_log("pms")
        st, res = erp.req("POST", erp.prefix("pj/FrmWPJInvoice") + "/actions/ship", {"key": {"inv_seq": S["inv_seq"]}}, ok=())
        say(f"  [{label}] HTTP {st}: {res.get('message') if isinstance(res, dict) else res}")
        if st != 200:
            raise RuntimeError(f"{label}이 막혔습니다: {res}")
        say(f"  ERP 거래명세서·호기: {one('erp', 'select inv_no, is_shipped, shipped_at from sl_pjt_invoice where inv_seq=?', S['inv_seq'])} "
            f"{one('erp', 'select unit_no, is_delivered, deliv_date from pj_unit where unit_no=?', S['unit_no'])}")
        dispatch("erp")
        show_logs("pms", p0, "IF-PMS-09")

    shipped = (one("erp", "select is_shipped from sl_pjt_invoice where inv_seq=?", S["inv_seq"]) or {}).get("is_shipped")
    step("5-4 [출고/취소] 출고 → IF-PMS-09(출고) → PMS 호기 납품·납기 판정")
    if not shipped and not S.get("cancel_done"):
        ship("출고")
        S["ship_done"] = True
        save_state()
        live_run("pms", "job", "MF.DAILY", quiet=True)  # 제조 일일 점검(납기 판정 다시 보기). 받는 처리도 바로 판정한다
        show_pms_unit(S["unit_no"], "출고 뒤")
    step("5-5 [출고/취소] 출고취소 → IF-PMS-09(출고취소) → PMS 호기 되돌림")
    shipped = (one("erp", "select is_shipped from sl_pjt_invoice where inv_seq=?", S["inv_seq"]) or {}).get("is_shipped")
    if shipped:
        ship("출고취소")
        S["cancel_done"] = True
        save_state()
        live_run("pms", "job", "MF.DAILY", quiet=True)
    show_pms_unit(S["unit_no"], "출고취소 뒤")

    step("5-6 세금계산서가 걸린 1호기 거래명세서의 출고취소는 막힌다(409)")
    inv1 = one("erp", "select inv_seq from sl_pjt_invoice where inv_no='202612150001'")
    st, res = erp.req("POST", erp.prefix("pj/FrmWPJInvoice") + "/actions/ship", {"key": {"inv_seq": inv1["inv_seq"]}}, ok=())
    say(f"  HTTP {st}: {res.get('message') if isinstance(res, dict) else res}")
    if st == 200:  # 막히지 않았으면 바로 다시 출고해 되돌린다
        erp.req("POST", erp.prefix("pj/FrmWPJInvoice") + "/actions/ship", {"key": {"inv_seq": inv1["inv_seq"]}})
        raise RuntimeError("세금계산서가 걸린 1호기 거래명세서의 출고취소가 막히지 않았습니다(다시 출고해 되돌렸다).")


ERP_PM = "070002"  # 배성훈(사업관리본부장): 프로젝트 확정권한(완료처리·완료취소)


def erp_project_action(pjt_no: str, aid: str, **params) -> tuple[int, dict]:
    erp = c("erp", ERP_PM)
    pjt = one("erp", "select pjt_seq from pj_project where pjt_no=? order by pjt_seq desc", pjt_no)
    body = {"rows": [{"pjt_seq": pjt["pjt_seq"]}]}
    if params:
        body["params"] = {"done_date": erp.user["today"], "done_by": erp.user["emp_seq"], **params}
    return erp.req("POST", erp.prefix("pj/FrmWPJProjectDone") + f"/actions/{aid}", body, ok=())


def pms_project(pjt_no: str) -> dict | None:
    return one("pms", "select p.erp_pjt_no, c.code_name status from pj_project p left join sy_code c on c.code_cd=p.status_cd where p.erp_pjt_no=?",
               pjt_no)


@flow(6, "ERP 프로젝트 완료처리 → IF-PMS-03 동기 호출(PMS 거부·수락)")
def flow6():
    step("6-1 거부: 게이트가 열린 P1(HRS-260302-001)을 완료처리 → PMS 409(GATE_OPEN·APPROVAL_PENDING) → ERP 화면 응답·보냄 기록")
    no = PJT1  # PMS에서 게이트를 가진 프로젝트는 P1뿐이다(나머지는 작업 1개·게이트 없음이라 PMS가 받아들인다)
    e0, p0 = max_log("erp"), max_log("pms")
    st, res = erp_project_action(no, "done", done_note="실연동 점검: 거부 확인", force=True)
    say(f"  ERP HTTP {st}: {res.get('message')}")
    show_logs("erp", e0, "IF-PMS-03")
    show_logs("pms", p0, "IF-PMS-03")
    say(f"  ERP 상태 {one('erp', 'select status_cd from pj_project where pjt_no=?', no)}, PMS {pms_project(no)}")
    if st == 200 and "완료" in (res.get("message") or "") and "못" not in res.get("message", ""):
        say("  (PMS가 받아들였다 — 시연 자료를 되돌리려고 완료취소)")
        st, res = erp_project_action(no, "undo_done")
        say(f"  완료취소 HTTP {st}: {res.get('message')}")
        dispatch("erp")

    step("6-2 수락: 이미 끝난 프로젝트(남부발전 HRS-250602-001)를 [완료취소](대기열) → [완료처리](동기) → PMS 종료")
    no = "HRS-250602-001"
    e0, p0 = max_log("erp"), max_log("pms")
    say(f"  지금 ERP {one('erp', 'select status_cd from pj_project where pjt_no=?', no)}, PMS {pms_project(no)}")
    st, res = erp_project_action(no, "undo_done")
    say(f"  완료취소 HTTP {st}: {res.get('message')}")
    dispatch("erp")
    say(f"  ERP {one('erp', 'select status_cd from pj_project where pjt_no=?', no)}, PMS {pms_project(no)}")
    st, res = erp_project_action(no, "done", done_note="실연동 점검: 수락 확인", force=True)
    say(f"  완료처리 HTTP {st}: {res.get('message')}")
    show_logs("erp", e0, "IF-PMS-03")
    show_logs("pms", p0, "IF-PMS-03")
    say(f"  ERP {one('erp', 'select status_cd, done_date from pj_project where pjt_no=?', no)}, PMS {pms_project(no)}")


@flow(7, "PMS 일정 수정 → 새 기준 계획(BL02) 저장 → IF-PMS-04 → ERP WBS 반영 → ERP [WBS가져오기]")
def flow7():
    S = STATE.setdefault("flow7", {})
    pm = c("pms", PMS_PM)
    pjt = one("pms", "select pjt_seq from pj_project where erp_pjt_no=?", PJT1)["pjt_seq"]
    target = "4.9.1"  # [3호기] 고압 튜브 벤딩·핀 가공(아직 시작 전): 계획 시작을 이틀 늦춘다
    bls = rows("pms", "select bl_no from wb_baseline where pjt_seq=? order by bl_no", pjt)
    say(f"  지금 기준선: {[b['bl_no'] for b in bls]}")

    if not S.get("bl_no"):
        step("7-1 PMS 02-06 작업(WBS·간트): 편집 잠금 → 4.9.1 계획 시작 +2일 → 저장 → 잠금 해제")
    if not S.get("bl_no") and not S.get("shifted"):
        sid = "live-e2e-" + __import__("secrets").token_hex(4)
        pm.action("pj/02-06", "lock_acquire", key={"pjt_seq": pjt}, params={"session_id": sid, "take_over": True})
        try:
            q = pm.query("pj/02-06", {"pjt_seq": pjt})
            tasks = [r for r in q["sheets"]["tasks"]["rows"] if (r.get("task_type_cd") or r.get("task_type")) not in ("PROJECT",)
                     and r.get("wbs_no")]
            t = next(r for r in tasks if r["wbs_no"] == target)
            from datetime import date, timedelta
            old = (t["plan_from"], t["plan_to"])
            t["plan_from"] = (date.fromisoformat(str(t["plan_from"])[:10]) + timedelta(days=2)).isoformat()
            t.pop("plan_days", None)
            r = pm.action("pj/02-06", "save_wbs", key={"pjt_seq": pjt}, rows=tasks,
                          params={"session_id": sid, "deps": q["sheets"]["deps"]["rows"]})
            res = r.get("result") or {}
            say(f"  {target} 계획 {old} → 시작 {t['plan_from']}: {r.get('message')} (수정 {res.get('updated')}, 경고 {res.get('warnings')})")
            S['shifted'] = t['plan_from']
            save_state()
        finally:
            pm.action("pj/02-06", "lock_release", key={"pjt_seq": pjt}, params={"session_id": sid})

    if not S.get("bl_no"):
        step("7-2 PMS 02-09 변경계획 저장(새 기준선) → IF-PMS-04 통지")
        chk = pm.query("pj/02-09", {"pjt_seq": pjt, "kind": "변경"})
        say(f"  점검: {[(x['level'], x['code'], x['message']) for x in chk['sheets']['checks']['rows']]}")
        r = pm.save("pj/02-09", {"pjt_seq": pjt, "kind": "변경", "bl_no": "", "description": "실연동 점검: 3호기 벤딩 착수 이틀 늦춤",
                                 "reason_cd": "기타", "reason_text": "실연동 점검(live_e2e 흐름 7)"})
        S["bl_no"] = r["key"]["bl_no"]
        save_state()
        say(f"  {r['message']} ({S['bl_no']})")

    step("7-3 PMS 송신 IF-PMS-04 → ERP WBS")
    e0 = max_log("erp")
    dispatch("pms")
    show_logs("erp", e0, "IF-PMS-04")
    erp_pjt = erp_pjt_seq(PJT1)
    say(f"  ERP WBS: {one('erp', 'select baseline_no, wbs_order, plan_from, plan_to from pj_wbs where pjt_seq=? and wbs_order=? and is_deleted=0', erp_pjt, target)}")

    step("7-4 ERP 프로젝트WBS등록 [WBS가져오기](IF-PMS-04 동기 GET)")
    erp = c("erp", ERP_PM)
    q = erp.query("pj/FrmWPJWbs", {"pjt_seq": erp_pjt})
    e0 = max_log("erp")
    r = erp.action("pj/FrmWPJWbs", "import", cond={"pjt_seq": erp_pjt}, head=q.get("head"))
    say(f"  {r.get('message')}")
    show_logs("erp", e0, "IF-PMS-04")


ORG_ADMIN = "120015"  # 서동민(ERP 관리자 그룹: 부서등록 rw). 시연 결재선과 무관한 사람
HR_USER = "120024"  # 백다은(인사팀 인사 담당, ERP `인사` 그룹: 인사발령입력·사원등록 rw)
MOVE_EMP = "190027"  # 박서준(용접팀): 사내전화 1631이 그룹웨어 조직도에 보이는 사람. 사내전화 변경을 흘린다


def org_state(dept_cd: str, emp_no: str) -> None:
    say(f"  ERP: {one('erp', 'select dept_cd, dept_name, sort_order from da_dept where dept_cd=?', dept_cd)}")
    say(f"  PMS: {one('pms', 'select dept_cd, dept_name, sort_no from sy_dept where dept_cd=?', dept_cd)}")
    say(f"  MES: {one('mes', 'select * from md_dept where dept_cd=?', dept_cd)}")
    say(f"  그룹웨어: {one('gw', 'select * from og_dept where dept_cd=?', dept_cd)}")
    say(f"  사원 {emp_no}: ERP {one('erp', 'select d.dept_cd, e.office_tel from hr_emp e join da_dept d on d.dept_seq=e.dept_seq where e.emp_no=?', emp_no)}"
        f" / 그룹웨어 {one('gw', 'select * from og_emp where emp_no=?', emp_no)}")


@flow(8, "ERP 조직 변경(부서등록 저장, 사원 발령) → IF-PMS-01·IF-MES-01·IF-GW-01 즉시 → PMS·MES·그룹웨어")
def flow8():
    S = STATE.setdefault("flow8", {})
    erp = c("erp", ORG_ADMIN)
    dept_cd = "D130"  # 정보보안팀
    d = one("erp", "select dept_seq, dept_name from da_dept where dept_cd=?", dept_cd)
    S.setdefault("orig_name", d["dept_name"])
    save_state()

    def save_dept(name: str) -> None:
        q = erp.query("sy/FrmWSYDept", {"biz_unit_seq": 1}, key={"node_key": f"D:{d['dept_seq']}"}, **{"from": "tree"})
        row = next(x for x in q["sheets"]["dept"]["rows"] if x["dept_cd"] == dept_cd)
        say("  " + erp.save("sy/FrmWSYDept", None, {"dept": [{**row, "_state": "U", "dept_name": name}]})["message"])

    for label, name in (("8-1 ERP 부서등록: 정보보안팀 부서명 바꿈(정보보호팀)", "정보보호팀"),
                        ("8-2 ERP 부서등록: 부서명을 되돌림(시연 자료 원래대로)", S["orig_name"])):
        step(label)
        p0, m0, g0 = max_log("pms"), max_log("mes"), max_log("gw")
        save_dept(name)
        dispatch("erp")
        for sysname, mx, ifn in (("pms", p0, "IF-PMS-01"), ("mes", m0, "IF-MES-01"), ("gw", g0, "IF-GW-01")):
            show_logs(sysname, mx, ifn)
        org_state(dept_cd, ORG_ADMIN)

    step("8-3 ERP 사원등록(인사 담당): 사원 사내전화 바꿈 → IF-PMS-01·IF-MES-01·IF-GW-01 → 세 시스템 반영 → 되돌림")
    hr = c("erp", HR_USER)
    st, res = hr.req("POST", hr.prefix("hr/FrmWHROrder") + "/query", {"cond": {}}, ok=())
    say(f"  인사 담당({HR_USER})으로 인사발령입력 조회: HTTP {st}")  # 인사 그룹은 읽고쓰기라 200이어야 한다
    emp = one("erp", "select emp_seq, office_tel from hr_emp where emp_no=?", MOVE_EMP)
    S.setdefault("orig_tel", emp["office_tel"])
    save_state()

    def save_tel(tel: str | None) -> None:
        q = hr.query("hr/FrmWHREmp", {}, key={"emp_seq": emp["emp_seq"]})
        head = {**q["head"], "office_tel": tel}
        say("  " + hr.save("hr/FrmWHREmp", head, {})["message"])

    new_tel = "1699"
    for label, tel in (("8-3a 사내전화를 바꿈", new_tel), ("8-3b 사내전화를 되돌림(시연 자료 원래대로)", S["orig_tel"])):
        step(label)
        p0, m0, g0 = max_log("pms"), max_log("mes"), max_log("gw")
        save_tel(tel)
        dispatch("erp")
        got = {}
        for sysname, mx, ifn in (("pms", p0, "IF-PMS-01"), ("mes", m0, "IF-MES-01"), ("gw", g0, "IF-GW-01")):
            got[sysname] = [r for r in show_logs(sysname, mx, ifn) if r.get("http_status") == 200]
        # 사내전화는 그룹웨어 조직도(IF-GW-01)로만 가고, PMS·MES는 같은 사원 묶음을 받되 사내전화는 싣지 않는다. 세 시스템 모두 200으로 받았는지 본다
        say(f"  수신 200: PMS {len(got['pms'])}건 / MES {len(got['mes'])}건 / 그룹웨어 {len(got['gw'])}건")
        say(f"  ERP 사내전화: {one('erp', 'select office_tel from hr_emp where emp_no=?', MOVE_EMP)['office_tel']}"
            f" / 그룹웨어 조직도: {one('gw', 'select office_tel from og_emp where emp_no=?', MOVE_EMP)['office_tel']}")
        gw_tel = one("gw", "select office_tel from og_emp where emp_no=?", MOVE_EMP)["office_tel"]
        if gw_tel != tel:
            say(f"  !! 그룹웨어 사내전화가 {tel!r}가 아닙니다({gw_tel!r})")


SLIP_DRAFTER, SLIP_APPROVER = "220018", "140019"  # 황지민(회계전표 기안), 조현우(임수빈 부재 중 대결자)


def gw_doc(doc_id: str) -> dict:
    return one("gw", "select d.doc_seq, d.doc_id, d.doc_no, d.row_ver, c.code_name status from ap_doc d left join sy_code c on "
                     "c.code_cd=d.status where d.doc_id=?", doc_id) or {}


def erp_slip_link(slip_seq: int) -> list[dict]:
    return rows("erp", "select l.appr_round, l.link_status, l.appr_doc_id, l.appr_doc_no, l.gw_draft_no, l.confirm_result, s.appr_status, "
                       "s.is_approved, s.acct_slip_no from sy_appr_link l join ac_slip s on s.slip_seq=l.erp_doc_seq where l.doc_kind_seq="
                       "(select doc_kind_seq from sy_appr_doc_cfg where doc_kind_cd='Slip') and l.erp_doc_seq=? order by l.appr_round", slip_seq)


def erp_submit_and_gw_draft(slip_seq: int) -> str:
    """ERP [결재상신](IF-GW-02 동기) → 응답 `open_url`의 일회용 주소로 그룹웨어 작성 화면을 기안자로 연다 → 상신(IF-GW-03 상신 즉시).
    결재 문서 ID를 돌려준다."""
    erp, gw = c("erp", SLIP_DRAFTER), c("gw", SLIP_DRAFTER)
    r = erp.req("POST", f"/api/v1/sy/appr/Slip/{slip_seq}/submit", {})
    url = r["open_url"]
    say(f"  ERP [결재상신]: {r['message']} (작성 화면 {url.split('#')[0]})")
    draft_no = url.split("#")[0].rstrip("/").split("/")[-1]
    token = url.split("#", 1)[1].split("token=")[-1] if "#" in url else ""
    o = gw.req("POST", f"/api/v1/gw/ex/compose/{draft_no}/open", {"token": token})
    say(f"  그룹웨어 작성 화면 열기: {o.get('result')} 문서 {o.get('doc_seq')}")
    st, d = gw.req("GET", f"/api/v1/gw/ap/drafts/{o['doc_seq']}", ok=())
    sub = gw.req("POST", f"/api/v1/gw/ap/drafts/{o['doc_seq']}/submit", {"comment": "실연동 점검"}, headers={"If-Match": f'"{d["row_ver"]}"'})
    say(f"  그룹웨어 상신: {sub.get('message') or ''} {sub.get('doc_id')} {sub.get('status_name') or ''}")
    return sub.get("doc_id") or one("gw", "select doc_id from ap_doc where doc_seq=?", o["doc_seq"])["doc_id"]


def gw_act(user: str, doc_id: str, action: str, comment: str) -> dict:
    gw = c("gw", user)
    d = gw_doc(doc_id)
    path = f"/api/v1/gw/ap/docs/{doc_id}/recall" if action == "회수" else f"/api/v1/gw/ap/docs/{doc_id}/actions"
    body = {"reason": comment} if action == "회수" else {"action": action, "comment": comment}
    r = gw.req("POST", path, body, headers={"If-Match": f'"{d["row_ver"]}"'})
    say(f"  그룹웨어 {action}({user}): {r.get('message') or r.get('status_name') or ''}")
    return r


@flow(9, "ERP 결재상신 → 그룹웨어 반려 → ERP 수정·재상신(회차 2) → 승인 → ERP 확정 → IF-GW-04, 그리고 회수")
def flow9():
    S = STATE.setdefault("flow9", {})
    erp = c("erp", SLIP_DRAFTER)

    def new_slip(tag: str) -> int:
        src = one("erp", "select slip_seq from ac_slip where slip_no='20270115-0012'")
        q = erp.query("ac/FrmWACSlip", {}, key={"slip_seq": src["slip_seq"]})
        r = erp.action("ac/FrmWACSlip", "copy_save", key={"slip_seq": src["slip_seq"]}, head=q["head"])
        seq = (r.get("open") or {}).get("key", {}).get("slip_seq") or one("erp", "select max(slip_seq) m from ac_slip")["m"]
        say(f"  전표 복사 저장({tag}): {r['message']} → slip_seq {seq}")
        return seq

    step("9-1 ERP 전표입력 [복사하여저장] → [결재상신] → 그룹웨어 작성·상신 (IF-GW-02, IF-GW-03 상신)")
    if not S.get("slip_seq"):
        S["slip_seq"] = new_slip("반려·재상신용")
        save_state()
    seq = S["slip_seq"]
    if not S.get("doc1"):
        S["doc1"] = erp_submit_and_gw_draft(seq)
        save_state()
    dispatch("gw")
    say(f"  ERP 연동: {erp_slip_link(seq)}")

    step("9-2 그룹웨어 반려(조현우, 임수빈 대결) → IF-GW-03 반려 → ERP 문서가 다시 고칠 수 있는 상태인지")
    if gw_doc(S["doc1"]).get("status") not in ("반려",):
        gw_act(SLIP_APPROVER, S["doc1"], "반려", "적요를 구체적으로 적어 주십시오(실연동 점검)")
    e0 = max_log("erp")
    dispatch("gw")
    show_logs("erp", e0, "IF-GW-03")
    say(f"  ERP 연동: {erp_slip_link(seq)}")
    q = erp.query("ac/FrmWACSlip", {}, key={"slip_seq": seq})
    head = {**q["head"], "_state": "U", "remark": "실연동 점검: 반려 뒤 적요 보완"}
    st, res = erp.req("POST", erp.prefix("ac/FrmWACSlip") + "/save", {"head": head, "sheets": {}}, ok=())
    say(f"  반려 뒤 ERP 저장(수정): HTTP {st} {res.get('message') if isinstance(res, dict) else res}")

    step("9-3 ERP 재상신(회차 2) → 그룹웨어 상신 → 승인 → IF-GW-03 승인·완료 → ERP 전표 승인 → IF-GW-04")
    if not S.get("doc2"):
        S["doc2"] = erp_submit_and_gw_draft(seq)
        save_state()
    if gw_doc(S["doc2"]).get("status") not in ("완료",):
        gw_act(SLIP_APPROVER, S["doc2"], "승인", "보완 확인")
    e0, g0 = max_log("erp"), max_log("gw")
    dispatch("gw")
    show_logs("erp", e0, "IF-GW-03")
    dispatch("erp")
    show_logs("gw", g0, "IF-GW-04")
    say(f"  ERP 연동: {erp_slip_link(seq)}")
    say(f"  그룹웨어 문서: {gw_doc(S['doc2'])}")

    step("9-4 회수: 새 전표 [결재상신] → 그룹웨어 상신 → 기안자 회수 → IF-GW-03 회수 → ERP 상신전(회수)")
    if not S.get("slip2_seq"):
        S["slip2_seq"] = new_slip("회수용")
        save_state()
    if not S.get("doc3"):
        S["doc3"] = erp_submit_and_gw_draft(S["slip2_seq"])
        save_state()
    dispatch("gw")
    if gw_doc(S["doc3"]).get("status") not in ("회수",):
        gw_act(SLIP_DRAFTER, S["doc3"], "회수", "실연동 점검: 회수")
    e0 = max_log("erp")
    dispatch("gw")
    show_logs("erp", e0, "IF-GW-03")
    say(f"  ERP 연동: {erp_slip_link(S['slip2_seq'])}")


QA_MGR = "090014"  # 강태민(품질책임자): 부적합 처리유형 결정


@flow(4, "MES 부적합 처리유형 결정(보수) → IF-MES-07 → ERP 재작업지시 → IF-MES-08 → MES")
def flow4():
    S2 = STATE["flow2"]
    S = STATE.setdefault("flow4", {})
    n = one("mes", "select ncr_seq, ncr_no from nc_ncr where ncr_no=?", S2["ncr_no"])
    key = {"ncr_seq": n["ncr_seq"]}

    def mes_step() -> tuple[str | None, str | None]:
        r = one("mes", "select status, detail_step from nc_ncr where ncr_seq=?", n["ncr_seq"])
        return mes_code_name(r["status"]), mes_code_name(r["detail_step"])

    step(f"4-1 MES 부적합관리(05-10): {n['ncr_no']} 처리유형 보수(R1) 결정 → 공인검사원 회부·동의 기록")
    qa, ins = c("mes", QA_MGR), c("mes", INSPECTOR)
    st = mes_step()
    say(f"  지금: {st}")
    if st[1] == "결정대기":
        r = qa.action("nc/05-10", "decide", key=key, params={"disp_kind": "보수", "repair_rev": 1,
                                                             "disp_basis": "언더컷 그라인딩 후 덧살 보수 용접(WPS-GS-021)"})
        say(f"  {r['message']}")
    if mes_step()[1] == "동의대기":
        w = one("mes", "select witness_seq from qi_witness where witness_name='문해성'")["witness_seq"]
        if not one("mes", "select 1 x from nc_consent where ncr_seq=?", n["ncr_seq"]):
            say("  " + ins.action("nc/05-10", "refer", key=key, params={"witness_seq": w, "ask_method": mes_code("5507", "방문"),
                                                                         "note": "보수 전 회부(실연동 점검)"})["message"])
        # 서명본(대리 기록): 화면 틀의 처리 버튼은 파일을 못 실으므로 05-10의 첨부파일관리 탭으로 올리고 [동의 기록]을 누른다
        ins.upload(f"{ins.api}/sy/attach?program_id=05-10", {"sec_grade": 3, "data_origin": 1}, "consent-signed.png",
                   __import__("base64").b64decode(PNG_1PX))
        st, res = ins.req("POST", ins.prefix("nc/05-10") + "/actions/consent", {"key": key, "params": {"answer": "동의", "witness_seq": w}},
                          ok=())
        if st == 200:
            say(f"  {res['message']}")
        else:
            # D10(고친 코드는 서버를 다시 띄워야 반영): 첨부 탭의 묶음은 nc_ncr 것이라 동의 행(nc_consent)에 붙지 못해 422였다.
            # 옛 서버에서는 공인검사원 거부 → 품질책임자가 처리유형을 재작업으로 다시 결정하는 길로 흐름을 잇는다.
            say(f"  [동의 기록] 실패 HTTP {st}: {res.get('message')} — D10. 거부 기록 → 재작업으로 다시 결정해 흐름을 잇는다")
            # 올린 사람(최유진)의 [동의 기록]은 남은 묶음을 집어 거부도 422가 된다 → 첨부를 올리지 않은 품질책임자(동의 기록 권한 있음)가 거부를 기록한다
            say("  " + qa.action("nc/05-10", "consent", key=key, params={"answer": "거부", "witness_seq": w,
                                                                           "conditions": "실연동 점검: 서명본 첨부 불가(D10)"})["message"])
            say("  " + qa.action("nc/05-10", "decide", key=key, params={"disp_kind": "재작업",
                                                                       "disp_basis": "언더컷 부위 그라인딩 후 원 WPS로 재용접"})["message"])
    say(f"  MES 부적합: {mes_step()}")

    step("4-2 MES 송신 IF-MES-07(부적합 처리중·처리유형확정) → ERP")
    e0 = max_log("erp")
    dispatch("mes")
    show_logs("erp", e0)
    say(f"  ERP 부적합: {rows('erp', 'select ncr_no, status, disp_kind, disp_confirmed, repair_rev, rework_wo_seq from qc_ncr where ncr_no=?', n['ncr_no'])}")

    step("4-3 ERP 부적합조회 → [재작업지시] Jump → [기본공정가져오기] → [재작업지시생성] (IF-MES-08)")
    erp = c("erp", ERP_PLANNER)
    if not one("erp", "select rework_wo_seq from qc_ncr where ncr_no=? and rework_wo_seq is not null", n["ncr_no"]):
        lst = erp.query("qc/FrmWQCNcrList", {"issue_date_from": "2027-01-01", "open_only": True})["sheets"]["list"]["rows"]
        row = [x for x in lst if x["ncr_no"] == n["ncr_no"]]
        init = erp.jump("qc/FrmWQCNcrList", "to_rework", row)["init"]
        head = init["head"]
        d = erp.action("pd/FrmWPDRework", "load_default", head=head, sheets={"steps": []})
        say(f"  {d['message']}")
        steps = [{**x, "_state": "A", "remark": "실연동 점검(흐름 4)"} for x in d["rows"]["steps"]]
        r = erp.action("pd/FrmWPDRework", "create", head=head, sheets={"steps": steps})
        say(f"  {r['message']}")
    rw = one("erp", "select w.wo_no, w.work_kind, w.orig_wo_seq, w.ncr_seq from qc_ncr n join pd_workorder w on w.wo_seq=n.rework_wo_seq where n.ncr_no=?",
             n["ncr_no"])
    S["rework_wo_no"] = rw["wo_no"]
    save_state()
    say(f"  ERP 재작업지시: {rw}")
    m0 = max_log("mes")
    dispatch("erp")
    show_logs("mes", m0, "IF-MES-08")
    say(f"  MES 작업지시: {rows('mes', 'select erp_wo_no, work_kind, ncr_no, orig_wo_seq, rework_step, status from wo_workorder where erp_wo_no=?', rw['wo_no'])}")


PMS_PM = "150012"  # 김도윤(P1 PM)


def pms_approve_actual(sk: str) -> None:
    """PMS 03-04 프로젝트 작업 승인: ERP 제작 실적(IF-PMS-06)으로 생긴 승인 요청을 PM이 승인 → IF-PMS-05(진척 통지) → ERP 진척보고."""
    S = STATE[sk]
    step(f"{sk} ⑪ PMS 프로젝트 작업 승인(03-04): PM 김도윤이 ERP 실적 요청을 승인")
    pm = c("pms", PMS_PM)
    task = one("pms", "select task_seq, wbs_no, task_name, done_rate from wb_task where task_key=?", S["wbs_key"])
    q = pm.query("wk/03-04", {"req_status_cd": "3030002"})  # 진행중
    mine = [x for x in q["sheets"]["sheet1"]["rows"] if x["task_seq"] == task["task_seq"]]
    say(f"  승인 요청: {[(x['req_seq'], x['task_name'], x.get('source_cd'), x.get("rate")) for x in mine]}")
    if not mine:
        reqs = rows("pms", "select req_seq, req_status_cd, source_cd from wk_actual_req where task_seq=? order by req_seq desc", task["task_seq"])
        raise RuntimeError(f"PMS에 승인할 요청이 보이지 않습니다(작업 {task['wbs_no']}, 요청 {reqs[:3]})")
    e0 = max_log("erp")
    r = pm.action("wk/03-04", "approve", rows=mine, params={"text": "ERP 제작 실적 확인(실연동 점검)"})
    say(f"  {r['message']}")
    say(f"  PMS 작업: {one('pms', 'select wbs_no, task_name, done_rate, act_from, act_to from wb_task where task_seq=?', task['task_seq'])}")

    step(f"{sk} ⑫ PMS 송신 IF-PMS-05(진척 통지, 승인 즉시) → ERP 프로젝트WBS진척보고")
    dispatch("pms")
    show_logs("erp", e0, "IF-PMS-05")
    rep = one("erp", "select r.report_seq, r.report_date, r.is_closed, r.plan_rate, r.prog_rate from pj_progress_report r join pj_project p on "
                     "p.pjt_seq=r.pjt_seq where p.pjt_no=? order by r.report_seq desc", S["pjt_no"])
    say(f"  ERP 진척보고(최근): {rep}")
    if rep:
        say(f"  ERP 진척 줄: {rows('erp', 'select wbs_key, plan_rate, prog_rate, is_done, act_from, act_to from pj_progress_report_row where report_seq=? and wbs_key=?', rep['report_seq'], S['wbs_key'])}")


PNG_1PX = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
MES_ADMIN = "120015"  # 서동민(시스템관리자): POP 단말 등록 코드 발급
POP_TERM, POP_WORKER = "POP-P1-005", "190027"  # 용접 1작업장 A반 단말, 반장·용접사 박서준


def pop_terminal() -> PopClient:
    if "pop" not in RT:
        p = PopClient(POP_TERM, MES_ADMIN)
        p.login_worker(POP_WORKER)
        RT["pop"] = p
    return RT["pop"]


def erp_issue(user: str, pjt_seq: int, unit_seq: int | None, item_no: str, qty, *, wo_seq=None, wbs_key=None, note="") -> str:
    """ERP 프로젝트자재출고(S39) 한 행. 그 품목의 프로젝트 재고(호기 같음) 중 수량이 남은 Lot에서 낸다. 출고번호를 돌려준다."""
    erp = c("erp", user)
    st = one("erp", "select s.wh_seq, s.item_seq, s.lot_seq, i.base_unit_seq from lg_stock s join da_item i on i.item_seq=s.item_seq "
                    "where i.item_no=? and s.pjt_seq=? and s.unit_seq=? and s.qty>=? order by s.lot_seq desc",
             item_no, pjt_seq, unit_seq or 0, qty)
    if st is None:
        raise RuntimeError(f"프로젝트 재고가 없습니다: {item_no} 호기 {unit_seq}")
    row = {"_state": "A", "pjt_seq": pjt_seq, "item_seq": st["item_seq"], "wh_seq": st["wh_seq"], "qty_unit_seq": st["base_unit_seq"],
           "qty": qty, "lot_seq": st["lot_seq"] or None, "unit_seq": unit_seq, "wo_seq": wo_seq, "wbs_key": wbs_key, "note": note}
    if wbs_key:
        row["wbs_seq"] = one("erp", "select wbs_seq from pj_wbs where pjt_seq=? and wbs_key=? and is_deleted=0", pjt_seq, wbs_key)["wbs_seq"]
    u = erp.user
    r = erp.save("pj/FrmWPJMatOut", {"_state": "A", "biz_unit_seq": u["biz_unit_seq"], "out_date": u["today"], "emp_seq": u["emp_seq"],
                                     "dept_seq": u["dept_seq"]}, {"items": [row]})
    say(f"  프로젝트자재출고: {r.get('message')}")
    return one("erp", "select out_no from pj_mat_out where out_seq=?", r["key"]["out_seq"])["out_no"]


def mes_receive_and_verify(pop: PopClient, out_no: str) -> list[str]:
    """POP 자재식별(P03-09): ERP 출고 통지 수령 → 식별표 발행 → 용해번호 대조. 대조가 IF-MES-05 ①을 쌓는다. 식별표 번호들을 돌려준다."""
    iss = rows("mes", "select i.issue_seq, i.erp_out_serl, i.lot_no, i.heat_no, i.qty, i.file_count, i.attach_group_seq, c.code_name st "
                      "from mt_issue i left join sy_code c on c.code_cd=i.recv_status where i.erp_out_no=? order by i.erp_out_serl", out_no)
    say(f"  출고 통지 {out_no}: {[(r['erp_out_serl'], r['lot_no'], r['heat_no'], r['st'], '파일 %s' % r['file_count']) for r in iss]}")
    if any(r["file_count"] for r in iss):
        # ERP가 성적서 파일 참조를 실어 보냈으면 MES는 예약 작업 `SY.ATTACH.FETCH`(1분)로 ERP 파일 조회를 불러 사본을 받는다.
        # 예약 작업자가 떠 있지 않으므로 손으로 한 번 돌린다. 사본이 있어야 용해번호 대조가 된다(없으면 409 `cert_missing`).
        say("  [mes job SY.ATTACH.FETCH] " + (live_run("mes", "job", "SY.ATTACH.FETCH", quiet=True).strip().splitlines() or [""])[-1][:200])
        gseq = [r["attach_group_seq"] for r in iss if r["attach_group_seq"]]
        if gseq:
            got = rows("mes", "select * from sy_attach_file where attach_group_seq in (%s)" % ",".join(str(g) for g in gseq))
            keep = ("file_name", "file_size", "file_hash", "erp_file_ref", "erp_size", "erp_hash", "fetch_status", "fetch_try", "fetched_at")
            say(f"  MES가 받은 ERP 성적서 사본: {[{k: (str(v)[:40]) for k, v in x.items() if k in keep and v is not None} for x in got]}")
        say("  ERP 파일 조회 기록(받음, 계정 mes-to-erp): " + str(rows(
            "erp", "select log_seq, if_no, if_key, http_status from if_log where if_no='IF-MES-09' and account_id='mes-to-erp' "
                   "order by log_seq desc limit 3")))
    for r in iss:
        if r["st"] == "수령대기":
            seq = r["issue_seq"]
            say(f"  수령: {pop.pop('POST', f'mt/issues/{seq}/receive')}")
        if not one("mes", "select 1 x from mt_idtag where issue_seq=?", r["issue_seq"]):
            pop.pop("POST", "mt/tags", {"issue_seq": r["issue_seq"], "qty": str(r["qty"])})
    tags = rows("mes", "select t.tag_seq, t.tag_no, t.issue_seq, t.heat_no, c.code_name st from mt_idtag t left join sy_code c "
                       "on c.code_cd=t.status where t.issue_seq in (%s)" % ",".join(str(r["issue_seq"]) for r in iss)) if iss else []
    for t in tags:
        if t["st"] == "발행":
            r = next(x for x in iss if x["issue_seq"] == t["issue_seq"])
            body = {"stamp_heat_no": t["heat_no"], "cert_heat_no": t["heat_no"], "note": "실연동 점검"}
            if not r["file_count"]:
                body["photo"] = {"name": "cert-photo.png", "data_b64": PNG_1PX}  # ERP가 성적서 파일을 싣지 않으면 종이 성적서 사진(7.14절)
            v = pop.pop("POST", f"mt/tags/{t['tag_seq']}/verify", body)
            say(f"  대조 {v}")
    return [t["tag_no"] for t in tags]


MES_WELD_ENG = "130027"  # 윤가람(용접관리): 이음 일람표 등록·확정


def mes_drawing(drawing_no: str, title: str, pjt_no: str) -> None:
    """01-20 도면등록: 이음 일람표는 MES 도면 기준에 있는 도면만 받는다. 새 도면(Rev 0) 등록(시스템관리자) → 승인(생산관리, 등록자 아님)."""
    d = one("mes", "select dwg_seq, current_rev_seq from md_drawing where drawing_no=?", drawing_no)
    if d is None:
        adm = c("mes", MES_ADMIN)
        up = adm.upload(f"{adm.api}/sy/attach?program_id=01-20", {"sec_grade": 3, "data_origin": 1}, "drawing.png",
                        __import__("base64").b64decode(PNG_1PX))
        r = adm.save("md/01-20", {"_state": "A", "drawing_no": drawing_no, "title": title, "erp_pjt_no": pjt_no, "rev_no": "0",
                                  "change_summary": "최초 발행", "effective_from": adm.user["today"], "attach_group_seq": up["group_seq"],
                                  "sec_grade": mes_code("1511", "대외비"), "data_origin": mes_code("1512", "자사"), "sheet_count": 1}, {})
        say(f"  도면등록: {r['message']}")
        d = one("mes", "select dwg_seq, current_rev_seq from md_drawing where drawing_no=?", drawing_no)
    if not d["current_rev_seq"]:
        rev = one("mes", "select dwg_rev_seq from md_drawing_rev where dwg_seq=? order by dwg_rev_seq desc", d["dwg_seq"])
        r = c("mes", ERP_PLANNER).action("md/01-20", "approve", key={"dwg_seq": d["dwg_seq"], "rev_seq": rev["dwg_rev_seq"]})
        say(f"  도면 승인: {r['message']}")


def mes_weldmap(wo_no: str, tag_no: str, drawing_no: str, drawing_title: str) -> int:
    """04-10 이음일람표: 용접 작업지시에 이음 하나(쉘 길이 이음, 모재 = 대조한 식별표)를 등록하고 확정한다. 이음 키를 돌려준다."""
    mes_drawing(drawing_no, drawing_title, PJT1)
    we = c("mes", MES_WELD_ENG)
    w = one("mes", "select wo_seq, plant_seq from wo_workorder where erp_wo_no=?", wo_no)
    mp = one("mes", "select map_seq, status from wd_weldmap where wo_seq=?", w["wo_seq"])
    if mp is None:
        jt = one("mes", "select jt_seq from wd_joint_type where jt_abbr='LS'")["jt_seq"]
        wps = one("mes", "select wps_seq from wd_wps where wps_no='WPS-GS-021'")["wps_seq"]
        base = {"kind": mes_code("3515", "식별표"), "no": tag_no}
        rev_no = one("mes", "select r.rev_no from md_drawing d join md_drawing_rev r on r.dwg_rev_seq=d.current_rev_seq "
                            "where d.drawing_no=?", drawing_no)["rev_no"]
        r = we.save("wd/04-10", {"_state": "A", "wo_seq": w["wo_seq"], "erp_wo_no": wo_no, "drawing_no": drawing_no, "dwg_rev_no": rev_no},
                    {"joints": [{"_state": "A", "jt_seq": jt, "location": "S-L1", "weld_position": "1G", "thk_mm": "6",
                                 "base_a_kind": base["kind"], "base_a_no": base["no"], "base_b_kind": base["kind"], "base_b_no": base["no"],
                                 "wps_seq": wps, "remark": "실연동 점검"}]})
        say(f"  이음일람표 저장: {r['message']}")
        mp = one("mes", "select map_seq, status from wd_weldmap where wo_seq=?", w["wo_seq"])
    if mes_code_name(mp["status"]) != "확정":
        r = we.action("wd/04-10", "confirm", key={"map_seq": mp["map_seq"], "wo_seq": w["wo_seq"]})
        say(f"  이음일람표 확정: {r['message']}")
    j = one("mes", "select joint_seq, joint_no from wd_joint where map_seq=? and is_void=0 order by joint_seq", mp["map_seq"])
    say(f"  이음 {j['joint_no']}")
    return j["joint_seq"]


def mes_weld_joint(pop: PopClient, wo_seq: int, joint_seq: int) -> None:
    """POP 용접(P04-02~04): 취부 → 용접재료 불출(루트 ER70S-2, 필러·캡 E7018) → 패스 루트·필러·캡 → 용접 완료(육안 합격)."""
    j = one("mes", "select joint_no, status from wd_joint where joint_seq=?", joint_seq)
    if not one("mes", "select 1 x from wd_fitup where joint_seq=?", joint_seq):
        r = pop.pop("POST", "wd/fitups", {"wo_seq": wo_seq, "joint_seq": joint_seq, "gap_mm": "2", "hilo_mm": "0.5", "bevel_deg": "60",
                                          "clean_ok": True, "judge": "합격", "confirm_input": True})
        say(f"  취부 {r.get('joint_no')} {r.get('judge_name')} 경고 {r.get('warnings')}")
    welder = one("mes", "select worker_seq from md_worker where emp_no=?", POP_WORKER)["worker_seq"]
    issues = {}
    wo = one("mes", "select pjt_no, unit_no from wo_workorder where wo_seq=?", wo_seq)
    for cls in ("ER70S-2", "E7018"):
        # 식별표에 프로젝트·호기가 있으면 작업지시와 같아야 불출된다(MES 03 7.16절). 다른 호기 것(예: 1호기 12월 seed)은 고르지 않는다.
        tag = one("mes", "select t.tag_seq, t.tag_no from mt_idtag t join md_item i on i.item_seq=t.item_seq where i.item_name like ? "
                         "and t.remain_qty > 0 and (t.pjt_no is null or t.pjt_no=?) and (t.unit_no is null or t.unit_no=?) "
                         "order by t.tag_seq desc", f"%{cls}%", wo["pjt_no"], wo["unit_no"])
        open_ = one("mes", "select issue_seq from wd_cons_issue where tag_seq=? and welder_seq=(select welder_seq from wd_welder where "
                           "worker_seq=?) and wo_seq=? and status=?", tag["tag_seq"], welder, wo_seq, mes_code("4512", "사용중"))
        if open_ is None:
            r = pop.pop("POST", "wd/cons/issues", {"tag_seq": tag["tag_seq"], "worker_seq": welder, "wo_seq": wo_seq, "qty": "0.5",
                                                   "container_no": "HC-07" if cls == "E7018" else None})  # 피복봉은 휴대 건조통
            say(f"  {r['message']}")
        issues[cls] = tag["tag_no"]
    done = {mes_code_name(x["layer_kind"]) for x in rows("mes", "select p.layer_kind from wd_weld_pass p join wd_weld w on w.weld_seq=p.weld_seq "
                                                                 "where w.joint_seq=? and p.status=?", joint_seq, mes_code("4523", "완료"))}
    for layer, cls, temp in (("루트", "ER70S-2", {"preheat_c": "100"}), ("필러", "E7018", {"interpass_c": "150"}),
                             ("캡", "E7018", {"interpass_c": "150"})):
        if layer in done:
            continue
        body = {"wo_seq": wo_seq, "joint_seq": joint_seq, "layer_kind": layer, "tag_no": issues[cls], **temp, "amp": "110", "volt": "12"}
        ck = pop.pop("POST", "wd/passes/check", body)
        if not ck.get("ok"):
            say(f"  패스 검사 막힘 {layer}: {ck.get('block_code')} {ck.get('message')} {[x for x in ck.get('lines', []) if not x.get('ok')]}")
        p = pop.pop("POST", "wd/passes", body)
        e = pop.pop("POST", f"wd/passes/{p['pass_seq']}/end")
        say(f"  패스 {layer} {p['pass_no']} {e['status_name']} (WPQ {p.get('wpq_no')})")
    w = one("mes", "select weld_seq from wd_weld where joint_seq=? order by weld_seq desc", joint_seq)
    if mes_code_name(one("mes", "select status from wd_joint where joint_seq=?", joint_seq)["status"]) not in ("검사대기", "합격"):
        r = pop.pop("POST", f"wd/welds/{w['weld_seq']}/complete", {"wo_seq": wo_seq, "joint_seq": joint_seq, "vt_judge": "합격",
                                                                   "vt_checks": ["비드 외관", "언더컷", "표면 기공·균열", "덧살 높이",
                                                                                 "스패터·아크 스트라이크"], "stamp_marked": True})
        say(f"  용접 완료 {r.get('joint_no')} 육안 {r.get('vt_judge_name')} → {r.get('joint_status_name')} 남은 검사 {r.get('nde')}")


def mes_inspect(pop: PopClient, wo_seq: int, mode: str, stage: str, judge: str = "합격", note: str = "") -> dict:
    """POP 자주·순회검사(P05-03): 입력 창의 항목을 모두 `judge`로 채워 저장·확정한다. 확정 응답(검사 번호·판정·부적합 초안)을 돌려준다."""
    form = pop.pop("GET", f"qi/inspections/form?wo={wo_seq}&mode={mode}&stage={stage}")
    if not form.get("can_save"):
        raise RuntimeError(f"{mode}검사 {stage} 저장 불가: {form.get('block_code')} {form.get('block_message')}")
    items = [{"insp_item_seq": it["insp_item_seq"], "item_judge": judge,
              "result_value": it.get("std_value") if it.get("judge_kind") == "N" and judge == "합격" else it.get("result_value"),
              "note": note or None} for it in form["items"]]
    body = {"wo_seq": wo_seq, "mode": mode, "stage": stage, "items": items, "remark": note or "실연동 점검"}
    if form.get("draft"):
        body["insp_seq"] = form["draft"]["insp_seq"]
    saved = pop.pop("POST", "qi/inspections", body)
    res = pop.pop("POST", f"qi/inspections/{saved['insp_seq']}/confirm", {})
    say(f"  {mode}검사 {stage} {res.get('insp_no')} 판정 {res.get('judge_name')} 항목 {[it['insp_item_name'] for it in form['items']]}"
        f" 부적합 초안 {res.get('ncr_drafts')} 경고 {res.get('warnings')}")
    return res


def mes_self_check(pop: PopClient, wo_seq: int) -> None:
    pt = pop.pop("GET", f"qi/point?wo={wo_seq}")
    for row in pt["grid"]:
        for stage in pt.get("required_stages") or ["종물"]:
            cell = row["cells"].get(stage) or {}
            if row["mode"] == "자주" and cell.get("missing"):
                mes_inspect(pop, wo_seq, "자주", stage)


MES_QI_EDIT, MES_QI_APPROVE = "210044", "090014"  # 최유진(검사원: ITP 작성·대리 기록), 강태민(품질책임자: ITP 승인)


def mes_itp_confirm(plan_no: str) -> None:
    """작업지시를 시작하려면 생산계획의 ITP가 확정되어 있어야 한다(MES 05 7.1절, POP 시작 막음 `ITP 미확정`)."""
    ed, ap = c("mes", MES_QI_EDIT), c("mes", MES_QI_APPROVE)
    plan = one("mes", "select plan_seq, plant_seq from wo_plan where erp_plan_no=?", plan_no)
    key = {"plan_seq": plan["plan_seq"]}
    prog = "qi/05-02"

    def status() -> str | None:
        r = one("mes", "select status from qi_itp where plan_seq=?", plan["plan_seq"])
        return mes_code_name(r["status"]) if r else None

    def signed(user: Client) -> None:
        user.upload(f"{user.api}/sy/attach?program_id=05-02", {"sec_grade": 2, "data_origin": 1}, "itp-signed.png",
                    __import__("base64").b64decode(PNG_1PX))

    if status() is None:
        say("  " + ed.save(prog, {"_state": "A", "erp_plan_no": plan_no}, {})["message"])
    if status() == "작성":
        say("  " + ed.action(prog, "submit", key=key)["message"])
    if status() == "검토":
        say("  " + ap.action(prog, "approve", key=key)["message"])
    if status() == "공인검사원검토":
        signed(ed)
        w = one("mes", "select witness_seq from qi_witness where witness_name='문해성'")
        say("  " + ed.action(prog, "ai_review", key=key, params={"witness_seq": w["witness_seq"], "review_at": ed.user["today"],
                                                              "note": "실연동 점검"})["message"])
    if status() == "발주처승인대기":
        signed(ed)
        w = one("mes", "select witness_seq from qi_witness where witness_name='한도경'")
        say("  " + ed.action(prog, "owner_approve", key=key, params={"witness_seq": w["witness_seq"],
                                                                  "approved_at": ed.user["today"]})["message"])
    say(f"  ITP 상태: {status()}")


def mes_code_name(cd) -> str | None:
    r = one("mes", "select code_name from sy_code where code_cd = ?", cd)
    return r["code_name"] if r else None


def mes_code(major: str, name: str) -> str:
    r = one("mes", "select code_cd from sy_code where code_cd like ? and code_name = ?", major + "%", name)
    if r is None:
        raise RuntimeError(f"MES 코드 {major} {name}이 없습니다.")
    return r["code_cd"]


def mes_wos(wo_nos: list[str]) -> list[dict]:
    return rows("mes", "select w.wo_seq, w.erp_wo_no, c.code_name status, w.disp_wc_seq, w.is_stopped from wo_workorder w "
                "left join sy_code c on c.code_cd = w.status where w.erp_wo_no in (%s) order by w.wo_seq"
                % ",".join("?" * len(wo_nos)), *wo_nos)


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if argv and argv[0] == "call":
        sysname, user, method, path = argv[1:5]
        raw = argv[5] if len(argv) > 5 else None  # 본문 JSON, 또는 @파일 경로(셸이 괄호·화살표를 먹지 않게)
        body = json.loads(Path(raw[1:]).read_text(encoding="utf-8") if raw and raw.startswith("@") else raw) if raw else None
        st, out = c(sysname, user).req(method, path, body, ok=())
        print(st)
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:20000])
        return 0
    load_state()
    nums = [int(a) for a in argv] or [1, 2, 4, 3, 5, 6, 7, 8, 9]  # 흐름 사이 의존 순서(머리말)
    failed = []
    for n in nums:
        title, fn = FLOWS[n]
        say(f"\n==== 흐름 {n}: {title}")
        try:
            fn()
            say(f"==== 흐름 {n} 끝")
        except Exception as e:  # noqa: BLE001 - 한 흐름이 실패해도 다음 흐름을 본다
            failed.append(n)
            say(f"==== 흐름 {n} 멈춤: {type(e).__name__}: {e}")
    say(f"\n멈춘 흐름: {failed or '없음'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
