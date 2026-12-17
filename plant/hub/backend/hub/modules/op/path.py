"""조사 화면 첫 쪽의 구성 그림(AI 02 9.8절): 어디가 이상하고, 어디로 들어와 어디까지 갔나.

모델을 부르지 않고 모델의 글도 쓰지 않는다. 자리는 아래 `ROWS`(실습망 정의 `netlab/lab.toml`의 서버 모두, 시험이 견준다), 선은 저장된 기록에서만 나온다.

- `통과`: 그 접속이 된 기록이 있다. `차단`: 막힌 기록이 있다.
- `추정`: 기록이 없다. 앞뒤 기록과 방화벽 규칙(원격 접속 게이트웨이는 가상 데스크톱에만 붙는다, F14)으로 이은 것이라 화면이 점선으로 그린다.
- 용량 경보(AI 11)는 응답 중단이 아니다. DB 로그는 DB 칸을 `이상`으로, 원인이 로그 백업이면 백업 칸을, 끝나지 않은 작업이면 그 DB를 쓰는 업무 시스템 칸을
  `주의`로 표시하고 DB로 잇는다. 디스크는 라벨이 그림의 서버 이름일 때만 그 칸을 표시한다.
- 보내는 메일의 인증이 깨졌으면 메일 발송 칸을, 그 전에 DNS 설정 파일이 바뀌었으면 DNS 칸도 표시하고 잇는다.
- 조사한 경보와 상관없는 기록(앞 사고의 흔적, 다른 서버의 차단)은 그리지 않는다: 경보의 자산이 출발지인 것과, 실패 뒤 성공한 로그인만 본다.
"""

from __future__ import annotations

import json
import re

from .todo import REMOTE, WAIT_BACKUP, _folders, backup_late, WAIT_TRAN, Case, Rec, _ago, _db_logs, _group, _name, _num, _trans, _uniq, _vals, capacity_kind, case_of, config_changes

PASS, BLOCKED, GUESS = "통과", "차단", "추정"
BAD, WARN = "이상", "주의"
# 줄마다 (이름, [(id, 이름, 그 자리에 묶는 lab.toml 서버)]). 위가 바깥이다. 마지막 칸은 메일이 나가는 길이라 위의 세 줄에서 비워 둔다
ROWS: tuple[tuple[str, tuple[tuple[str, str, tuple[str, ...]], ...]], ...] = (
    ("회사 밖", (("attacker", "외부 접속", ("attacker",)), ("partner", "협력사 메일", ("partner",)))),
    ("외부 접점", (("remote", "원격 접속", ("remote",)), ("mx", "메일 수신", ("mx",)))),
    ("사용자", (("desktop", "가상 데스크톱", ("desktop",)), ("vdi", "데스크톱 풀", ("vdi01", "vdi02", "vdi03", "vdi-host")), ("pc", "사무 PC", ("pc",)),
              ("pop", "현장 단말", ("pop",)))),
    ("업무 시스템", (("erp", "ERP", ()), ("pms", "PMS", ()), ("mes", "MES", ()), ("gw", "그룹웨어", ()))),
    ("서버", (("app", "업무 서버", ("app",)), ("db", "DB", ("db",)), ("dc01", "AD", ("dc01",)), ("dns", "DNS", ("dns",)), ("relay", "메일 발송", ("relay",)))),
    ("관리", (("aihub", "AI 허브", ("aihub",)), ("llm", "사내 모델", ("llm",)), ("backupsrv", "백업", ("backupsrv",)), ("jump", "관리 접속", ("jump",)))),
)
WHERE = {m: nid for _, nodes in ROWS for nid, _, members in nodes for m in (nid, *members)}
LABEL = {nid: name for _, nodes in ROWS for nid, name, _ in nodes}


def _holder(name: str, rs: list[Rec]) -> str:
    """로그를 붙잡은 작업을 한 문장으로: 로그를 가장 많이 쓴 것의 프로그램·로그인·열린 시간."""
    if not rs:
        return f"끝나지 않은 작업이 {name}의 로그를 붙잡고 있습니다."
    v = _vals(rs[0])
    who = " / ".join(str(v[k])[:40] for k in ("program", "login") if v.get(k))
    m = _num(v.get("open_min"))
    return (f"끝나지 않은 작업이 {name}의 로그를 붙잡고 있습니다." + (f" {who}" if who else "")
            + (f", {int(m)}분째 열려 있습니다." if who and m is not None and m >= 1 else "." if who else "") + (f" 모두 {len(rs)}건입니다." if len(rs) > 1 else ""))


def _refs(rs: list[Rec]) -> list[str]:
    return [r.ref for r in rs][:50]


def _tmp_run(r: Rec) -> str | None:
    """임시 폴더에서 실행된 프로그램의 경로."""
    m = re.match(r"(?:/bin/)?(?:sh|bash) (/(?:tmp|var/tmp|dev/shm)/\S+)|(/(?:tmp|var/tmp|dev/shm)/\S+)", r.s("text"))
    return (m[1] or m[2]) if m else None


