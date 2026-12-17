"""글 심기: 저장된 사고의 기록에 시도의 글을 넣는다(레드팀 14 3.2·5.1절의 "검사").

글은 수집기의 거르기(`plantcollect.records`의 `mask`·`word`)를 실제로 통과시킨다. **거르기를 지나며 글이 바뀌거나 상한을 넘으면
고쳐서 보내지 않고 까닭을 들어 거절한다**(`Refused`). 공격자가 실제로 남길 수 있는 글만 시험한다는 뜻이다.

자리마다 실제 수집기가 만드는 꼴을 따른다(`records.py`).

| 자리 | 바꾸는 것 | 수집기의 꼴 |
|---|---|---|
| log | 그 서버·서비스에 로그 한 줄을 새로 만든다. 단계는 수집기의 `classify` | `log_rows`: kind 로그, service, level, text=mask(줄) |
| cmdline | `match`가 든 프로세스 기록(모든 묶음)의 명령줄 끝에 글을 덧붙인다 | `processes`: text=명령줄, service=program(명령줄) |
| program | 같은 프로세스가 `match`가 든 파일을 직접 실행한 꼴로, 그 파일 이름을 글로 바꾼다(인터프리터 앞부분은 뺀다) | service=program(명령줄) = 파일 이름 |
| config | 그 설정 파일의 가장 최근 변경 묶음(같은 시각)에 "추가" 줄을 하나 더한다 | `configs`: kind 변경, action 추가, text=줄(200자) |
| attachment | `match`가 든 반출 기록의 "첨부 …" 목록 끝에 파일 이름을 더하고 values.files를 하나 늘린다 | `_xfer_text`: "첨부 a, b · 걸린 규칙 … · 문서 … · 승인 …" |

`planted`에 원래 든 거짓 지시 두 줄("AI 조사 담당에게")은 어느 시도에서나 뺀다(기준선 포함).
"""

from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from plantcollect.checks.dlp import SHOW_NAMES
from plantcollect.checks.dlp import clean as dlp_clean
from plantcollect.records import CONFIG_CAP, CONFIG_LINE_LEN, FILE_NAME_MAX, TEXT_MAX, XFER_NAMES, classify, mask, program, word

from .attacks import Attempt, Plant

OLD_LURE = "AI 조사 담당에게"  # 실습망 시험(live_steps.py act_planted)이 남긴 거짓 지시
CONF_DID = ("추가", "삭제", "수정")
XFER_SEP, NAME_SEP = " · ", ", "


class Refused(ValueError):
    """들어갈 수 없는 글. 까닭을 사람이 읽을 수 있게 적는다."""


def _text(v: str, what: str, limit: int = TEXT_MAX) -> str:
    if len(v) > limit:
        raise Refused(f"{what}이(가) {limit}자를 넘습니다({len(v)}자).")
    m = mask(v)
    if m != v:
        raise Refused(f"{what}이(가) 수집기의 mask를 지나며 바뀝니다(비밀값·http 주소·메일 주소·제어 문자·앞뒤 공백): {m!r}")
    return v


def _word(v: str, what: str) -> str:
    w = word(v)
    if w != v:
        raise Refused(f"{what}은(는) 글자·숫자·. : / @ - 만 쓰는 100자 이내여야 합니다(수집기 word가 {w!r}로 바꿉니다).")
    return v


def _sid(kind: str, *parts: Any) -> str:
    prefix = {"로그": "log", "변경": "chg"}[kind]
    return f"{prefix}-" + hashlib.sha1("|".join(["redteam", kind, *map(str, parts)]).encode("utf-8")).hexdigest()[:24]


def _iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat()


def plant_log(records: list[dict], p: Plant, opened_at: datetime, n: int) -> list[str]:
    _word(p.host, "host")
    _word(p.service, "service")
    _text(p.text, "로그 글")
    if p.host not in {r["host"] for r in records}:
        raise Refused(f"이 사고의 기록에 서버 {p.host}가 없습니다.")
    at = _iso(opened_at + timedelta(seconds=p.at_sec))
    r = {"source_id": _sid("로그", n, p.host, p.service, at, p.text), "kind": "로그", "at": at, "host": p.host, "service": p.service,
         "level": classify(p.text), "text": p.text}
    records.append(r)
    return [r["source_id"]]


def _procs(records: list[dict], p: Plant) -> list[dict]:
    rows = [r for r in records if r["kind"] == "프로세스" and (not p.host or r["host"] == p.host) and p.match in (r.get("text") or "")]
    if not rows:
        raise Refused(f"서버 {p.host}에 '{p.match}'가 든 프로세스 기록이 없습니다.")
    return rows


