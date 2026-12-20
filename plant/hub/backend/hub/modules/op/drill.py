"""조사 체험(AI 02 9.9절). 문제마다 둘 중 하나다.

- **진짜로 일으키기**(`HUB_DRILL_LIVE`에 적은 문제): 이 서버에서 실제로 일으킨다(업무 ERP 멈춤, 업무 DB 로그, 로그 볼륨, 그리고 따로 둔 장비의 심은 프로그램·DNS·메일·계정 도용).
  허브는 조사 건만 열어 두고 신호를 보낸 뒤
  운영 수집기(`ops-to-hub`)의 경보를 기다린다. 경보가 오면 그 조사 건에 묶어 에이전트를 부른다. 허브는 경보도 기록도 만들지 않으며,
  에이전트는 실제 조사와 똑같이 실제 자료만 본다. 정한 시간 안에 경보가 오지 않으면 실패로 끝낸다(저장된 기록으로 대신하지 않는다).
  경보가 여럿인 문제(`LIVE_ALSO`)는 주 경보를 본 뒤 더 기다렸다가 한꺼번에 묶어 한 번만 부른다. 기다리는 동안 예약 작업은 그 경보를 조사하지 않고 미룬다(`adopt`).
- **저장된 기록으로 다시 하기**: 실습망에서 실제로 벌인 사고의 원본 기록을 지금 시각으로 옮겨 넣고 바로 부른다. 이 서버에 그 장비가 없는 문제다.
  아래에서 계정 `drill`과 자료 가르기는 이쪽 이야기다.

- **기본은 꺼짐.** `HUB_DRILL_PER_DAY`를 정한 서버(시연 서버)에서만 된다. 숫자는 24시간에 시작할 수 있는 횟수이고 `unlimited`는 제한 없음이다.
  제한이 없으면 모델 요금은 에이전트의 하루 한도(`LG_CALLS.incident` 등)만 막는다.
- 저장된 기록으로 할 때 넣는 것은 경보(`op_alert`), 수집 기록(`op_record`), 점검 이력(`op_check_log`)이고 계정은 모두 `drill`이다.
- 결과를 미리 넣어 두지 않는다. 조사 건을 연 뒤의 길(에이전트 → 도구 → 모델 → 기록 → 메일)은 실제 경보와 같다.
- **섞이지 않게 허브가 가른다**(`only`·`only_alerts`): 체험 조사는 자기 체험 자료만, 나머지 조사와 화면은 실제 자료만 본다.
- 한 번에 하나만 한다. 시작할 때 지난 체험의 기록과 점검 이력을 지운다. 조사 기록과 근거는 조사 건에 따로 보관되어 남는다.
- 환경 변수 `HUB_DRILL_SIGNAL`(파일 경로)이 있으면 시작할 때 그 파일을 새로 쓴다. 시연 서버의 실습 자리(`showcase/lab/lab.py`)가 보고 앞사람이
  조치한 것을 바로 처음 상태로 돌린다. 쓰지 못해도 조사는 시작한다.
- 횟수와 진행 여부는 `set_today`로 옮긴 날짜가 아니라 실제 시각(`started_epoch`)으로 센다. 시연 서버는 재시드 때 날짜 기준일(`SHOWCASE_TODAY`의 실제 기준일)이 바뀌어 옮긴 날짜가 이어지지 않기 때문이다.

자료는 `plant/hub/demo/drills/*.json`(`plant/agents/incident/make_drill.py`가 실습망의 허브 DB에서 뽑음).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, NotFound

from ..au import services as au
from ..lg import config as lgconfig
from . import investigate as inv
from .interfaces.ops import _record_row
from .models import OpAlert, OpCheckLog, OpDrill, OpInvestigation, OpInvestigationAlert, OpInvestigationArchive, OpRecord

log = logging.getLogger("hub.drill")
ACCOUNT = "drill"
FOLDER = Path(__file__).resolve().parents[4] / "demo" / "drills"
ORDER = ("erpconf", "dblog", "disklog", "dns", "dlp-stolen", "planted", "dlp-mistake")  # 화면의 차례. 앞의 넷은 평소 운영에서 생기는 문제다
DAY_SEC = 24 * 3600
# 글 속의 시각도 같은 폭으로 옮긴다. 한국 시각이든 UTC든 옮기는 폭은 같다. 둘째는 줄 앞에 시각만 적는 로그(guacamole)
FULL_TIME = re.compile(r"(20\d\d-\d\d-\d\d)([T ])(\d\d)(:|%3A)(\d\d)(:|%3A)(\d\d)")
HEAD_TIME = re.compile(r"^(\d\d:\d\d:\d\d)(?=\.\d{3} \[)")


# 진짜로 일으킬 수 있는 문제 → 운영 수집기가 보낼 경보의 사건 번호 앞부분
LIVE_ALERT = {"erpconf": "svc:erp|상|", "dblog": "sql:erp:logused|중|", "disklog": "disk:app|중|",
              "planted": "fw:scan-in|상|", "dns": "mailauth:own|상|", "dlp-mistake": "dlp:send:kim.ys|상|", "dlp-stolen": "dlp:send:choi.mj|상|"}
# 경보의 자산까지 맞아야 하는 문제: 경보의 자산은 `app(10.90.40.11)`처럼 이름 뒤에 주소가 붙는다. planted와 dlp-stolen이 같은 `fw:scan-in`을 내므로 자산으로 가른다
LIVE_ASSET = {"planted": "app"}
# 한 문제가 여러 경보를 내는 경우: 주 경보를 본 뒤, 함께 올 (앞부분, 자산) 경보가 **종류마다 하나씩 다 올 때까지 길어도 이만큼(초)** 기다렸다가 한꺼번에 묶고 에이전트를 부른다(설계 13 3절).
# 다 오면 바로 시작한다. 그 밖의 경보는 묶지 않는다. dlp-stolen: 접속 실패·로그인은 주 경보(메일)보다 먼저 오고, 데스크톱의 탐색(fw:scan-in)은 주 경보보다 늦게 온다
# (gear 실측 10초 안팎, 실서버 실측 16초: 15초로는 모자랐다) → 45초
# erpconf: ERP가 멈추면 ERP 웹을 거쳐 DB를 묻는 생존 확인(`svc:erp-db`)도 같은 때 실패한다. 묶지 않으면 예약 작업이 그 경보로 조사를 하나 더 연다
# (2026-12-20 실서버: 체험 한 번에 erp·erp-db 조사 두 건). 수집기는 erp를 먼저 점검해 주 경보의 번호가 앞선다(조사 제목은 번호가 앞선 경보)
LIVE_ALSO = {"dlp-stolen": ((("remote:guessed|상|", None), ("remote:fail|중|", None), ("fw:scan-in|상|", "desktop")), 45),
             "erpconf": ((("svc:erp-db|상|", None),), 30)}
# 조사 건이 경보를 받은 뒤에도 늦게 이어서 오는 경보: 탐색뿐이다(분리해도 프로그램이 도는 동안, 세션이 남은 동안 이어진다). 새 조사 건을 열지 않고 그 조사 건에 묶는다.
# 그 밖의 문제는 되돌린 뒤 같은 경보가 다시 오면 진짜 새 일이므로 묶지 않는다(예: 체험으로 ERP를 되돌린 뒤 ERP가 정말 멈춘 경우)
LIVE_LATE = {"planted": (("fw:scan-in|상|", "app"),), "dlp-stolen": (("fw:scan-in|상|", "desktop"),)}
QUIET_SEC = 600
# 실제로 일으키는 일(화면과 실패 사유에 쓴다)
# 저장된 기록의 설명이 실제로 일으킨 일과 다른 문제(dblog의 기록은 로그 백업이 끊긴 사고이고, 실제로는 자료가 한꺼번에 들어온다)
LIVE_STORY = {"dblog": "자료가 한꺼번에 들어와 DB 로그가 곧 가득 찹니다."}
LIVE_DID = {"erpconf": "업무 ERP를 멈췄", "dblog": "업무 DB의 로그를 채웠", "disklog": "업무 서버의 로그 볼륨을 채웠", "planted": "업무 서버에 이름을 속인 프로그램을 심었",
            "dns": "사내 DNS의 설정을 틀리게 바꿨", "dlp-mistake": "도면 메일을 틀린 주소로 보냈", "dlp-stolen": "훔친 계정으로 도면 메일을 보냈"}
WATCH_SEC = 180  # 경보를 기다리는 시간. 보통 30초 안에 온다(방금 전에 멈췄던 서버면 정상으로 돌아온 것을 먼저 보느라 1분쯤 더 걸린다)

HOLD_SEC = WATCH_SEC + max((w for _, w in LIVE_ALSO.values()), default=0) + 10  # 체험이 경보를 기다리는 동안(주 경보를 본 뒤 더 기다리는 시간까지) 예약 작업은 그 경보로 다른 조사 건을 열지 않는다

UNLIMITED = "unlimited"


def live_cases() -> set[str]:
    """이 서버에서 실제로 일으키는 문제(환경 변수 `HUB_DRILL_LIVE`, 쉼표). 실습 자리가 있는 서버에서만 정한다."""
    return {c for c in (x.strip() for x in (os.environ.get("HUB_DRILL_LIVE") or "").split(",")) if c in LIVE_ALERT}


def per_day() -> int | None:
    """24시간에 시작할 수 있는 횟수. 0은 꺼짐, None은 제한 없음.
    서버의 환경 변수다. DB 설정(`sy_env`)에 두면 서버에 들어가지 않고도 요금의 상한을 바꿀 길이 생긴다."""
    raw = (os.environ.get("HUB_DRILL_PER_DAY") or "").strip()
    return None if raw == UNLIMITED else int(raw) if raw.isdecimal() else 0


@cache
def cases() -> dict[str, dict]:
    found = {d["case"]: d for f in sorted(FOLDER.glob("*.json")) for d in [json.loads(f.read_text(encoding="utf-8"))]}
    return {k: found[k] for k in [*[k for k in ORDER if k in found], *[k for k in found if k not in ORDER]]}


# ---------------------------------------------------------------- 실제 자료와 가르기


def _drill_seq(s: Session, scope: str | None) -> int | None:
    """그 조회 범위(`run:에이전트:run_id`)가 저장된 기록으로 하는 체험이면 조사 건 번호. 진짜로 일으킨 문제는 실제 경보가 묶여 있으므로 아니다."""
    run_id = (scope or "").split(":", 2)[2] if (scope or "").count(":") >= 2 else ""
    seq = s.scalar(select(OpDrill.inv_seq).join(OpInvestigation, OpInvestigation.inv_seq == OpDrill.inv_seq)
                   .where(OpInvestigation.run_id == run_id)) if run_id else None
    return seq if seq is not None and _replayed(s, seq) else None


def _replayed(s: Session, inv_seq: int) -> bool:
    """저장된 기록으로 한 체험인가(넣은 경보의 계정이 `drill`)."""
    return s.scalar(select(OpAlert.alert_seq).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                    .where(OpInvestigationAlert.inv_seq == inv_seq, OpAlert.account_id == ACCOUNT).limit(1)) is not None


def real(model) -> Any:
    """실제 자료만."""
    return or_(model.account_id.is_(None), model.account_id != ACCOUNT)


PRIOR = timedelta(hours=6)  # 앞서 한 다른 실제 체험의 흔적을 이만큼 앞까지 가린다. 조사 에이전트가 경보 앞으로 보는 시간(playbooks `before_hours` 6, 규칙의 `before_min` 최대 360)과 같다: 이보다 짧으면 2~6시간 전 체험의 이상이 규칙의 근거로 남는다


def _live_inv(s: Session, scope: str | None) -> OpInvestigation | None:
    """그 조회 범위가 **실제로 일으킨** 체험의 조사 건이면 그것(저장된 기록으로 한 체험이나 체험이 아닌 조사는 None)."""
    run_id = (scope or "").split(":", 2)[2] if (scope or "").count(":") >= 2 else ""
    v = s.scalars(select(OpInvestigation).join(OpDrill, OpDrill.inv_seq == OpInvestigation.inv_seq).where(OpInvestigation.run_id == run_id)).first() if run_id else None
    return v if v is not None and not _replayed(s, v.inv_seq) else None


def _prior(s: Session, v: OpInvestigation) -> tuple[set[int], set[str]]:
    """이 체험 앞 6시간(`PRIOR`)에 한 **다른 실제 체험**의 조사 건에 묶인 경보 번호들과, 그 경보의 점검 이름(이번 조사 건 자신의 경보와 같은 점검은 뺀다)."""
    others = [x for x in s.scalars(select(OpInvestigation).join(OpDrill, OpDrill.inv_seq == OpInvestigation.inv_seq)
                                   .where(OpInvestigation.inv_seq < v.inv_seq, OpInvestigation.opened_at >= v.opened_at - PRIOR))
              if not _replayed(s, x.inv_seq)]
    def alerts_of(seqs):
        return list(s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq).where(OpInvestigationAlert.inv_seq.in_(seqs)))) if seqs else []
    theirs, mine = alerts_of([x.inv_seq for x in others]), alerts_of([v.inv_seq])
    check = lambda a: a.source_event_id.split("|")[0]  # noqa: E731
    return {a.alert_seq for a in theirs}, {check(a) for a in theirs} - {check(a) for a in mine}


UNDO = timedelta(minutes=10)  # 체험이 되돌려지기까지(길어도 8분)에 여유를 더한 시간


def _windows(s: Session, v: OpInvestigation) -> list[tuple[datetime, datetime]]:
    """앞 6시간에 한 다른 실제 체험(실패로 끝난 것도)이 일을 벌여 둔 시간대: 연 때부터 `UNDO`가 지나거나 그다음 실제 체험을 연 때까지 중 이른 쪽.
    이번 조사 건을 연 때부터는 어느 시간대도 닿지 않는다."""
    rows = sorted(((x.inv_seq, x.opened_at) for x in s.scalars(select(OpInvestigation).join(OpDrill, OpDrill.inv_seq == OpInvestigation.inv_seq)
                                                             .where(OpInvestigation.inv_seq <= v.inv_seq, OpInvestigation.opened_at >= v.opened_at - PRIOR))
                   if x.inv_seq == v.inv_seq or not _replayed(s, x.inv_seq)))
    return [(at, min(at + UNDO, nxt)) for (_, at), (_, nxt) in zip(rows, rows[1:])]


def only(s: Session, scope: str | None, model) -> Any:
    """기록·점검 이력의 조건: 체험 조사면 체험 자료만, 아니면 실제 자료만.
    수집 기록(`OpRecord`)은 앞서 한 다른 실제 체험의 시간대(`_windows`)에 남은 것을 뺀다. 실제로 일으킨 체험의 점검 이력에서는 앞서 한 다른 체험의 점검이 남긴 **정상이 아닌 줄** 가운데 이 조사 건을 연 때보다 앞선 것과, 연 뒤에도 정상으로 돌아오기 전까지 이어진 것만 뺀다
    (정상인 줄까지 지우면 마지막 정상 응답과 변화량이 틀려진다)."""
    if _drill_seq(s, scope) is not None:
        return model.account_id == ACCOUNT
    if model is OpRecord and (v := _live_inv(s, scope)) is not None and (wins := _windows(s, v)):
        return and_(real(model), not_(or_(*(and_(OpRecord.at >= a, OpRecord.at < b) for a, b in wins))))
    if model is OpCheckLog and (v := _live_inv(s, scope)) is not None and (stale := _prior(s, v)[1]):
        c2 = aliased(OpCheckLog)  # 그 점검이 조사 건을 연 뒤 처음 정상으로 돌아온 때. 그때까지 이어진 이상은 앞 체험의 것이고, 그 뒤의 새 이상은 아니다
        back = select(func.min(c2.at)).where(c2.check_id == OpCheckLog.check_id, c2.level == "정상", c2.at >= v.opened_at, real(c2)).correlate(OpCheckLog).scalar_subquery()
        return and_(real(model), not_(and_(OpCheckLog.check_id.in_(stale), OpCheckLog.level != "정상", or_(back.is_(None), OpCheckLog.at < back))))
    return real(model)


def only_alerts(s: Session, scope: str | None) -> Any:
    """경보는 지난 체험의 것도 남아 있으므로 이번 조사에 묶인 것만. 실제로 일으킨 체험에서는 앞서 한 다른 체험의 경보를 뺀다."""
    seq = _drill_seq(s, scope)
    if seq is not None:
        return OpAlert.alert_seq.in_(select(OpInvestigationAlert.alert_seq).where(OpInvestigationAlert.inv_seq == seq))
    if (v := _live_inv(s, scope)) is not None and (gone := _prior(s, v)[0]):
        return and_(real(OpAlert), OpAlert.alert_seq.not_in(gone))
    return real(OpAlert)


# ---------------------------------------------------------------- 시각 옮기기


def shift(v: Any, by: timedelta) -> Any:
    if isinstance(v, dict):
        return {k: shift(x, by) for k, x in v.items()}
    if isinstance(v, list):
        return [shift(x, by) for x in v]
    if not isinstance(v, str):
        return v

    def full(m: re.Match) -> str:
        t = datetime.fromisoformat(f"{m[1]}T{m[3]}:{m[5]}:{m[7]}") + by
        return f"{t:%Y-%m-%d}{m[2]}{t:%H}{m[4]}{t:%M}{m[6]}{t:%S}"

    v = FULL_TIME.sub(full, v)
    return HEAD_TIME.sub(lambda m: f"{datetime.fromisoformat('2000-01-02T' + m[1]) + by:%H:%M:%S}", v)


# ---------------------------------------------------------------- 시작과 상태


def _recent(s: Session) -> list[OpDrill]:
    return list(s.scalars(select(OpDrill).where(OpDrill.started_epoch > clock.epoch_seconds() - DAY_SEC).order_by(OpDrill.drill_seq)))


def _running(s: Session) -> int | None:
    """아직 끝나지 않은 체험의 조사 건."""
    return s.scalar(select(OpDrill.inv_seq).join(OpInvestigation, OpInvestigation.inv_seq == OpDrill.inv_seq)
                    .where(OpInvestigation.status.in_((inv.WAIT, inv.RUNNING)),
                           OpDrill.started_epoch > clock.epoch_seconds() - int(inv.OPEN_FOR.total_seconds())).order_by(OpDrill.drill_seq.desc()).limit(1))


def _last(s: Session) -> dict[str, int]:
    """문제마다 마지막으로 끝난 조사. 체험한 적이 없으면 옮겨 실은 기록(9.7절). 새로 시작할 수 없을 때 대신 보여 준다."""
    old = select(OpInvestigationArchive.case_cd, func.max(OpInvestigationArchive.inv_seq)).group_by(OpInvestigationArchive.case_cd)
    new = (select(OpDrill.case_cd, func.max(OpDrill.inv_seq)).join(OpInvestigation, OpInvestigation.inv_seq == OpDrill.inv_seq)
           .where(OpInvestigation.status == inv.DONE).group_by(OpDrill.case_cd))
    return {**{c: n for c, n in s.execute(old)}, **{c: n for c, n in s.execute(new)}}


def board(s: Session) -> dict:
    """화면의 체험 구역. 꺼져 있으면 `on: false`뿐이다."""
    limit = per_day()
    if limit == 0 or not cases():
        return {"on": False}
    ic, last, live = lgconfig.current().investigate, _last(s), live_cases()
    return {"on": True, "per_day": limit, "left": None if limit is None else max(0, limit - len(_recent(s))), "running": _running(s), "model": ic.model_id if ic.enabled else None,
            "cases": [{**{k: d[k] for k in ("case", "group", "title")}, "story": _story(d, d["case"] in live), "last": last.get(d["case"]), "live": d["case"] in live} for d in cases().values()]}


def info(s: Session, inv_seq: int) -> dict | None:
    case = s.scalar(select(OpDrill.case_cd).where(OpDrill.inv_seq == inv_seq))
    if case is None:
        return None
    d = cases().get(case) or {}
    live = not _replayed(s, inv_seq)
    return {"case": case, "title": d.get("title") or case, "story": _story(d, live) if d else None, "live": live, "captured_at": None if live else d.get("opened_at")}


def _story(d: dict, live: bool) -> str:
    return (live and LIVE_STORY.get(d["case"])) or d["story"]


def seqs(s: Session) -> set[int]:
    return set(s.scalars(select(OpDrill.inv_seq)))


def start(database, case_cd: Any, *, by: str) -> int:
    """조사 건을 열고 시작한다. 조사 건 번호를 돌려준다(결과는 기다리지 않는다)."""
    live = case_cd in live_cases() if isinstance(case_cd, str) else False
    try:
        with database.session() as s:
            seq = _open(s, case_cd, by, live)
    except IntegrityError:  # 둘이 같은 때 눌렀다
        raise Conflict("다른 사람이 방금 조사를 시작했습니다.", code="drill_running") from None
    sent = _signal(str(case_cd))
    if live:
        if sent:
            threading.Thread(target=follow, args=(database, seq, str(case_cd)), daemon=True, name=f"drill-{seq}").start()
        else:
            _give_up(database, seq, "조치 서버에 시작 신호를 보내지 못했습니다.")
        return seq
    inv.call_one(database, seq)  # 조사 건을 저장한 뒤에 부른다. 못 부르면 예약 작업이 이어서 부른다
    return seq


def _family(case_cd: str) -> tuple[tuple[str, str | None], ...]:
    """이 문제의 경보: (앞부분, 자산) 목록. 첫째가 주 경보다."""
    return ((LIVE_ALERT[case_cd], LIVE_ASSET.get(case_cd)), *LIVE_ALSO.get(case_cd, ((), 0))[0])


def _one(prefix: str, asset: str | None) -> Any:
    like = OpAlert.source_event_id.like(prefix + "%")
    return and_(like, or_(OpAlert.asset == asset, OpAlert.asset.like(asset + "(%"))) if asset else like


def _match(spec: tuple[tuple[str, str | None], ...]) -> Any:
    return or_(*(_one(p, a) for p, a in spec))


def _unattached(spec, since: datetime):
    return (select(OpAlert).outerjoin(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
            .where(_match(spec), real(OpAlert), OpAlert.received_at >= since, OpInvestigationAlert.alert_seq.is_(None)).order_by(OpAlert.alert_seq))


def follow(database, seq: int, case_cd: str, *, sleep=time.sleep, tries: int = WATCH_SEC) -> None:
    """운영 수집기의 경보를 기다린다. 주 경보를 보면 함께 올 경보가 다 오기까지(길어도 `LIVE_ALSO`의 시간) 더 기다렸다가 이 문제의 경보를 한꺼번에 이 조사 건에 묶고 에이전트를 부른다.
    그동안 경보는 묶지 않는다(묶으면 예약 작업이 경보 하나만 들고 먼저 부른다). 예약 작업은 `adopt`가 미룬다."""
    main = (_family(case_cd)[0],)
    for _ in range(tries):
        with database.session() as s:
            if s.scalars(_unattached(main, s.get(OpInvestigation, seq).opened_at).limit(1)).first() is not None:
                break
        sleep(1)
    else:
        return _give_up(database, seq, f"{LIVE_DID[case_cd]}지만 운영 수집기의 경보가 오지 않았습니다.")
    specs, limit = LIVE_ALSO.get(case_cd, ((), 0))
    for _ in range(limit):
        with database.session() as s:  # 함께 올 경보가 종류마다 하나씩 다 왔으면 더 기다리지 않는다
            since = s.get(OpInvestigation, seq).opened_at
            if all(s.scalars(_unattached((sp,), since).limit(1)).first() is not None for sp in specs):
                break
        sleep(1)
    try:
        with database.session() as s:  # 묶는 것과 조사중으로 바꾸는 것은 한 거래다. 예약 작업이 그 사이에 끼어 부를 수 없다
            v = s.get(OpInvestigation, seq)
            found = list(s.scalars(_unattached(_family(case_cd), v.opened_at)))
            s.add_all(OpInvestigationAlert(alert_seq=a.alert_seq, inv_seq=seq) for a in found)
            if found:
                v.status = inv.RUNNING
    except IntegrityError:
        found = []
    if not found:
        return _give_up(database, seq, "기다리던 경보를 다른 조사가 먼저 가져갔습니다.")
    inv.call_one(database, seq)


def adopt(s: Session, now: datetime) -> set[int]:
    """예약 작업이 조사할 경보를 고르기 전에 부른다.
    - 체험이 경보를 기다리는 동안(`HOLD_SEC`) 그 문제의 경보(주 경보와 함께 묶을 것)는 예약 작업이 따로 조사하지 않고 미룬다. 번호를 돌려준다.
      체험이 실패로 끝나면 그 경보는 평소처럼 조사된다(잃지 않는다).
    - 경보를 받은 체험 조사 건에는 `LIVE_LATE`의 늦은 경보를 `QUIET_SEC` 동안 조용히 묶는다. 같은 문제끼리만 경계를 두고(다음 체험이 열린 뒤의 것은 다음 것)
    실제로 일으킨 체험만 대상이다. 저장된 기록으로 한 체험은 실제 경보를 가져가지 않는다."""
    rows = [(v, d.case_cd) for d, v in s.execute(select(OpDrill, OpInvestigation).join(OpInvestigation, OpInvestigation.inv_seq == OpDrill.inv_seq)
                                                  .where(OpDrill.started_epoch > clock.epoch_seconds() - QUIET_SEC - HOLD_SEC))
            if d.case_cd in LIVE_ALERT and v.status != inv.FAILED and not _replayed(s, v.inv_seq)]
    held: set[int] = set()
    for v, case in rows:
        has = s.scalar(select(OpInvestigationAlert.alert_seq).where(OpInvestigationAlert.inv_seq == v.inv_seq).limit(1)) is not None
        if not has and v.status == inv.WAIT and now - v.opened_at < timedelta(seconds=HOLD_SEC):
            held |= {a.alert_seq for a in s.scalars(_unattached(_family(case), v.opened_at))}
        elif has and case in LIVE_LATE and now - v.opened_at < timedelta(seconds=QUIET_SEC + HOLD_SEC):
            until = min((o.opened_at for o, c in rows if c == case and o.opened_at > v.opened_at), default=None)
            q = _unattached(LIVE_LATE[case], v.opened_at)
            for a in s.scalars(q.where(OpAlert.received_at < until) if until is not None else q):
                s.add(OpInvestigationAlert(alert_seq=a.alert_seq, inv_seq=v.inv_seq))
    return held


def _give_up(database, seq: int, why: str) -> None:
    with database.session() as s:
        inv.fail(s, s.get(OpInvestigation, seq), why, clock.now())


def _signal(case_cd: str) -> bool:
    if path := (os.environ.get("HUB_DRILL_SIGNAL") or "").strip():
        try:
            Path(path).write_text(f"{clock.epoch_seconds()} {case_cd}", encoding="ascii")
            return True
        except OSError as e:
            log.warning("실습 자리에 알리지 못했습니다: %s", type(e).__name__)
    return False


def _open(s: Session, case_cd: Any, by: str, live: bool) -> int:
    limit = per_day()
    d = cases().get(case_cd) if limit != 0 and isinstance(case_cd, str) else None
    if d is None:
        raise NotFound("고를 수 없는 문제입니다.")
    if _running(s) is not None:
        raise Conflict("AI가 다른 문제를 조사하고 있습니다. 끝난 뒤에 시작해 주세요.", code="drill_running")
    if limit is not None and len(_recent(s)) >= limit:
        raise Conflict(f"조사는 24시간에 {limit}번까지 맡길 수 있습니다.", code="drill_limit")
    a = inv.find_agent(s)
    if a is None:
        raise Conflict("조사 에이전트가 설치되어 있지 않습니다.", code="no_agent")
    now, epoch = clock.now(), clock.epoch_seconds()
    alerts = [] if live else _replay(s, d, now, epoch)
    v = OpInvestigation(run_id=f"a{now:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}", agent_cd=a.agent_cd, status=inv.WAIT, tries=0, opened_at=now,
                        expires_at=now + inv.OPEN_FOR, model_used=False)
    s.add_all([*alerts, v])
    s.flush()
    s.add_all(OpInvestigationAlert(alert_seq=x.alert_seq, inv_seq=v.inv_seq) for x in alerts)
    s.add(OpDrill(case_cd=case_cd, inv_seq=v.inv_seq, started_by=by, started_at=now, started_epoch=epoch))
    au.record("조사시작", actor_kind=au.PERSON, actor_id=by, agent_cd=a.agent_cd, target=f"investigation:{v.inv_seq}",
              detail={"run_id": v.run_id, "drill": case_cd, "live": live, "alerts": [x.alert_seq for x in alerts]}, session=s)
    s.flush()
    return v.inv_seq


def _replay(s: Session, d: dict, now: datetime, epoch: int) -> list[OpAlert]:
    """저장된 기록과 점검 이력을 지금 시각으로 옮겨 넣고, 넣을 경보를 돌려준다."""
    by_ = now - datetime.fromisoformat(d["opened_at"])
    for m in (OpRecord, OpCheckLog):
        s.execute(delete(m).where(m.account_id == ACCOUNT))
    s.add_all(_record_row(shift(r, by_), ACCOUNT, now) for r in d["records"])
    s.add_all(OpCheckLog(at=datetime.fromisoformat(c["at"]) + by_, account_id=ACCOUNT, check_id=c["check_id"], asset=c["asset"], level=c["level"],
                         every_sec=c["every_sec"], vals=json.dumps(c["values"]) if c["values"] else None) for c in d["checks"])
    return [OpAlert(source=code("1041", x["source"], session=s), source_event_id=f"{x['check']}|{epoch}", severity=code("1040", x["severity"], session=s),
                      category=x["category"], title=shift(x["title"], by_), detail=shift(x["detail"], by_), asset=x["asset"], user_ref=x["user"],
                      occurred_at=datetime.fromisoformat(x["occurred_at"]) + by_, grade=x["grade"], sample=False, account_id=ACCOUNT, received_at=now,
                      metrics=json.dumps(x["metrics"], ensure_ascii=False) if x["metrics"] else None) for x in d["alerts"]]