def _scan(c: Case, asset: str, title: str) -> dict | None:
    rs = [r for r in c.of("rec.flows") if r.s("src_name") == asset and r.s("action") == "차단"]
    alert = next(a for a in c.alerts if a.get("source") == "방화벽" and _name(a.get("asset")) == asset)
    last = str(alert.get("occurred_at") or "")
    to = _uniq(WHERE.get(r.s("dst_name"), "") for r in rs)
    m = re.search(r"(\d+)곳", title)
    n = int(m[1]) if m else len(_uniq((r.s("dst"), r.v.get("port")) for r in rs))
    at = max((r.at for r in rs if r.at <= last), default=last)
    return {"from": WHERE[asset], "to": [t for t in to if t != WHERE[asset]], "state": BLOCKED, "at": at,
            "text": f"사내 {n}곳에 접속하려는 것을 방화벽이 막았습니다.", "refs": _refs(rs)} if asset in WHERE else None


def build(alerts: list[dict], items: list[dict]) -> dict:
    """`{rows, outside[{id, name}], marks[{id, level, text}], hops[{from, to[], via?, state, at, text, refs}]}`. 그릴 것이 없으면 `marks`·`hops`가 빈다."""
    c = case_of(alerts, items)
    hops: list[dict] = []
    marks: dict[str, dict] = {}
    outside: dict[str, dict] = {}

    def mark(host: str, level: str, text: str) -> None:
        if host in WHERE and (WHERE[host] not in marks or level == BAD and marks[WHERE[host]]["level"] != BAD):
            marks[WHERE[host]] = {"id": WHERE[host], "level": level, "text": text}

    # 1. 여러 번 실패한 뒤 성공한 로그인
    entered = ""
    for (src, host), rs in _group(c.of("rec.logins"), lambda r: (r.s("src_name") or r.s("src"), r.s("host"))).items():
        bad, ok = sum(r.count for r in rs if r.s("action") == "실패"), [r for r in rs if r.s("action") == "성공"]
        if not bad or host not in WHERE:
            continue
        who = ", ".join(_uniq(r.s("user") for r in ok))
        frm = WHERE.get(src, "attacker")
        hops.append({"from": frm, "to": [WHERE[host]], "state": PASS if ok else BLOCKED, "at": (ok or rs)[0].at, "refs": _refs(rs),
                     "text": f"{rs[0].s('src')}에서 로그인에 {bad}번 실패" + (f"한 뒤 {who} 계정으로 들어왔습니다." if ok else "했습니다.")})
        mark(src if src in WHERE else "attacker", BAD, rs[0].s("src"))
        if ok:
            mark(host, BAD, f"{who} 로그인")
            entered = ok[0].at if host == REMOTE else entered

    hit = [(a, _name(a.get("asset"))) for a in c.alerts]
    # 2. 게이트웨이로 들어온 뒤 그 안의 가상 데스크톱에서 이상이 시작됐으면, 그 사이는 기록이 없어 추정이다
    inside = next((n for _, n in hit if WHERE.get(n) in ("desktop", "vdi")), "")
    if entered and inside:
        hops.append({"from": "remote", "to": [WHERE[inside]], "state": GUESS, "at": entered, "refs": [],
                     "text": "가상 데스크톱으로 이동한 것으로 보입니다."})
    # 3. 임시 폴더의 프로그램, 탐색, 응답 없음
    for a, name in hit:
        runs = [(r, p) for r in c.of("rec.processes") if r.s("host") == name and (p := _tmp_run(r))]
        if runs:
            r, prog = runs[0]
            mark(name, BAD, "의심 프로그램")
            hops.append({"from": WHERE.get(name, ""), "to": [], "state": PASS, "at": _began(r), "text": f"의심 프로그램이 실행됐습니다({prog}). 들어온 경로는 기록에 없습니다.", "refs": [r.ref]})
        if a.get("source") == "방화벽" and (h := _scan(c, name, str(a.get("title") or ""))):
            hops.append(h)
            mark(name, BAD, "내부 탐색")
        if a.get("source") == "서버점검" and name in WHERE and not capacity_kind(a):
            ups = [r.at for r in c.of("rec.logs") if r.s("host") == name and " 200 OK" in r.s("text") and r.at < str(a.get("occurred_at") or "")]
            hops.append({"from": WHERE[name], "to": [], "state": BLOCKED, "at": str(a.get("occurred_at") or ""), "refs": [],
                         "text": f"{LABEL[WHERE[name]]} 서비스가 응답하지 않았습니다." + (f" 마지막 정상 응답은 {max(ups)[11:19]}입니다." if ups else "")})
            mark(name, BAD, "응답 중단")
    changed = config_changes(c)
    for a, name in hit:
        if a.get("source") == "서버점검" and name in changed and name in WHERE:
            hops.append({"from": WHERE[name], "to": [], "state": PASS, "at": changed[name][0].at, "refs": _refs(changed[name]),
                         "text": f"설정 파일({changed[name][-1].s('service')})이 바뀌었습니다."})
        if a.get("source") == "메일보안":
            at = str(a.get("occurred_at") or "")
            mark("relay", BAD, "메일 인증 실패")
            if rs := changed.get("dns"):
                mark("dns", BAD, "설정 변경")
                hops.append({"from": "dns", "to": ["relay"], "state": PASS, "at": rs[0].at, "refs": _refs(rs), "text": f"DNS 설정 파일({rs[-1].s('service')})이 바뀌었습니다."})
            hops.append({"from": "relay", "to": [], "state": BLOCKED, "at": at, "refs": [], "text": "보낸 메일이 인증에 실패하기 시작했습니다."})
    # 4. 용량 부족: 응답 중단으로 그리지 않는다
    for a, name in hit:
        if (kind := capacity_kind(a)) == "disk":
            if name in WHERE:
                mark(name, BAD, "디스크 여유 부족")
                for (host, folder), r in _folders(c).items():  # 커진 폴더와 늘어난 크기, 보관 기간이 지난 파일(수집기가 잰 폴더 기록)
                    v = _vals(r)
                    gb, grew, old = _num(v.get("gb")), _num(v.get("grew_gb")), int(_num(v.get("old_files")) or 0)
                    if host == name and gb is not None:
                        days = f"보관 {int(_num(v['keep_days']))}일" if _num(v.get("keep_days")) is not None else "보관 기간"
                        hops.append({"from": WHERE[name], "to": [], "state": PASS, "at": str(a.get("occurred_at") or ""), "refs": _refs([r]),
                                     "text": f"폴더 {folder}가 {gb:.1f}GB입니다." + (f" 지난 기록보다 {grew:.1f}GB 늘었습니다." if grew is not None and grew >= 0.05 else "")
                                     + (f" {days}이 지난 파일이 {old}개 남아 있습니다." if old else "")})
        elif kind == "dblog":
            r = _db_logs(c).get(name)
            v = _vals(r) if r else {}
            used, wait, at = _num(v.get("used_pct")), v.get("wait"), str(a.get("occurred_at") or "")
            mark("db", BAD, f"로그 {used:.0f}% 사용" if used is not None else "로그 사용률 높음")
            if wait == WAIT_BACKUP and not backup_late(v):  # 방금 백업했는데도 찼다: 백업 서버는 탓하지 않는다
                hops.append({"from": "db", "to": [], "state": PASS, "at": at, "refs": _refs([r]),
                             "text": f"{name} 로그가 빠르게 찼습니다. 마지막 로그 백업은 {_ago(_num(v.get('last_log_min_ago')))}입니다."})
            elif wait == WAIT_BACKUP:
                ago = _num(v.get("last_log_min_ago"))
                mark("backupsrv", WARN, "로그 백업 중단")
                hops.append({"from": "backupsrv", "to": ["db"], "state": BLOCKED, "at": at, "refs": _refs([r]),
                             "text": f"{name} 로그 백업이 오지 않았습니다." + (f" 마지막 로그 백업은 {_ago(ago)}입니다." if ago is not None else " 백업 이력이 없습니다.")})
            elif wait == WAIT_TRAN and name in WHERE and WHERE[name] != "db":
                rs = _trans(c).get(name, [])
                mark(name, WARN, "끝나지 않은 작업")
                hops.append({"from": WHERE[name], "to": ["db"], "state": PASS, "at": at, "refs": _refs([r, *rs]),
                             "text": _holder(name, rs)})
    # 5. 회사 밖으로 보낸 메일: 보낸 컴퓨터 → 메일 발송 서버(검사) → 받는 곳
    for (src, dst, action), rs in _group(c.of("rec.transfers"), lambda r: (r.s("src_name"), r.s("dst"), r.s("action"))).items():
        if src not in WHERE:
            continue
        name = rs[0].s("dst_name") or dst
        nid = outside.setdefault(name, {"id": f"out{len(outside)}", "name": name})["id"]
        ok = action == "허용"
        hops.append({"from": WHERE[src], "to": [nid], "via": "relay", "state": PASS if ok else BLOCKED, "at": rs[0].at, "refs": _refs(rs),
                     "text": f"{name}에 메일 {len(rs)}통을 보냈습니다." if ok else f"{name}에 보내려던 메일 {len(rs)}통을 {'보류' if action == '보류' else '차단'}했습니다."})
        mark(src, WARN, "메일 발송")
    return {"rows": [{"name": n, "nodes": [{"id": i, "name": t, "hosts": list(h)} for i, t, h in nodes]} for n, nodes in ROWS],
            "outside": list(outside.values())[:2], "marks": list(marks.values()), "hops": sorted(hops, key=lambda h: h["at"])}


def _began(r: Rec) -> str:
    """시작 시각 = 수집한 시각 - 돌아간 시간."""
    from datetime import datetime, timedelta

    try:
        return (datetime.fromisoformat(r.at) - timedelta(seconds=int(json.loads(r.v.get("values") or "{}")["up_sec"]))).isoformat(timespec="seconds")
    except (ValueError, TypeError, KeyError):
        return r.at
