"""RT 선판독 중계 (AI 09 2절·4절). 허브는 영상을 **메모리에서만** 다룬다.

흐름: IF-AI-26을 받아 `rt_req`·`rt_img`에 쌓고(`receive`), 예약 작업 `RT.PREREAD`가 영상마다
`process_pending`(차단 스위치·설정·등급·모델 확인 → IF-AI-28로 MES에서 영상 → 판독 서버) → `send_results`(IF-AI-27)를 돈다.

- 영상 바이트는 `_read_image` 안의 지역 변수뿐이다. DB·연동 기록(`if_log`는 본문을 남기지 않는다)·감사·로그 어디에도 남기지 않는다.
- 외부 모델로 보내는 경로는 없다. 보낼 곳은 `[rt] base_url`(사내 판독 서버) 하나다.
- 기록 `last_error`·감사 `detail`에는 상태 코드와 짧은 사유만 넣는다(키·내부 주소·응답 본문은 넣지 않는다).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.integration.inbound import InboundResult

from ..au import services as au
from ..lg.models import MODEL_APPROVED, LgModel, LgSwitch
from ..tl import peers
from . import config as rtconfig
from .config import RtConfig
from .models import IMG_DONE, IMG_READING, IMG_SEND_FAILED, IMG_SENT, IMG_WAIT, RtImg, RtReq

log = logging.getLogger("hub.rt")

SWITCH_CD = "rt"
MES_READ_ACCOUNT = "hub-to-mes"  # IF-AI-28(읽기)
MES_RESULT_ACCOUNT = "hubr-to-mes"  # IF-AI-27(결과 쓰기)
MEDIA_PATH = "/if/v1/mes/ai/nde-media/{attach_seq}"
RESULT_PATH = "/if/v1/mes/ai/rt-results"

HEX64 = re.compile(r"^[0-9a-f]{64}$")
REQ_ID_RE = re.compile(r"^[\w.\-:]{1,40}$")
MAX_IMAGES = 20
MAX_MARKS = 50  # MES `qi_nde_ai.marks`의 상한(AI 09 5.1절)
IMAGE_TYPES = ("image/jpeg", "image/png", "image/tiff")
ROLE_ORDER = ("band", "seg")  # 파일 목록 해시의 순서(AI 04 6.3절 "파일 목록 해시", 역할 순)
CLASSES = ("흔적있음", "흔적없음", "확인불가", "실패", "꺼짐")
BATCH = 10  # 한 번 돌 때 읽는 영상 수
READ_LEASE_MIN = 15  # `판독중`이 이만큼 지나도 끝나지 않았으면 다시 집는다
BACKOFF_BASE_SEC, BACKOFF_CAP_SEC = 30, 1800  # 다시 시도 대기: 30초 × 2^(실패 횟수-1), 30분까지
MODEL_CACHE_SEC = 180  # 판독 서버 `/v1/rt/model` 응답을 이만큼 재사용한다

_transport: Any = None  # 시험: 판독 서버를 가짜(httpx.MockTransport)로
_model_cache: dict[str, Any] = {}


def set_rtread_transport(t: Any) -> None:
    global _transport
    _transport = t
    reset_model_cache()


def reset_model_cache() -> None:
    _model_cache.clear()


# ---------------------------------------------------------------- 차단 스위치(lg_switch 'rt')


def switch_screen_enabled(s: Session) -> bool:
    row = s.get(LgSwitch, SWITCH_CD)
    return True if row is None else bool(row.enabled)



# ---------------------------------------------------------------- IF-AI-26 받기


def _int(v: Any, name: str, lo: int = 0) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < lo:
        raise Invalid(f"{name}은(는) {lo} 이상의 정수입니다.")
    return v


def _text(v: Any, name: str, n: int) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > n:
        raise Invalid(f"{name}은(는) {n}자 이내 글입니다.")
    return v


def parse_request(p: Any) -> dict:
    """IF-AI-26 본문 검사. 한 줄이라도 틀리면 `Invalid`(422)로 통째로 거절한다(받은 값을 되돌려 쓰지 않는다)."""
    if not isinstance(p, dict):
        raise Invalid("본문은 JSON 객체입니다.")
    rid = p.get("request_id")
    if not isinstance(rid, str) or not REQ_ID_RE.match(rid):
        raise Invalid("request_id는 글자·숫자·. _ - : 로 된 40자 이내 글입니다.")
    out = {"request_id": rid, "insp_seq": _int(p.get("insp_seq"), "insp_seq"), "joint_seq": _int(p.get("joint_seq"), "joint_seq"),
           "joint_no": _text(p.get("joint_no"), "joint_no", 40), "repair_rev": _int(p.get("repair_rev"), "repair_rev"),
           "stage": _text(p.get("stage"), "stage", 20)}
    images = p.get("images")
    if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
        raise Invalid(f"images는 1~{MAX_IMAGES}개 목록입니다.")
    rows, seen = [], set()
    for i, im in enumerate(images):
        if not isinstance(im, dict):
            raise Invalid(f"images[{i}]는 JSON 객체입니다.")
        attach = _int(im.get("attach_seq"), f"images[{i}].attach_seq", 1)
        if attach in seen:
            raise Invalid(f"images[{i}].attach_seq가 겹칩니다.")
        seen.add(attach)
        sha = im.get("sha256")
        if not isinstance(sha, str) or not HEX64.match(sha):
            raise Invalid(f"images[{i}].sha256은 소문자 16진수 64자입니다.")
        grade = im.get("sec_grade")
        if grade is not None and (isinstance(grade, bool) or not isinstance(grade, int) or not 1 <= grade <= 4):
            raise Invalid(f"images[{i}].sec_grade는 1~4 정수 또는 null입니다.")
        origin = im.get("data_origin")
        if origin is not None and (isinstance(origin, bool) or not isinstance(origin, int) or not 1 <= origin <= 3):
            raise Invalid(f"images[{i}].data_origin은 1~3 정수 또는 null입니다.")
        rows.append({"attach_seq": attach, "sha256": sha, "sec_grade": grade, "data_origin": origin})
    out["images"] = rows
    return out


def receive(s: Session, account_id: str, payload: Any) -> InboundResult:
    """IF-AI-26. 같은 계정의 같은 `request_id`는 건너뛴다(`skipped`). 받으면 감사 `RT선판독`(단계 접수)."""
    p = parse_request(payload)
    rid = p["request_id"]
    if s.scalars(select(RtReq).where(RtReq.account_id == account_id, RtReq.request_id == rid)).first() is not None:
        return InboundResult(skipped=1, if_key=rid)
    now = clock.now()
    req = RtReq(account_id=account_id, request_id=rid, insp_seq=p["insp_seq"], joint_seq=p["joint_seq"], joint_no=p["joint_no"],
                repair_rev=p["repair_rev"], stage=p["stage"], received_at=now)
    s.add(req)
    s.flush()
    for im in p["images"]:
        s.add(RtImg(req_seq=req.req_seq, attach_seq=im["attach_seq"], sha256=im["sha256"], sec_grade=im["sec_grade"],
                    data_origin=im["data_origin"], status=IMG_WAIT, tries=0, next_at=now))
    s.flush()
    au.record_after_commit(s, "RT선판독", actor_kind=au.IF, actor_id=account_id, target=f"{rid}",
                           result="접수", detail={"stage": "접수", "request_id": rid, "joint_no": p["joint_no"],
                                                "images": [{"attach_seq": im["attach_seq"], "sha256": im["sha256"]} for im in p["images"]]})
    return InboundResult(processed=len(p["images"]), if_key=rid)


# ---------------------------------------------------------------- 모델 확인(AI 09 3.1절, 04 5.2·6.3절)


def listing_hash(files: list[dict]) -> str | None:
    """판독 서버 `/v1/rt/model`의 `files`로 만든 파일 목록 해시: 역할 순(band, seg)으로 `"{sha256}  {name}\\n"`을 이은 UTF-8의 sha256.
    역할이 band·seg가 아니거나 겹치거나 빠지면 None."""
    by_role: dict[str, dict] = {}
    for f in files:
        if not isinstance(f, dict) or f.get("role") not in ROLE_ORDER or f.get("role") in by_role:
            return None
        if not isinstance(f.get("name"), str) or not f["name"] or not isinstance(f.get("sha256"), str) or not HEX64.match(f["sha256"]):
            return None
        by_role[f["role"]] = f
    if set(by_role) != set(ROLE_ORDER):
        return None
    text = "".join(f"{by_role[r]['sha256']}  {by_role[r]['name']}\n" for r in ROLE_ORDER)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class ModelCheck:
    ok: bool
    retry: bool = False  # 서버를 못 봐서 판단하지 못함(다시 시도)
    why: str = ""  # 짧은 사유(감사·last_error)


def _rt_client(rc: RtConfig):
    import httpx

    return httpx.Client(timeout=httpx.Timeout(float(rc.timeout_sec), connect=5.0), transport=_transport, trust_env=False,
                        follow_redirects=False)


def _key(rc: RtConfig) -> str | None:
    k = (os.environ.get(rc.api_key_env) or "").strip()
    return k if k and k.isascii() and k.isprintable() else None


def _fetch_model(rc: RtConfig) -> tuple[dict | None, str, bool]:
    """(응답, 사유, 모델불일치로 볼 응답인가). 응답이 있으면 사유는 빈 글."""
    import httpx

    key = _key(rc)
    if key is None:
        return None, f"환경 변수 {rc.api_key_env}에 판독 서버 키가 없습니다", False
    try:
        with _rt_client(rc) as c:
            r = c.get(rc.base_url + "/v1/rt/model", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as e:
        return None, f"판독 서버에 닿지 않습니다({type(e).__name__})", False
    if r.status_code == 503:
        return None, "판독 서버가 모델 검증 실패로 중지했습니다", True
    if r.status_code != 200:
        return None, f"판독 서버 모델 확인 응답 {r.status_code}", False
    try:
        data = r.json()
    except ValueError:
        return None, "판독 서버 모델 확인 응답이 JSON이 아닙니다", False
    return (data, "", False) if isinstance(data, dict) else (None, "판독 서버 모델 확인 응답이 객체가 아닙니다", False)


def check_model(db, rc: RtConfig) -> ModelCheck:
    """판독 전에 모델을 확인한다. ① 서버 응답의 `model_cd`·`threshold_cd`가 설정과 같고 ② `lg_model`에 그 `model_cd`가 `승인`이고
    ③ 서버가 말한 파일로 만든 목록 해시가 `lg_model.artifact_sha256`과 같아야 한다. 서버 응답은 몇 분 재사용하고,
    ②·③의 DB 쪽은 매번 새로 읽는다(화면에서 중지하면 바로 멈춘다)."""
    now = time.monotonic()
    hit = _model_cache.get("hit")
    if hit and hit["url"] == rc.base_url and now - hit["at"] < MODEL_CACHE_SEC:
        data = hit["data"]
    else:
        data, why, bad = _fetch_model(rc)
        if data is None:
            return ModelCheck(False, retry=not bad, why=why)
        _model_cache["hit"] = {"url": rc.base_url, "at": now, "data": data}
    if data.get("ok") is False:
        return ModelCheck(False, why="판독 서버가 모델 검증 실패 상태입니다")
    if data.get("model_cd") != rc.model_cd:
        return ModelCheck(False, why="서버 model_cd가 설정과 다릅니다")
    if data.get("threshold_cd") != rc.threshold_cd:
        return ModelCheck(False, why="서버 threshold_cd가 설정과 다릅니다")
    with db.session() as s:
        row = s.get(LgModel, rc.model_cd)
        status, expected = (row.status, row.artifact_sha256) if row is not None else (None, None)
    if status != MODEL_APPROVED:
        return ModelCheck(False, why=f"반입 기록 {rc.model_cd}이(가) 승인 상태가 아닙니다({status or '기록 없음'})")
    files = data.get("files")
    actual = listing_hash(files) if isinstance(files, list) else None
    if actual is None or actual != expected:
        return ModelCheck(False, why="서버 파일 목록 해시가 승인 기록과 다릅니다")
    return ModelCheck(True)


# ---------------------------------------------------------------- 결과 꼴


def make_result(status: str, reason: str | None = None, *, film_score: Any = None, marks: list | None = None,
                model_cd: str | None = None, threshold_cd: str | None = None) -> dict:
    return {"status": status, "reason": reason, "film_score": film_score, "marks": marks or [], "model_cd": model_cd,
            "threshold_cd": threshold_cd, "read_at": clock.now().isoformat(timespec="seconds")}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def clean_marks(raw: Any) -> list[dict]:
    """판독 서버의 흔적 목록을 MES가 받는 꼴로 줄인다: 상자(x,y,w,h)·점수·종류 추정만, 점수 높은 순 50개까지."""
    out = []
    for m in raw if isinstance(raw, list) else []:
        if not isinstance(m, dict):
            continue
        box = {k: _num(m.get(k)) for k in ("x", "y", "w", "h", "score")}
        if any(v is None for v in box.values()):
            continue
        kind = m.get("kind") if isinstance(m.get("kind"), str) else None
        kind_cd = m.get("kind_cd") if isinstance(m.get("kind_cd"), (str, int)) and not isinstance(m.get("kind_cd"), bool) else None
        out.append({**box, "kind": kind, "kind_cd": kind_cd})
    out.sort(key=lambda m: -m["score"])
    return out[:MAX_MARKS]


# ---------------------------------------------------------------- 영상 한 장 판독


class Retry(Exception):
    """다시 시도할 일(서버 응답 없음·5xx). `server_down`이면 이번 묶음의 나머지도 건드리지 않는다."""

    def __init__(self, why: str, *, server_down: bool = False):
        super().__init__(why)
        self.why = why
        self.server_down = server_down


@dataclass
class Outcome:
    result: dict
    ms: int = 0
    why: str = ""  # 감사 `detail.why`에 넣는 짧은 사유(모델 불일치의 까닭 등)


def _request_id_for(request_id: str, attach_seq: int) -> str:
    """판독 서버 `X-Request-Id`: `{요청ID}-{attach_seq}`, 40자·`[A-Za-z0-9._-]`로 맞춘다. 넘치면 앞을 자르고 해시 꼬리를 붙인다."""
    raw = f"{request_id}-{attach_seq}"
    rid = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    if len(rid) <= 40 and rid == raw:
        return rid
    return rid[:27] + "-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _fetch_image(db, attach_seq: int) -> tuple[bytes, str]:
    """IF-AI-28로 MES에서 영상을 받는다. (바이트, content_type). 서버 문제면 `Retry`, 그 밖의 거절·깨진 응답은 `ValueError(사유)`."""
    try:
        with db.session() as s:
            resp = peers.call(s, MES_READ_ACCOUNT, "IF-AI-28", "GET", MEDIA_PATH.format(attach_seq=attach_seq),
                              if_key=f"nde-media/{attach_seq}")
    except peers.PeerUnavailable as e:
        raise Retry(f"MES 연동 계정을 쓸 수 없습니다: {e.reason}"[:200]) from None
    if resp.retryable:
        raise Retry(f"MES 영상 가져오기 실패({resp.status or '연결 오류'})")
    if not resp.ok:
        raise ValueError(f"MES가 영상을 내주지 않았습니다({resp.status})")
    b = resp.body
    if not isinstance(b, dict) or b.get("attach_seq") != attach_seq or not isinstance(b.get("data_b64"), str):
        raise ValueError("MES 영상 응답의 꼴이 맞지 않습니다")
    ctype = str(b.get("content_type") or "").split(";")[0].strip().lower()
    try:
        data = base64.b64decode(b["data_b64"], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("MES 영상 응답의 base64가 깨졌습니다") from None
    return data, ctype


def _call_reader(rc: RtConfig, key: str, data: bytes, ctype: str, rid: str, sha: str) -> dict:
    import httpx

    headers = {"Authorization": f"Bearer {key}", "X-Request-Id": rid, "X-Image-Sha256": sha, "Content-Type": ctype}
    try:
        with _rt_client(rc) as c:
            r = c.post(rc.base_url + "/v1/rt/read", content=data, headers=headers)
    except httpx.HTTPError as e:
        raise Retry(f"판독 서버 응답 없음({type(e).__name__})", server_down=True) from None
    if r.status_code >= 500:
        raise Retry(f"판독 서버 오류 {r.status_code}", server_down=True)
    if r.status_code == 409:
        return make_result("실패", "해시불일치")
    if r.status_code != 200:
        return make_result("실패", "서버오류")
    try:
        body = r.json()
    except ValueError:
        return make_result("실패", "서버오류")
    if not isinstance(body, dict):
        return make_result("실패", "서버오류")
    if body.get("model_cd") != rc.model_cd or body.get("threshold_cd") != rc.threshold_cd:
        return make_result("실패", "모델불일치")  # 04 5.2절과 같은 방식: 응답이 설정과 다르면 결과를 버린다
    status = body.get("status")
    if status not in ("흔적있음", "흔적없음", "확인불가"):
        return make_result("실패", "서버오류")
    reason = body.get("reason") if isinstance(body.get("reason"), str) else None
    return make_result(status, reason, film_score=_num(body.get("film_score")), marks=clean_marks(body.get("marks")),
                       model_cd=rc.model_cd, threshold_cd=rc.threshold_cd)


def read_image(db, rc: RtConfig, *, request_id: str, attach_seq: int, sha256: str, sec_grade: int | None,
               data_origin: int | None) -> Outcome:
    """영상 한 장: 꺼짐 → 등급 → 모델 확인 → IF-AI-28 → 해시 대조 → 판독 서버. 결과가 나면 `Outcome`, 다시 시도할 일이면 `Retry`.
    영상 바이트는 이 함수의 지역 변수뿐이고 끝나면 버린다."""
    t0 = time.perf_counter()

    def done(result: dict, why: str = "") -> Outcome:
        return Outcome(result, int((time.perf_counter() - t0) * 1000), why)

    with db.session() as s:
        screen_on = switch_screen_enabled(s)
    if not rc.enabled or not screen_on:
        return done(make_result("꺼짐"))
    # 04 2절 사내 경로 규칙: 통제기술(4)·발주처/라이선서 제공(2·3)·등급이나 출처를 못 읽음 → 사내로도 보내지 않고 영상도 가져오지 않는다
    if sec_grade is None or data_origin is None or sec_grade == 4 or data_origin in (2, 3):
        return done(make_result("확인불가", "등급"))
    mc = check_model(db, rc)
    if not mc.ok:
        if mc.retry:
            raise Retry(mc.why[:200], server_down=True)
        log.warning("RT 모델 확인 실패: %s", mc.why)
        return done(make_result("실패", "모델불일치"), mc.why)
    key = _key(rc)
    if key is None:
        raise Retry(f"환경 변수 {rc.api_key_env}에 판독 서버 키가 없습니다", server_down=True)
    try:
        data, ctype = _fetch_image(db, attach_seq)
    except ValueError as e:
        log.warning("RT 영상 가져오기 거절 attach_seq=%s: %s", attach_seq, e)
        return done(make_result("실패", "서버오류"))
    try:
        if hashlib.sha256(data).hexdigest() != sha256:
            return done(make_result("실패", "해시불일치"))
        if ctype not in IMAGE_TYPES:
            return done(make_result("실패", "서버오류"))
        res = _call_reader(rc, key, data, ctype, _request_id_for(request_id, attach_seq), sha256)
        return done(res, "응답 model_cd·threshold_cd가 설정과 다릅니다" if res["reason"] == "모델불일치" else "")
    finally:
        del data


# ---------------------------------------------------------------- 처리 작업


def backoff(tries: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_BASE_SEC * (2 ** max(tries - 1, 0)), BACKOFF_CAP_SEC))


def _claim(db, now) -> tuple[int, str, int, str, int | None, int | None] | None:
    """가장 오래된 처리 대상 한 장을 `판독중`으로 집는다. (img_seq, request_id, attach_seq, sha256, sec_grade, data_origin)"""
    with db.session() as s:
        q = (select(RtImg, RtReq.request_id).join(RtReq, RtReq.req_seq == RtImg.req_seq)
             .where(RtImg.next_at <= now, or_(RtImg.status == IMG_WAIT, RtImg.status == IMG_READING))
             .order_by(RtImg.img_seq).limit(1))
        row = s.execute(q).first()
        if row is None:
            return None
        img, rid = row
        img.status, img.next_at = IMG_READING, now + timedelta(minutes=READ_LEASE_MIN)
        return img.img_seq, rid, img.attach_seq, img.sha256, img.sec_grade, img.data_origin


def _finish(db, img_seq: int, request_id: str, attach_seq: int, sha256: str, rc: RtConfig, out: Outcome, why: str = "") -> None:
    with db.session() as s:
        img = s.get(RtImg, img_seq)
        img.status, img.result, img.tries, img.next_at = IMG_DONE, json.dumps(out.result, ensure_ascii=False), 0, clock.now()
        img.last_error = None
        r = out.result
        au.record("RT선판독", actor_kind=au.HUB, actor_id="RT.PREREAD", target=f"{request_id}#{attach_seq}"[:200], result=r["status"],
                  detail={"stage": "판독", "request_id": request_id, "attach_seq": attach_seq, "sha256": sha256,
                          "model_cd": rc.model_cd, "threshold_cd": rc.threshold_cd, "status": r["status"], "reason": r["reason"],
                          "ms": out.ms, **({"why": why[:100]} if why else {})}, session=s)


def _retry_or_fail(db, img_seq: int, request_id: str, attach_seq: int, sha256: str, rc: RtConfig, why: str) -> bool:
    """실패 횟수를 올리고 대기 시간을 늘려 다시 `대기`로. `max_tries`를 넘으면 `실패/서버오류`로 끝낸다. 끝냈으면 True."""
    with db.session() as s:
        img = s.get(RtImg, img_seq)
        img.tries += 1
        img.last_error = why[:200]
        if img.tries < rc.max_tries:
            img.status, img.next_at = IMG_WAIT, clock.now() + backoff(img.tries)
            return False
    _finish(db, img_seq, request_id, attach_seq, sha256, rc, Outcome(make_result("실패", "서버오류")), why)
    return True


@dataclass
class Counts:
    done: int = 0
    retried: int = 0
    failed_out: int = 0
    sent: int = 0
    send_retry: int = 0
    send_failed: int = 0
    notes: list[str] = field(default_factory=list)


def process_pending(db, limit: int = BATCH) -> Counts:
    """`대기`이고 `next_at`이 지난 영상을 오래된 순으로 `limit`장까지 판독한다(영상은 한 장씩 집는다)."""
    rc = rtconfig.current()
    c = Counts()
    for _ in range(limit):
        claimed = _claim(db, clock.now())
        if claimed is None:
            break
        img_seq, request_id, attach_seq, sha, grade, origin = claimed
        try:
            out = read_image(db, rc, request_id=request_id, attach_seq=attach_seq, sha256=sha, sec_grade=grade, data_origin=origin)
        except Retry as e:
            if _retry_or_fail(db, img_seq, request_id, attach_seq, sha, rc, e.why):
                c.failed_out += 1
            else:
                c.retried += 1
            if e.server_down:
                break  # 서버가 안 되는데 나머지를 다 두드리지 않는다
            continue
        except Exception:  # noqa: BLE001  한 장의 버그가 줄 전체를 막지 않게(영상·본문은 로그에 남지 않는다)
            log.exception("RT 선판독 처리 오류 attach_seq=%s", attach_seq)
            if _retry_or_fail(db, img_seq, request_id, attach_seq, sha, rc, "처리 중 오류가 났습니다(서버 로그 참고)"):
                c.failed_out += 1
            else:
                c.retried += 1
            continue
        _finish(db, img_seq, request_id, attach_seq, sha, rc, out, out.why)
        c.done += 1
    return c


# ---------------------------------------------------------------- IF-AI-27 보내기


def _result_item(img: RtImg) -> dict:
    r = json.loads(img.result or "{}")
    return {"attach_seq": img.attach_seq, "status": r.get("status"), "reason": r.get("reason"), "film_score": r.get("film_score"),
            "marks": r.get("marks") or [], "model_cd": r.get("model_cd"), "threshold_cd": r.get("threshold_cd"),
            "read_at": r.get("read_at")}


def send_results(db, limit: int = 20) -> Counts:
    """`완료` 영상을 요청 단위로 모아 IF-AI-27로 보낸다. 요청의 영상이 모두 판독을 마친 뒤(대기·판독중이 없을 때) 한 번에 보낸다.
    실패하면 같은 지수 대기로 다시, `max_tries`를 넘으면 `보냄실패`."""
    rc = rtconfig.current()
    c = Counts()
    now = clock.now()
    with db.session() as s:
        reqs = list(s.scalars(select(RtReq).where(RtReq.req_seq.in_(
            select(RtImg.req_seq).where(RtImg.status == IMG_DONE, RtImg.next_at <= now))).order_by(RtReq.req_seq).limit(limit)))
        todo = []
        for rq in reqs:
            imgs = list(s.scalars(select(RtImg).where(RtImg.req_seq == rq.req_seq).order_by(RtImg.attach_seq)))
            if any(i.status in (IMG_WAIT, IMG_READING) for i in imgs):
                continue
            ready = [i for i in imgs if i.status == IMG_DONE and i.next_at <= now]
            if ready:
                todo.append((rq.req_seq, rq.request_id, [i.img_seq for i in ready],
                             {"request_id": rq.request_id, "results": [_result_item(i) for i in ready]}))
    for req_seq, request_id, img_seqs, payload in todo:
        ok, why = _post_results(db, payload)
        with db.session() as s:
            imgs = [s.get(RtImg, n) for n in img_seqs]
            if ok:
                for i in imgs:
                    i.status, i.sent_at, i.last_error = IMG_SENT, clock.now(), None
                c.sent += len(imgs)
                continue
            for i in imgs:
                i.tries += 1
                i.last_error = why[:200]
                if i.tries >= rc.max_tries:
                    i.status = IMG_SEND_FAILED
                    c.send_failed += 1
                else:
                    i.next_at = clock.now() + backoff(i.tries)
                    c.send_retry += 1
    return c


def _post_results(db, payload: dict) -> tuple[bool, str]:
    try:
        with db.session() as s:
            resp = peers.call(s, MES_RESULT_ACCOUNT, "IF-AI-27", "POST", RESULT_PATH, payload=payload, if_key=payload["request_id"])
    except peers.PeerUnavailable as e:
        return False, f"MES 연동 계정을 쓸 수 없습니다: {e.reason}"[:200]
    if resp.ok:
        return True, ""
    return False, f"MES가 결과를 받지 않았습니다({resp.status or '연결 오류'})"
