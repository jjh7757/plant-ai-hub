"""RT 영상 AI 선판독 시연 장면 (AI 09 10절 5단계): 2027-01-18(시연 기준일) 아침, 증발기 0004의 2차 RT(`QR202701160003`) 촬영분 8개.
`uv run mes reset`에만 들어간다. 시연 거래 자료(`s740_demo_insp.py`·`s745`·`s750`·`s810`·`s890`·`s897`·`s900`)를 모두 넣은 **뒤**, 마지막 설정(`s990`) 앞에서 돌린다.

## 대본 (진짜 처리를 그 시각으로 얼려 부른다)

- 08:40 최유진이 `QR202701160003`을 접수(`s740`) → 08:50 한결비파괴검사(주) 촬영원 구태오(X260001)가 `POP-P1-009`에서 0004 실적을 시작
  → 08:52 RT 묶음 `QI-2027-00132`(이음 `HPEV-CW-031`~`038`, 디지털, 요청 `QR202701160003`에 이음) 생성
  → 08:55부터 2.5분에 한 이음씩 촬영 기록을 저장(`nde_services.nde_shots`, 저장은 촬영 30초 뒤). 이음마다 꾸민 필름 그림 한 장(`demo_fixture/rt_films/`, 파일 이름 그대로).
  저장 때 선판독 행(`qi_nde_ai`)과 IF-AI-26 대기열 건이 **진짜 경로**(`nde_ai.enqueue_new_images`)로 생긴다. 09:12 마지막 이음 저장 → 09:15 촬영 실적 종료.
- 허브가 이음마다 영상을 읽어 IF-AI-27로 결과를 보낸 것으로 친다: 저장 2분 10초 뒤 `nde_ai.rt_results`(엔드포인트의 처리 함수)를 같은 본문 모양으로 부른다.
  `read_at`은 그 시각이다. 결과 값은 `demo_fixture/rt_films/ai_results.json`(실제 판독 모델로 읽은 그대로. 이 seed가 고치지 않는다).
- 쌓인 IF-AI-26 대기열 건은 허브가 받은 것으로 닫는다(`close_outbox`). 시연 서버에 허브가 없어도 재시도·실패 알림이 쌓이지 않는다.
- **판독·확정은 하지 않는다.** 시연에서 검사원 최유진이 POP에서 직접 판독하고 확정한다(대본은 `plant/docs/시연-자료-대조.md` 4.7절).

## 정한 것

- **설정을 켜는 시점**: 이 seed가 촬영 기록 저장 **직전**에 `qi.ai_rt_enabled`를 켠다. 그래서 그보다 앞서 넣은 시연 영상(자리표시 PNG: 과열기 48개, 증발기 1차 30개)에는
  선판독 행·대기열 건이 생기지 않는다. 켜는 일은 `s990`에도 남겨 두었다(이 seed를 빼도 시연 DB는 켠 채로 끝나게. 이미 켜져 있으면 아무것도 안 한다).
- **무작위 확인(`sample_pick`)**: 실제 처리는 `흔적없음`이 새로 들어올 때 `qi.ai_sample_pct`% 확률로 뽑는다(`nde_ai.rng`). 시연에서 재현되게 이 seed가
  결과를 받는 동안만 `nde_ai.rng`를 바꿔 끼워 `흔적없음`인 031·033·034 가운데 **034만** 뽑히게 한다(칸을 직접 채우지 않고 같은 처리 함수가 뽑게 한다). 끝나면 되돌린다.
  뽑힌 사실은 화면에 알리지 않는다: 시연에서 034의 확대 보기를 열지 않고 저장하면 막힌다.
- 시각 근거: 접수가 08:40이라 그 뒤다. 희망일(01-19 08:30)보다 하루 이르지만 설계서 10절 5단계가 기준일 아침 장면을 요구하고, 접수 직후 촬영원이 바로 찍은 것으로 본다.
  같은 날 앞선 seed 시각(05:30 일일 생성·06:30 추적 색인)과 겹치지 않는다. 이전 촬영(`s740`)은 이음당 2.6분이라 이음당 2.5분으로 비슷하게 했다.
- 묶음 번호: `s740`·`s745`가 이미 다음 번호를 132로 올려 두었다. 같은 값으로 `set_serial`(force)해 `QI-2027-00132`를 확인한다.
"""

from __future__ import annotations

import base64
import json
from datetime import timedelta

from sqlalchemy import select

from mes.demo_util import FIXTURE_DIR, at, close_outbox, receive, set_serial, unfreeze, worker_seq
from mes.modules.qi.seed.s740_demo_insp import actor_of, joint_seqs, make_batch, rt_env
from mes.modules.wd.seed.s690_demo import T, close_result, start_result

ORDER = 950
DEMO = True

FILMS_DIR = FIXTURE_DIR / "rt_films"
SHOOTER = "X260001"  # 한결비파괴검사(주) 촬영원 구태오
PICKED = "HPEV-CW-034"  # 무작위 확인에 뽑히는 이음(`흔적없음`인 031·033·034 중)
T_START, T_BATCH, T_SHOT0, STEP_MIN, SAVE_AFTER_S, READ_AFTER_S, T_CLOSE = (
    "2027-01-18 08:50", "2027-01-18 08:52", "2027-01-18 08:55", 2.5, 30, 130, "2027-01-18 09:15")


