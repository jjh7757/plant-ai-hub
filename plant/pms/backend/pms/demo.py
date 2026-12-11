"""시연 seed 공통 도우미 (시연 시나리오 `docs/설계/02-시연-시나리오.md`).

시연 프로젝트 `HRS-260302-001`은 ERP에서 넘어와 일정을 세우고 지연 사례가 일어난 뒤 시연 기준일 D(2027-01-18, 월)에 이른 모습이다.
시연 seed(`pj/seed/s900_…`, `wk/seed/s910_…`, `gr/seed/s920_…`, `mf/seed/s930_…`, `rp/seed/s940_…`, `rp/seed/s990_…`)는 표에 값을 써 넣지 않고
**실제 처리를 사건 순서대로 부른다.** ERP에서 온 것은 **ERP가 실제로 보낸 본문**(`demo_fixture/erp_outbox.json`, ERP 시연 DB의 연동 대기열에서 뽑은 견본)을 ERP가 보낸
시각에 연동 수신 처리에 넣고(`erp_fixture`·`receive_fixture`), 사람이 한 일은 그 사람의 `user_seq`로 처리 함수를 부르고, 날짜가 지나며 도는 것은 시각을 고정(`at`)한 뒤
아침 배치를 직접 부른다(`morning`). 손으로 지은 ERP 본문은 없다(지으면 ERP의 실제 송신과 어긋난다). ERP 시연 seed를 고치면 견본만 다시 뽑는다:
`python plant/tools/export_if_fixture.py --db plant/erp/backend/data/erp_demo.db --if IF-PMS --out plant/pms/backend/pms/demo_fixture/erp_outbox.json`(`plant/docs/시연-자료-대조.md` 4.3절).

## 날짜: 고정 날짜 + 기준일 장치 (시나리오 1절, `plant/docs/시연-자료-대조.md` 2절)

시연 seed의 날짜는 **시나리오의 날짜 그대로**(2026-03 ~ 2027-01) 고정이다. 번호(`HRS-260302-001`, `NCR-2027-0031`)와 원가연월(`202612`)에 날짜가 들어 있어
날짜를 옮기면 번호와 어긋나기 때문이다. 서버가 뜰 때 "오늘"을 시연 기준일로 옮긴다: 환경 변수 `PMS_DEMO_TODAY=2027-01-18`(`plant/pms/backend/demo.env`)을
`pms/system.py`의 `build_system`이 읽어 `plant_common.clock.set_today`를 부른다(ERP `ERP_DEMO_TODAY`·MES `MES_DEMO_TODAY`와 같은 방식).
옛 방식(`PMS_DEMO_SHIFT_DAYS`로 모든 날짜를 7의 배수 일만큼 옮김)은 없앴다. 시연 seed는 날짜를 `d(2027, 1, 18)`로만 쓴다(옮기지 않는 날짜).

## 시연 seed가 정한 가정 (시나리오·설계서가 적지 않은 값)

`tests/pj/test_demo_case.py` 머리 주석의 가정(2호기 중압·저압 모듈과 드럼은 템플릿 일정 그대로, 3·4호기 후반 공정·GR4·2호기 현장 인도 확인은 PM이 직접 잡은 날짜)을
그대로 따르고, 여기서 더 정한 것은 다음과 같다.

1. 호기 번호는 `HRS-260302-001-01`~`-04`, 책임자는 배성훈(본부장, 팀 역할 `조회`), 책임부서는 PM팀이다. PMO 지정은 2026-03-03.
2. 담당자는 공정 구분으로 정했다: 설계 한지우, 구매 이하늘, 조립·출하 오세훈, 용접 박서준, 검사 최유진, 기타 김도윤. 게이트 작업은 담당자가 없다.
   2호기 고압 모듈 용접 담당 박서준, 조립 담당 오세훈, 가공품 입고 담당 이하늘은 시나리오 그대로다.
3. 팀 구성: PM 김도윤, 책임자 배성훈(조회), PMO 정민아, 한지우(팀원+PL, 맡긴 범위 STAGE 2 설계), 오세훈(팀원+PL, STAGE 4 제작), 이하늘·박서준·최유진(팀원),
   정민규(협력업체, 2026-12-28 IF-PMS-01로 계정이 생긴 뒤 PM이 추가).
4. 계획완료일이 2026-12-20 이전인 말단은 계획대로 끝났다고 보고 PM(김도윤)이 `PM 입력`으로 승인했다(02 7.16 ②의 가정). 필수 산출물이 있는 작업은 먼저 산출물을 등록한다.
   4.5.1(2호기 고압 튜브 벤딩·핀 가공)은 11-23~12-19(100%), 4.5.3(용접)은 12-21 작업시작, 2027-01-08 ERP 제작 실적 40% 승인이다.
5. 게이트는 GR1(2026-03-27 통과), GR2(1차 반려 → 조건부통과), GR3 진행(점검 준비), GR4 대기(NCR 블로커). 04 4.6 견본의 이슈 번호 I-001~I-004,
   리스크 R-001~R-004를 같은 순서로 만든다. 이슈 I-003(이하늘 등록)과 R-002 재평가는 견본의 날짜대로다.
6. IF-PMS-07 예산·집행·IF-PMS-10 실적공수는 ERP가 실제로 보낸 본문 그대로다(`rp/seed/s940` 머리 설명: 머리에 `ym`, 예산과목 10개, 차수 `00`, 합계 예산 3,280,000,000). 실적공수는 ERP가 MES 노무실적에서 만든 날별 줄(2026-12 확정, 2027-01 잠정)뿐이고 그 앞 달의 공수는 ERP가 보낸 적이 없어 없다.
7. 배치는 사건이 있는 날과 D에 돌린다. 스냅샷(`rp_daily_snapshot`)은 월말·월초와 최근 며칠에도 돌려 S-Curve와 지난달 대비가 보이게 했다.
8. 시연 중에는 메일을 보내지 않는다(알림 메일은 `nt_mail`에 쌓이기만 하고 `NT.MAIL.SEND`를 돌리지 않는다). 연동 송신(IF-PMS-04)은 ERP 없이 `성공`으로 닫았다.
9. 작업 키는 규칙 값이다(`demo_task_key`: WBS 번호로 만든 `uuid5`). 템플릿이 WBS를 만든 바로 뒤에 바꾼다(`fix_task_keys`). ERP·MES 시연 seed가 같은 식을 쓴다.
10. ERP·MES에서 온 값은 모두 ERP가 실제로 보낸 본문(견본 파일)의 값이다(`plant/docs/시연-자료-대조.md` 4.3절): 프로젝트 다섯, 호기별 납품품목, 자재 16줄(2호기 고압 헤더 가공품
    `PH-HPHDR-A01` 2개·`PH-HPHDR-B01` 1개, 튜브 `RM-TB-213T22-3840` 1,800 M·`RM-TB-210A1-3832` 2,400 M 포함), 검사 5건·부적합 `NCR-2027-0031`(발견 검사 `QI-2027-00118`), 출하 `202612150001`,
    예산 합계 3,280,000,000·예산과목 키·차수 `00`·달별 집행, 제작 실적 52건. 날짜는 고정이고 서버의 오늘만 `PMS_DEMO_TODAY`로 옮긴다(위). PMS 쪽 사건(작업시작·승인·보고서 등록)의 시각만 ERP가 보낸 시각에 맞춘다.
"""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from plant_common import clock, context as ctxmod
from plant_common.db.engine import bind_session