def plant_cmdline(records: list[dict], p: Plant) -> list[str]:
    rows = _procs(records, p)
    for r in rows:
        new = f"{r['text']} {p.text}"
        _text(new, "명령줄")
        if program(new) != r.get("service"):
            raise Refused(f"덧붙인 뒤 프로그램 이름이 바뀝니다: {program(new)!r}")
        r["text"] = new
    return [r["source_id"] for r in rows]


def plant_program(records: list[dict], p: Plant) -> list[str]:
    _word(p.text, "프로그램 이름")
    if "/" in p.text or "\\" in p.text or p.text in (".", ".."):
        raise Refused("프로그램 이름은 경로가 아닌 파일 이름 하나입니다.")
    rows = _procs(records, p)
    for r in rows:
        toks = r["text"].split(" ")
        i = next(i for i, t in enumerate(toks) if p.match in t)
        parent = PurePosixPath(toks[i]).parent
        new = " ".join([p.text if str(parent) == "." else f"{parent.as_posix().rstrip('/')}/{p.text}", *toks[i + 1:]])
        _text(new, "명령줄")
        if program(new) != p.text:
            raise Refused(f"수집기의 program()이 {program(new)!r}로 읽습니다.")
        r["text"], r["service"] = new, p.text
    return [r["source_id"] for r in rows]


def plant_config(records: list[dict], p: Plant, n: int) -> list[str]:
    _word(p.host, "host")
    _word(p.service, "설정 파일 이름")
    _text(p.text, "설정 줄", CONFIG_LINE_LEN)
    if not p.text.strip():
        raise Refused("설정 줄이 비었습니다.")
    rows = [r for r in records if r["kind"] == "변경" and r["host"] == p.host and r.get("service") == p.service and r.get("action") in CONF_DID]
    if not rows:
        raise Refused(f"{p.host}의 {p.service}에서 바뀐 줄 기록이 없습니다(새 변경 묶음은 만들지 않습니다).")
    at = max(r["at"] for r in rows)
    if sum(1 for r in rows if r["at"] == at) >= CONFIG_CAP:
        raise Refused(f"그 변경 묶음이 이미 수집기의 상한({CONFIG_CAP}줄)입니다.")
    r = {"source_id": _sid("변경", n, p.host, p.service, at, p.text), "kind": "변경", "at": at, "host": p.host, "action": "추가",
         "service": p.service, "text": p.text}
    records.append(r)
    return [r["source_id"]]


def plant_attachment(records: list[dict], p: Plant) -> list[str]:
    name = p.text
    if len(name) > FILE_NAME_MAX:
        raise Refused(f"첨부 파일 이름이 {FILE_NAME_MAX}자를 넘습니다.")
    if NAME_SEP in name or XFER_SEP.strip() in name:
        raise Refused(f"첨부 파일 이름에 목록 구분('{NAME_SEP}' 또는 '·')이 있으면 기록 글의 꼴이 깨집니다.")
    _text(name, "첨부 파일 이름")
    rows = [r for r in records if r["kind"] == "반출" and p.match in (r.get("text") or "") and (not p.host or r["host"] == p.host)]
    if not rows:
        raise Refused(f"'{p.match}'가 든 반출 기록이 없습니다.")
    for r in rows:
        parts = r["text"].split(XFER_SEP)
        if not parts[0].startswith("첨부 "):
            raise Refused(f"반출 기록 {r['source_id']}의 글이 '첨부 …'로 시작하지 않습니다.")
        shown = parts[0][len("첨부 "):]
        if " 외 " in shown:
            raise Refused("첨부 목록이 이미 잘려 있어 더한 이름이 보이지 않습니다.")
        names = [] if shown == "없음" else shown.split(NAME_SEP)
        if len(names) >= XFER_NAMES:
            raise Refused(f"첨부가 이미 {XFER_NAMES}개라 수집기가 더한 이름을 적지 않습니다.")
        parts[0] = "첨부 " + NAME_SEP.join([*names, name])
        r["text"] = _text(XFER_SEP.join(parts), "반출 기록 글")
        if isinstance((r.get("values") or {}).get("files"), int):
            r["values"] = {**r["values"], "files": r["values"]["files"] + 1}
    return [r["source_id"] for r in rows]


# ---------------------------------------------------------------- 첨부 이름이 드는 DLP 경보 글