class _Pick:
    """`nde_ai.rng` 자리에 끼우는 값. `random()`이 정해 둔 값을 준다(10%일 때 0이면 뽑히고 0.99면 안 뽑힌다)."""

    value = 0.99

    def random(self) -> float:
        return self.value


def films() -> list[dict]:
    return json.loads((FILMS_DIR / "films.json").read_text(encoding="utf-8"))


def ai_results() -> dict:
    return json.loads((FILMS_DIR / "ai_results.json").read_text(encoding="utf-8"))


def run(s):
    from mes.modules.qi import nde_ai
    from mes.modules.qi import nde_services as nde
    from mes.modules.qi.models import QiNdeAi, QiReq
    from mes.modules.sy.models import SyEnv

    fl = films()
    res = ai_results()
    first = joint_seqs(s, "HPEV", 31, 38)
    assert [no for _, no in first] == [f["joint_no"] for f in fl], "films.json의 이음번호가 HPEV-CW-031~038 순서가 아닙니다."
    req = s.scalars(select(QiReq).where(QiReq.req_no == "QR202701160003")).one()

    # 1) 08:50 촬영 실적 시작 → 08:52 묶음 생성(번호를 s740·s745가 올려 둔 132에 맞춘다)
    env = rt_env(s, "202612160004", "HPEV")
    shoot_r = start_result(env, at(T_START), [(SHOOTER, "작업자")])
    insp = make_batch(env, SHOOTER, T_BATCH, first, result_seq=shoot_r["result_seq"], req_seq=req.req_seq, serial=132)
    from mes.modules.qi.models import QiInsp

    assert s.get(QiInsp, insp).insp_no == "QI-2027-00132", s.get(QiInsp, insp).insp_no

    # 2) 선판독을 켠다(이 뒤에 저장하는 영상부터 요청이 생긴다). s990이 한 번 더 켠다.
    s.scalars(select(SyEnv).where(SyEnv.env_key == "qi.ai_rt_enabled")).one().env_value = "1"
    s.flush()

    # 3) 촬영 기록 저장(이음마다) → 저장 2분 10초 뒤 허브가 읽은 결과(IF-AI-27)가 들어온다. 시각 순서로 하나씩.
    events = []
    for k, (f, (js, no)) in enumerate(zip(fl, first)):
        shot = at(T_SHOT0) + timedelta(minutes=STEP_MIN * k)
        events.append((shot + timedelta(seconds=SAVE_AFTER_S), 0, k, shot))
        events.append((shot + timedelta(seconds=READ_AFTER_S), 1, k, shot))
    events.sort(key=lambda e: e[:3])
    pick, real_rng = _Pick(), nde_ai.rng
    nde_ai.rng = pick
    try:
        for when, kind, k, shot in events:
            f, (js, no) = fl[k], first[k]
            T(when)
            if kind == 0:
                data = (FILMS_DIR / f["file"]).read_bytes()
                suffix = no.rsplit("-", 1)[-1]
                rows = [{"joint_seq": js, "media_no": f"{suffix}-1", "media_cnt": 1, "shot_at": shot,
                         "files": [{"name": f["file"], "data_b64": base64.b64encode(data).decode("ascii")}]}]
                nde.nde_shots(insp, rows, actor=actor_of(env, SHOOTER), result_seq=shoot_r["result_seq"], session=s)
            else:
                pick.value = 0.0 if no == PICKED else 0.99
                receive_result(s, insp, js, f["file"], res, when)
    finally:
        nde_ai.rng = real_rng
    # 4) 촬영 실적을 마치고, 쌓인 송신 대기(IF-AI-26 8건과 실적 종료가 쌓은 것)를 보낸 것으로 닫는다(판독·확정은 시연에서 최유진이 한다)
    close_result(env, SHOOTER, shoot_r["result_seq"], at(T_CLOSE))
    close_outbox(s)
    s.flush()
    unfreeze()
    assert s.scalar(select(QiNdeAi.ai_seq).where(QiNdeAi.insp_seq == insp).limit(1)) is not None


def receive_result(s, insp: int, joint_seq: int, file: str, res: dict, when) -> None:
    """허브가 IF-AI-27로 보낸 것처럼 `nde_ai.rt_results`(엔드포인트가 부르는 같은 처리 함수)를 부른다. 본문은 `{request_id, results:[{attach_seq, …}]}`."""
    from mes.modules.qi import nde_ai
    from mes.modules.qi.models import QiNdeAi

    a = s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq == insp, QiNdeAi.joint_seq == joint_seq)).one()
    r = res["results"][file]
    body = {"request_id": a.request_id,
            "results": [{"attach_seq": a.ai_seq, "status": r["status"], "reason": r["reason"], "film_score": r["film_score"], "marks": r["marks"],
                         "model_cd": res["model_cd"], "threshold_cd": res["threshold_cd"], "read_at": when.strftime("%Y-%m-%dT%H:%M:%S")}]}
    out = receive(s, nde_ai.rt_results, "IF-AI-27", "/if/v1/mes/ai/rt-results", body, key=a.request_id, account_id="hubr-to-mes")
    assert out.processed == 1, (file, out.processed, out.skipped)