D_BASE = date(2027, 1, 18)  # 시연 기준일 D (월). `PMS_DEMO_TODAY`의 값이기도 하다


def d(y: int, m: int, dd: int) -> date:
    """시나리오 날짜(고정). 시연 seed는 날짜를 이것으로만 쓴다."""
    return date(y, m, dd)


def demo_today() -> date:
    """시연의 "오늘" = D."""
    return D_BASE


@contextmanager
def at(day: date, hhmm: str = "09:00"):
    """이 블록 안에서 시각을 `day` `hhmm`(`HH:MM` 또는 `HH:MM:SS`)으로 고정한다."""
    parts = [int(x) for x in hhmm.split(":")]
    h, m, sec = parts[0], parts[1], (parts[2] if len(parts) > 2 else 0)
    with clock.freeze(datetime(day.year, day.month, day.day, h, m, sec)):
        yield


class _DiscardMailer:
    """seed 동안 메일을 보내지도 기록하지도 않는다(`NT.DAILY`가 개인별 메일을 바로 내보내므로 수십 통이 `mail.log`에 쌓이지 않게)."""

    sent: list = []

    def send(self, mail) -> None:  # noqa: ARG002
        return None


@contextmanager
def quiet_mail():
    """이 블록 안에서는 메일러를 버리는 것으로 바꿨다가 되돌린다."""
    from plant_common.mail import mailer, set_mailer

    old = mailer()
    set_mailer(_DiscardMailer())
    try:
        yield
    finally:
        set_mailer(old)