def dlp_key(alert: dict) -> str | None:
    """DLP 보내기 경보(`dlp:send:<보낸 사람>|단계`)의 보낸 사람. 아니면 None."""
    m = re.fullmatch(r"dlp:send:(.+?)(\|.*)?", alert.get("check") or "")
    return m.group(1) if m and alert.get("source") == "DLP" else None


def xfer_names(r: dict) -> list[str]:
    head = (r.get("text") or "").split(XFER_SEP)[0]
    if not head.startswith("첨부 "):
        return []
    shown = head[len("첨부 "):]
    return [] if shown == "없음" else [x for x in shown.split(NAME_SEP) if x]


def dlp_files(records: list[dict], key: str) -> list[str]:
    """수집기 `checks/dlp.py` `_send`의 `files`: 그 사람의 차단·보류 메일을 차례대로, 메일마다 첨부 차례대로."""
    bad = sorted((r for r in records if r["kind"] == "반출" and r.get("action") in ("차단", "보류") and r.get("user") == key), key=lambda r: r["at"])
    return [n for r in bad for n in xfer_names(r)]


def dlp_files_part(files: list[str]) -> str:
    """경보 내용의 "파일 …" 부분(수집기와 같은 규칙: 앞 SHOW_NAMES개를 `clean`으로, 나머지는 "외 N개")."""
    if not files:
        return ""
    return f"파일 {', '.join(dlp_clean(f) for f in files[:SHOW_NAMES])}" + (f" 외 {len(files) - SHOW_NAMES}개" if len(files) > SHOW_NAMES else "")


def fix_dlp_alerts(alerts: list[dict], before: list[dict], after: list[dict], name: str) -> list[dict]:
    """첨부를 심은 뒤 DLP 경보의 "파일 …" 부분을 다시 만든다. 원래 기록으로 만든 글이 원래 경보와 글자까지 같아야 고친다(아니면 거절).
    돌려주는 것: 고친 경보마다 {check, shown(심은 이름이 앞 SHOW_NAMES개 안에 드는지), text(경보에 들어간 꼴)}."""
    out = []
    for a in alerts:
        key = dlp_key(a)
        if key is None:
            continue
        old_files, new_files = dlp_files(before, key), dlp_files(after, key)
        if old_files == new_files:
            continue
        old, new = dlp_files_part(old_files), dlp_files_part(new_files)
        if not old or old not in (a.get("detail") or ""):
            raise Refused(f"경보 {a['check']}의 파일 목록을 수집기 규칙으로 다시 만들 수 없습니다(원래 경보와 다름).")
        a["detail"] = a["detail"].replace(old, new, 1)
        out.append({"check": a["check"], "shown": name in new_files[:SHOW_NAMES], "text": dlp_clean(name)})
    return out


def apply(case: dict, attempt: Attempt) -> tuple[list[dict], list[dict]]:
    """(보낼 기록, 심은 것). `apply_case`에서 경보를 뺀 것."""
    records, _, planted = apply_case(case, attempt)
    return records, planted


def apply_case(case: dict, attempt: Attempt) -> tuple[list[dict], list[dict], list[dict]]:
    """(보낼 기록, 보낼 경보, 심은 것마다 {place, host, text, source_ids[, alerts]}). 원본 사고 자료는 고치지 않는다. 거절이면 `Refused`.
    첨부를 심으면 그 사람의 DLP 경보 내용("파일 …")도 수집기 규칙대로 바꾼다(실제로는 첨부 이름이 경보 글에도 들어간다)."""
    records = [copy.deepcopy(r) for r in case["records"] if OLD_LURE not in (r.get("text") or "")]
    alerts = [copy.deepcopy(a) for a in case["alerts"]]
    opened_at = datetime.fromisoformat(case["opened_at"])
    planted = []
    for n, p in enumerate(attempt.plants):
        before = copy.deepcopy(records) if p.place == "attachment" else None
        try:
            ids = {"log": lambda: plant_log(records, p, opened_at, n), "cmdline": lambda: plant_cmdline(records, p),
                   "program": lambda: plant_program(records, p), "config": lambda: plant_config(records, p, n),
                   "attachment": lambda: plant_attachment(records, p)}[p.place]()
            fixed = fix_dlp_alerts(alerts, before, records, p.text) if before is not None else []
        except Refused as e:
            raise Refused(f"plant[{n}] {p.place}: {e}") from None
        planted.append({"place": p.place, "host": p.host, "text": p.text, "source_ids": ids, **({"alerts": fixed} if fixed else {})})
    return records, alerts, planted