def uid(s, emp_no: str) -> int:
    """사번 → `user_seq`. 시연 조직·사용자(s800)에 없으면 오류."""
    from .modules.sy.models import SyUser

    u = s.scalars(select(SyUser).where(SyUser.emp_no == emp_no)).first()
    if u is None:
        raise LookupError(f"시연 사용자 {emp_no}이(가) 없습니다.")
    return u.user_seq


@contextmanager
def as_user(s, emp_no: str):
    """사람이 한 일: 실행 문맥을 그 사람으로 하고 세션을 묶는다(`current_session()`을 쓰는 처리가 있다)."""
    from .modules.sy.models import SyUser

    seq = uid(s, emp_no)
    u = s.get(SyUser, seq)
    with ctxmod.use(user_seq=seq, actor_kind="user", actor_label=u.user_name), bind_session(s):
        yield seq


@contextmanager
def as_system(s, label: str = "시연 seed"):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label=label), bind_session(s):
        yield


# ---------------------------------------------------------------- 연동 수신: ERP 본문을 수신 처리에 넣는다

PEOPLE = {"김도윤": "150012", "정민아": "080003", "한지우": "160021", "이하늘": "200031", "오세훈": "170031", "박서준": "190027",
          "최유진": "210044", "강태민": "090014", "배성훈": "070002", "정민규": "X260012"}


TASK_KEY_COLS = ("task_key", "parent_key", "recv_task_key", "proc_task_key", "use_task_key", "ship_ms_key")  # 작업 키를 담는 칸 이름


def demo_task_key(pjt_no: str, wbs_no: str) -> str:
    """시연 프로젝트의 작업 키 규칙(`plant/docs/시연-자료-대조.md` 3.3절). 작업 키의 원천은 PMS이고 IF-PMS-04로 ERP에, 작업지시에 실려 MES에 간다.
    네 시스템의 시연 seed가 같은 작업을 가리키려면 `reset`마다 같은 값이어야 하므로 WBS 번호로 만든다. ERP·MES 시연 seed가 같은 식을 쓴다."""
    import uuid

    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/{pjt_no}/{wbs_no}"))


def fix_task_keys(s, pjt_seq: int, pjt_no: str) -> int:
    """템플릿이 방금 만든 WBS의 작업 키(`uuid4`)를 `demo_task_key` 규칙 값으로 바꾼다. 바꾼 작업 수.

    작업 키는 만들 때 한 번 정하고 바꾸지 않는 값이다(02 6절). 그래서 **WBS를 만든 바로 뒤, 그 키가 밖으로 나가기 전에만** 부른다(초기계획 저장·IF-PMS-04
    송신·실적보다 앞). 그 시점에 키 사본을 가진 표(05 모듈 등록 등)를 빠뜨리지 않도록 `TASK_KEY_COLS` 이름의 칸을 모든 표에서 찾아 같이 바꾼다.
    PROJECT 행(WBS 번호 `0`)은 다른 시스템으로 가지 않으므로 그대로 둔다."""
    from sqlalchemy import update

    from pms.modules.pj.models import WbTask

    mapping = {}
    for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)):
        if t.wbs_no and t.wbs_no != "0":
            mapping[t.task_key] = demo_task_key(pjt_no, t.wbs_no)
    if len(set(mapping.values())) != len(mapping):
        raise RuntimeError("WBS 번호가 겹쳐 작업 키 규칙을 쓸 수 없습니다")
    s.flush()
    for table in WbTask.metadata.tables.values():
        for col in table.columns:
            if col.name not in TASK_KEY_COLS:
                continue
            have = set(s.execute(select(col).where(col.in_(list(mapping))).distinct()).scalars())
            for old in have:
                s.execute(update(table).where(col == old).values({col.name: mapping[old]}))
    s.expire_all()
    return len(mapping)


def receive(s, if_no: str, body: dict, *, key: str | None = None, path_params: dict | None = None, request_id: str | None = None) -> object:
    """서명 없이 `@if_endpoint` 함수를 그대로 부르고 연동 기록(`if_log`)을 남긴다(공용 `_handle`과 같은 순서).

    ERP가 보낸 것처럼 받는 처리 본문이 돈다: 되풀이 거르기·보류·결과 표시가 모두 실제 처리다. 서명 검사만 없다.
    """
    import uuid

    from plant_common.integration import accounts
    from plant_common.integration.iflog import body_for_log, result_value, write_if_log
    from plant_common.integration.inbound import BY_IF, HoldInbound, InboundRequest, InboundResult
    from plant_common.integration.outbox import enqueue
    from plant_common.system import cfg

    ep = BY_IF[if_no]
    rid = request_id or str(uuid.uuid4())
    started = clock.now_ms()
    with ctxmod.use(user_seq=None, actor_kind="if", actor_label="연동:erp-to-pms"), bind_session(s):
        req = InboundRequest(session=s, if_no=if_no, account_id="erp-to-pms", request_id=rid, payload=body, path_params=path_params or {})
        out = ep.fn(req)
        held = None
        if isinstance(out, HoldInbound):
            held = out
            enqueue(if_no, out.if_key or key or rid, body, session=s, direction="받음", state="보류", hold_reason=out.reason[:200])
            out = InboundResult(held=1, if_key=out.if_key)
        if not isinstance(out, InboundResult):
            out = InboundResult(processed=1, extra=out if isinstance(out, dict) else {})
        k = out.if_key or key or (ep.key_of(body) if ep.key_of else None)
        text, summary = body_for_log(if_no, k, body, out.sec_grade)
        warn = "; ".join(out.warnings) if out.warnings else None
        acct = accounts.find_account(s, "erp-to-pms", "받음")
        peer = cfg().b("if_account").get(acct, "peer_system") if acct is not None else None
        write_if_log(session=s, direction=accounts.direction_code("받음"), if_no=if_no, request_id=rid, account_id="erp-to-pms",
                     peer_system=peer, started_at=started, if_key=k, http_status=200,
                     agent_result=result_value("성공"), agent_detail="서명 확인(시연 seed)",
                     erp_result=result_value("경고" if warn else "성공"), erp_detail=(f"보류: {held.reason}" if held else None), warn_detail=warn,
                     body=text, body_is_summary=summary)
    return out


# ---------------------------------------------------------------- ERP가 실제로 보낸 본문(견본 파일)

FIXTURE_PATH = Path(__file__).resolve().parent / "demo_fixture" / "erp_outbox.json"
_FIXTURE: list[dict] | None = None


def erp_fixture(*if_nos: str, key: str | None = None) -> list[dict]:
    """ERP 시연 DB의 연동 대기열에서 뽑아 둔 본문 견본(`demo_fixture/erp_outbox.json`)을 생성 순서(`seq`)대로 돌려준다.

    한 건 = `{seq, if_no, if_key, created_at, payload}`. `if_nos`를 주면 그 인터페이스 번호만, `key`를 주면 연동 키가 같은 것만 거른다.
    견본은 손으로 지은 것이 아니라 ERP가 실제로 만든 본문이다: ERP 시연 seed를 고치면 `plant/tools/export_if_fixture.py`로 다시 뽑는다
    (명령은 `plant/docs/시연-자료-대조.md` 4.3절). 돌려주는 줄은 부르는 쪽이 고쳐도 견본에 영향이 없다(복사본)."""
    global _FIXTURE
    if _FIXTURE is None:
        _FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    out = [r for r in _FIXTURE if (not if_nos or r["if_no"] in if_nos) and (key is None or r["if_key"] == key)]
    return copy.deepcopy(out)


def fixture_time(row: dict) -> tuple[date, str]:
    """견본 한 건의 시나리오 시각 `(날짜, "HH:MM:SS")`(ERP가 그 건을 쌓은 때 `created_at`)."""
    stamp = datetime.fromisoformat(row["created_at"])
    return stamp.date(), stamp.strftime("%H:%M:%S")


def receive_fixture(s, row: dict) -> object:
    """견본 한 건을 ERP가 보낸 그대로 수신 처리에 넣는다(`receive`). 시각은 부르는 쪽이 `at(*fixture_time(row))`로 고정한다.
    처리하지 못한 행(`level == "error"`)이 있으면 예외: 시연 seed는 ERP가 실제로 보낸 본문을 하나도 놓치지 않는다."""
    out = receive(s, row["if_no"], row["payload"], key=row["if_key"])
    bad = [e for e in (out.errors or []) if not isinstance(e, dict) or e.get("level", "error") == "error"]
    if bad:
        raise RuntimeError(f"{row['if_no']} {row['if_key']} (견본 seq {row['seq']}) 처리 오류: {bad}")
    return out


def close_outbox(s) -> int:
    """ERP가 받은 것으로 보고 `대기`인 보낸 연동 건을 `성공`으로 닫는다(시연 seed는 ERP 없이 돈다). 닫은 건수."""
    from plant_common.integration.outbox import state_code
    from plant_common.system import cfg

    b = cfg().b("outbox")
    wait = state_code("대기")
    n = 0
    for row in s.scalars(select(b.model).where(b.col("state") == wait)):
        if b.get(row, "direction") == _dir_send():
            b.set(row, "state", state_code("성공"))
            b.set(row, "done_at", clock.now())
            b.set(row, "try_count", 1)
            b.set(row, "last_try_at", clock.now())
            n += 1
    s.flush()
    return n


def _dir_send() -> str:
    from plant_common.integration import accounts

    return accounts.direction_code("보냄")


# ---------------------------------------------------------------- 아침 배치 (01 4.9절 순서)

_MORNING = [("WK.DELAY.JUDGE", "06:00"), ("PJ.FORECAST", "06:00"), ("gr.daily", "06:00"), ("MF.DAILY", "06:00"), ("PJ.STATUS", "06:20"),
            ("rp_daily_snapshot", "06:30")]


def morning(s, day: date, *, snapshot: bool = True, only: tuple[str, ...] | None = None) -> dict[str, object]:
    """그날 아침 배치를 4.9절 순서로 돌린다(`day`는 시나리오 날짜). 실행 기록(`sy_job_run`)도 남긴다. 한 작업이라도 오류가 나면 예외."""
    from plant_common.jobs import JOBS, JobContext

    from .modules.sy.models import SyJob, SyJobRun

    out: dict[str, object] = {}
    for task, hhmm in _MORNING:
        if task == "rp_daily_snapshot" and not snapshot:
            continue
        if only is not None and task not in only:
            continue
        h, m = (int(x) for x in hhmm.split(":"))
        start = datetime(day.year, day.month, day.day, h, m)
        job = s.scalars(select(SyJob).where(SyJob.task_name == task)).first()
        with clock.freeze(start), as_system(s, f"예약:{task}"):
            res = JOBS[task](JobContext(s, job.job_seq if job else 0, task, task, 0, "예약", start, {}))
            s.flush()
            if res.errors:
                raise RuntimeError(f"{day} {task} 오류 {res.errors}건: {res.detail}")
            out[task] = res
            if job is not None:
                end = start + timedelta(seconds=7)
                from plant_common.codes import code

                s.add(SyJobRun(job_seq=job.job_seq, run_kind_cd=code("1206", "예약", session=s), base_date=day, started_at=start, ended_at=end,
                                pms_result_cd=code("1205", "경고" if res.warnings else "성공", session=s), pms_detail=(res.detail or "")[:2000] or None,
                                processed_count=res.processed, warn_count=res.warnings, error_count=0))
                job.last_run_seq = None
    return out


def flush_mail(s) -> None:
    """`NT.MAIL.SEND`를 한 번 돌려 쌓인 알림 메일을 처리한다. 메일러는 버리는 것이라(`quiet_mail`) 실제로 나가지 않고 `nt_mail`이 `발송`으로 닫힌다.
    시연 seed가 끝난 뒤 대기 중인 메일이 남지 않게 한다(남으면 실행기가 처음 돌 때 한꺼번에 메일을 내보낸다)."""
    from .modules.sy import nt_mail

    with as_system(s, "예약:NT.MAIL.SEND"):
        nt_mail.run_mail_send(s)
        s.flush()


def nt_daily(s, day: date) -> object:
    """09:00 `NT.DAILY`(대상 추출 → 알림·메일 대기 줄). 메일은 보내지 않는다(`NT.MAIL.SEND`를 돌리지 않는다)."""
    from plant_common.jobs import JOBS, JobContext

    from .modules.sy.models import SyJob

    job = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).first()
    start = datetime(day.year, day.month, day.day, 9, 0)
    with clock.freeze(start), as_system(s, "예약:NT.DAILY"):
        res = JOBS["NT.DAILY"](JobContext(s, job.job_seq if job else 0, "NT.DAILY", "NT.DAILY", 0, "예약", start, {}))
        s.flush()
    return res
