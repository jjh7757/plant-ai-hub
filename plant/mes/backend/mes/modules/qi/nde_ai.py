"""RT 영상 AI 선판독의 MES 쪽 — `docs/설계/50-AI/09-RT-선판독.md` 2·4·5절, 연동 계약 IF-AI-26·27·28.

AI는 판정하지 않는다. 이 파일의 모든 것은 **참고 기록**(`qi_nde_ai`)이고 `qi_nde_joint`의 칸은 하나도 바꾸지 않는다. 결과는 IF-MES-07·데이터북·성적서로 나가지 않는다.

## 흐름

| 단계 | 처리 |
|---|---|
| 촬영 기록 저장(`nde_services.nde_shots`) | `enqueue_new_images`: RT 방법 이음에 새로 붙은 사진 파일마다 `qi_nde_ai` 행(`대기`)을 만들고 그 이음 단위로 IF-AI-26을 대기열에 쌓는다(같은 트랜잭션). 설정 `qi.ai_rt_enabled`가 꺼져 있으면 행도 대기열도 만들지 않는다 |
| IF-AI-28 (`nde_media`) | 허브가 영상을 가져간다. `qi_nde_ai`에 있는 번호만, 통제기술·발주처/라이선서 제공이면 거절, 저장소의 바이트 해시가 `file_hash`와 다르면 내주지 않는다. 연동 기록에는 요약만 남는다 |
| IF-AI-27 (`rt_results`) | 허브가 결과를 쓴다. `qi_nde_ai`만 바꾼다. 한 줄이라도 형식이 틀리면 422로 통째 거절, 모르는 번호는 건너뜀 |
| 묶음 확정(`insp_services._confirm`) | `on_confirm`: 이음마다 검사원 판정과 AI 분류를 대조해 `mismatch`(놓침·흔적합격)를 적고 `놓침`이면 `QI-AI-MISS` |
| 판독 화면(P05-04·P05-05) | 이음 목록의 선판독 칸·정렬 순번(`joint_ai`), 영상별 흔적 상자(`ai_images`), 처음 여는 영상의 표시 끔(`first_view`), 열람·확대 기록(`mark_seen`), 무작위 확인(`zoom_pending`) |

## 정한 것

- 연동의 `attach_seq` = `qi_nde_ai.ai_seq`. 요청 ID는 `RT-{insp_seq}-{joint_seq}-R{차수}-{n}`(n은 그 이음·차수의 몇 번째 요청, 40자 이내). 같은 이음을 다시 찍어 새 파일이 붙으면 새 요청 ID다.
- 이미 `qi_nde_ai` 행이 있는 파일은 다시 보내지 않는다. 사진이 아닌 파일(content_type이 `image/*`가 아님)은 뺀다.
- 등급·출처 대응: 허브의 `sec_grade`는 1511의 `수준`(1~4, 4 = 통제기술), `data_origin`은 1512의 순번(1 자사 · 2 발주처 제공 · 3 라이선서 제공)이다
  (IF-MES-07과 같은 `outbound.origin_level`). 읽지 못하면 null — 허브가 `확인불가`(사유 `등급`)로 돌려준다.
- 한 이음의 영상이 여럿이면 한 장이라도 `흔적있음`이면 `흔적있음`, 모두 `흔적없음`이어야 `흔적없음`으로 본다. 그 밖은 `확인불가`·`실패`·`대기`·`꺼짐`이 우선하는 순서로 하나를 고른다.
- 무작위 확인: 결과가 `흔적없음`으로 들어올 때 `qi.ai_sample_pct`% 확률로 `sample_pick`을 켠다(한 번 뽑으면 그대로). 뽑힌 영상은 판독 화면에 알리지 않고,
  POP에서 그 이음의 판독을 저장할 때 `zoom_viewed`가 아니면 거절한다. 관리 화면(05-07)은 AI 표시가 없어 이 확인을 하지 않는다.
- 엇갈림 알림 `QI-AI-MISS`의 받는 사람: 품질책임자(`QAMGR`, 그 공장을 읽는 사람)와 시스템 관리자(`SYSADMIN`) — MES에는 "모델 관리자" 역할이 없어 모델을 운영하는 쪽에 가까운 시스템 관리자로 갈음했다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import mimetypes
import random
import struct
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session



from ..ifm.services import IfReject, InboundData, InboundRequest, InboundResult, if_endpoint, if_enqueue, if_route
from ..md.models import MdInspItem
from ..sy import services as _sy
from ..sy.models import SyAttachFile
from .common import cd, group_users, nm, notify
from .models import QiInsp, QiNde, QiNdeAi, QiNdeJoint
from .outbound import origin_level

log = logging.getLogger("mes.qi.ai")

IF_REQUEST, IF_RESULT, IF_MEDIA = "IF-AI-26", "IF-AI-27", "IF-AI-28"
if_route(IF_REQUEST, "/if/v1/hub/rt/requests")

RESULT_STATUSES = ("흔적있음", "흔적없음", "확인불가", "실패", "꺼짐")  # IF-AI-27이 줄 수 있는 분류(`대기`는 MES가 정한다)
REASONS = ("띠없음", "등급", "해시불일치", "서버오류", "모델불일치")
MARK_LIMIT = 50  # `marks`는 50개까지만 저장
MAX_IMAGES = 20  # 허브가 한 요청에 받는 영상 수(`rt.services.MAX_IMAGES`)
MAX_RESULTS = 100
KST = timezone(timedelta(hours=9))
# 이음 하나의 영상들을 한 분류로 모을 때 앞선 것이 이긴다(흔적없음은 모두가 흔적없음일 때만)
_PRIORITY = ("흔적있음", "확인불가", "실패", "대기", "꺼짐", "흔적없음")
# [선판독 순]: 흔적있음 → 확인불가(와 결과가 없는 것) → 흔적없음. 값이 작을수록 먼저
_RANK = {"흔적있음": 0, "확인불가": 1, "실패": 1, "대기": 1, "꺼짐": 1, "흔적없음": 2}
rng: Any = random.SystemRandom()  # 시험이 바꿔 끼운다


# ---------------------------------------------------------------- 설정·영상 도우미

def enabled(s: Session) -> bool:
    return _sy.env_bool("qi.ai_rt_enabled", False, session=s)


def sample_pct(s: Session) -> int:
    return max(0, min(100, _sy.env_int("qi.ai_sample_pct", 10, session=s)))


def _is_image(f: dict | SyAttachFile) -> bool:
    ct = f["content_type"] if isinstance(f, dict) else f.content_type
    name = f["file_name"] if isinstance(f, dict) else f.file_name
    ct = ct or mimetypes.guess_type(name or "")[0] or ""
    return ct.lower().startswith("image/")


def _content_type(f: SyAttachFile) -> str:
    return f.content_type or mimetypes.guess_type(f.file_name or "")[0] or "application/octet-stream"


def image_size(data: bytes) -> tuple[int, int] | None:
    """영상 원본의 가로·세로 화소. 흔적 상자는 원본 화소 기준이라 화면이 비율로 그리려면 필요하다. 읽지 못하면 None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return (w, h) if w and h else None
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                m = data[i + 1]
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    i += 2
                    continue
                n = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return (w, h) if w and h else None
                i += 2 + n
        import pymupdf

        px = pymupdf.Pixmap(data)
        return (px.width, px.height) if px.width and px.height else None
    except Exception:  # noqa: BLE001 - 크기를 못 읽으면 상자를 겹치지 않는다
        return None


def _live_files(group: int | None, s: Session) -> list[SyAttachFile]:
    if not group:
        return []
    return list(s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == group, SyAttachFile.is_deleted == False)  # noqa: E712
                          .order_by(SyAttachFile.serl)))


# ---------------------------------------------------------------- IF-AI-26: 촬영 기록 저장 때 쌓기

def _level(f: SyAttachFile, s: Session) -> tuple[int | None, int | None]:
    try:
        g = _sy.grade_level(f.sec_grade, session=s) or None
    except Exception:  # noqa: BLE001 - 읽지 못하면 null(허브가 `확인불가`로 돌려준다)
        g = None
    try:
        o = origin_level(f.data_origin, s)
    except Exception:  # noqa: BLE001
        o = None
    return (g if g and 1 <= g <= 4 else None), (o if o and 1 <= o <= 3 else None)


def _request_count(insp_seq: int, joint_seq: int, rev: int, s: Session) -> int:
    return len({r for r in s.scalars(select(QiNdeAi.request_id).where(QiNdeAi.insp_seq == insp_seq, QiNdeAi.joint_seq == joint_seq,
                                                                     QiNdeAi.repair_rev == rev))})


def enqueue_new_images(i: QiInsp, n: QiNde, r: QiNdeJoint, s: Session) -> int:
    """촬영 기록 저장 때: RT 방법 이음에 새로 붙은 사진 파일마다 `qi_nde_ai`(`대기`)를 만들고 이음 단위로 IF-AI-26을 쌓는다. 쌓은 요청 수.
    설정이 꺼져 있거나 RT가 아니면 아무것도 하지 않는다. 같은 이음을 다시 찍어 새 파일이 붙으면 새 요청 ID로 쌓는다."""
    if not enabled(s) or not r.attach_group_seq:
        return 0
    m = s.get(MdInspItem, n.insp_item_seq)
    if m is None or m.insp_item_cd != "RT":
        return 0
    known = {x for x in s.scalars(select(QiNdeAi.serl).where(QiNdeAi.attach_group_seq == r.attach_group_seq))}
    fresh = [f for f in _live_files(r.attach_group_seq, s) if f.serl not in known and _is_image(f)]
    made = 0
    for k in range(0, len(fresh), MAX_IMAGES):
        chunk = fresh[k:k + MAX_IMAGES]
        no = _request_count(i.insp_seq, r.joint_seq, r.repair_rev, s) + 1
        rid = f"RT-{i.insp_seq}-{r.joint_seq}-R{r.repair_rev}-{no}"
        rows: list[QiNdeAi] = []
        for f in chunk:
            a = QiNdeAi(attach_group_seq=f.attach_group_seq, serl=f.serl, file_hash=f.file_hash, insp_seq=i.insp_seq, joint_seq=r.joint_seq,
                        repair_rev=r.repair_rev, request_id=rid, status=cd("5532", "대기", s), reader_viewed=False, sample_pick=False,
                        zoom_viewed=False)
            s.add(a)
            rows.append(a)
        s.flush()
        images, top = [], None
        for a, f in zip(rows, chunk):
            g, o = _level(f, s)
            images.append({"attach_seq": a.ai_seq, "sha256": f.file_hash, "sec_grade": g, "data_origin": o})
            top = f.sec_grade if top is None else _sy.grade_max(top, f.sec_grade, session=s)
        payload = {"request_id": rid, "insp_seq": i.insp_seq, "joint_seq": r.joint_seq, "joint_no": r.joint_no[:40], "repair_rev": r.repair_rev,
                   "stage": (nm(r.stage, s) or "")[:20], "images": images}
        if_enqueue(IF_REQUEST, rid, payload, "qi_nde_ai", rows[0].ai_seq, top, session=s)
        made += 1
    return made


# ---------------------------------------------------------------- IF-AI-28: 영상 내주기

@if_endpoint(IF_MEDIA, "/mes/ai/nde-media/{attach_seq}", method="GET", log_summary=True)
def nde_media(req: InboundRequest) -> InboundData:
    """허브가 판독할 영상을 가져간다. 응답 `{attach_seq, sha256, content_type, data_b64}`. 영상 본문은 연동 기록에 남지 않는다(기록은 요청의 요약뿐)."""
    s = req.session
    try:
        seq = int(req.path_params.get("attach_seq", ""))
    except ValueError:
        raise IfReject(404, "not_found", "선판독 대상 영상이 아닙니다.") from None
    a = s.get(QiNdeAi, seq)
    if a is None:
        raise IfReject(404, "not_found", "선판독 대상 영상이 아닙니다.")
    f = s.get(SyAttachFile, (a.attach_group_seq, a.serl))
    if f is None or f.is_deleted:
        raise IfReject(404, "file_deleted", "영상 파일이 지워졌습니다.")
    g, o = _level(f, s)
    if g is None or o is None or g >= 4 or o >= 2:  # 허브도 거르지만 한 겹 더: 통제기술·발주처/라이선서 제공·읽지 못한 등급은 내주지 않는다
        raise IfReject(403, "forbidden_grade", "이 영상은 사내 판독 서버로도 내보낼 수 없습니다(등급·출처).")
    try:
        from plant_common import attach as attachmod

        _row, data = attachmod.read_file(f.attach_group_seq, f.serl, session=s)
    except (OSError, ValueError):
        raise IfReject(404, "file_deleted", "영상 파일을 읽지 못했습니다.") from None
    digest = hashlib.sha256(data).hexdigest()
    if digest != a.file_hash or digest != f.file_hash:
        log.warning("선판독 영상 해시 불일치 ai_seq=%s", seq)
        raise IfReject(409, "hash_mismatch", "저장된 영상의 해시가 요청 때와 다릅니다. 내주지 않습니다.")
    return InboundData({"attach_seq": seq, "sha256": digest, "content_type": _content_type(f), "data_b64": base64.b64encode(data).decode("ascii")},
                       if_key=str(seq))


# ---------------------------------------------------------------- IF-AI-27: 결과 받기

def _num(v: Any, where: str, *, lo: float | None = None, hi: float | None = None, none_ok: bool = False) -> float | None:
    if v is None and none_ok:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{where}은 숫자입니다.")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ValueError(f"{where}이 범위를 벗어났습니다.")
    return float(v)


def _text(v: Any, where: str, n: int, *, none_ok: bool = True) -> str | None:
    if v is None and none_ok:
        return None
    if not isinstance(v, str) or len(v) > n:
        raise ValueError(f"{where}은 {n}자 이내 글입니다.")
    return v


def parse_read_at(v: Any) -> datetime | None:
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("read_at은 날짜·시각 글입니다.")
    try:
        d = datetime.fromisoformat(v.strip().replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("read_at의 형식이 틀립니다(YYYY-MM-DDTHH:MM:SS).") from None
    if d.tzinfo is not None:
        d = d.astimezone(KST).replace(tzinfo=None)
    return d.replace(microsecond=0)


def parse_results(body: Any) -> dict:
    """IF-AI-27 본문 검사. 한 줄이라도 틀리면 `ValueError`(→ 422로 통째 거절). 받은 값을 되돌려 쓰지 않는다."""
    if not isinstance(body, dict):
        raise ValueError("본문은 JSON 객체입니다.")
    rid = body.get("request_id")
    if not isinstance(rid, str) or not 1 <= len(rid) <= 40:
        raise ValueError("request_id는 40자 이내 글입니다.")
    items = body.get("results")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_RESULTS:
        raise ValueError(f"results는 1~{MAX_RESULTS}개 목록입니다.")
    rows, seen = [], set()
    for k, it in enumerate(items):
        w = f"results[{k}]"
        if not isinstance(it, dict):
            raise ValueError(f"{w}는 JSON 객체입니다.")
        seq = it.get("attach_seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError(f"{w}.attach_seq는 1 이상 정수입니다.")
        if seq in seen:
            raise ValueError(f"{w}.attach_seq가 겹칩니다.")
        seen.add(seq)
        status = it.get("status")
        if status not in RESULT_STATUSES:
            raise ValueError(f"{w}.status는 {'·'.join(RESULT_STATUSES)} 중 하나입니다.")
        reason = it.get("reason")
        if reason is not None and reason not in REASONS:
            raise ValueError(f"{w}.reason은 {'·'.join(REASONS)} 중 하나이거나 null입니다.")
        marks_in = it.get("marks")
        if marks_in is None:
            marks_in = []
        if not isinstance(marks_in, list):
            raise ValueError(f"{w}.marks는 목록입니다.")
        marks = []
        for j, m in enumerate(marks_in):
            mw = f"{w}.marks[{j}]"
            if not isinstance(m, dict):
                raise ValueError(f"{mw}는 JSON 객체입니다.")
            marks.append({"x": _num(m.get("x"), f"{mw}.x"), "y": _num(m.get("y"), f"{mw}.y"),  # 화면이 영상 안으로 잘라 그린다
                          "w": _num(m.get("w"), f"{mw}.w", lo=0), "h": _num(m.get("h"), f"{mw}.h", lo=0),
                          "score": _num(m.get("score"), f"{mw}.score", lo=0, hi=1, none_ok=True),
                          "kind": _text(m.get("kind"), f"{mw}.kind", 20), "kind_cd": _text(m.get("kind_cd"), f"{mw}.kind_cd", 20)})
        try:
            rows.append({"attach_seq": seq, "status": status, "reason": reason, "marks": marks,
                         "film_score": _num(it.get("film_score"), f"{w}.film_score", lo=0, hi=1, none_ok=True),
                         "model_cd": _text(it.get("model_cd"), f"{w}.model_cd", 40), "threshold_cd": _text(it.get("threshold_cd"), f"{w}.threshold_cd", 40),
                         "read_at": parse_read_at(it.get("read_at"))})
        except ValueError as e:
            raise ValueError(f"{w}: {e}") from None
    return {"request_id": rid, "results": rows}


def _validate_results(body: Any) -> str | None:
    try:
        parse_results(body)
    except ValueError as e:
        return str(e)
    return None


@if_endpoint(IF_RESULT, "/mes/ai/rt-results", key_of=lambda b: b.get("request_id") if isinstance(b, dict) else None, rows_key="results",
             validate=_validate_results)
def rt_results(req: InboundRequest) -> InboundResult:
    """허브가 판독 결과를 쓴다. `qi_nde_ai`만 바꾼다(다른 표는 손대지 않는다)."""
    s = req.session
    p = parse_results(req.body)
    res = req.result
    pct = sample_pct(s)
    touched: set[int] = set()
    for it in p["results"]:
        a = s.get(QiNdeAi, it["attach_seq"])
        if a is None or a.request_id != p["request_id"]:
            res.skip(it["attach_seq"])
            continue
        was = nm(a.status, s)
        a.status = cd("5532", it["status"], s)
        a.reason = it["reason"]
        a.film_score = Decimal(str(it["film_score"])).quantize(Decimal("0.0001")) if it["film_score"] is not None else None
        a.marks = json.dumps(sorted(it["marks"], key=lambda m: -(m["score"] or 0))[:MARK_LIMIT], ensure_ascii=False)
        a.model_cd, a.threshold_cd, a.read_at = it["model_cd"], it["threshold_cd"], it["read_at"]
        if it["status"] == "흔적없음":
            if was != "흔적없음":  # 무작위 확인: 새로 흔적없음이 된 영상만 뽑는다(다시 와도 한 번 뽑은 것은 그대로)
                a.sample_pick = bool(pct) and rng.random() * 100 < pct
        else:
            a.sample_pick = False
        res.ok(it["attach_seq"])
        touched.add(a.joint_seq)
        s.flush()
    for jseq in touched:  # 묶음이 이미 확정된 뒤에 온 결과면 그때 엇갈림을 계산한다
        row = s.scalars(select(QiNdeAi).where(QiNdeAi.request_id == p["request_id"], QiNdeAi.joint_seq == jseq)).first()
        i = s.get(QiInsp, row.insp_seq) if row else None
        if i is not None and nm(i.status, s) == "확정":
            _judge_joint(i, s, row.joint_seq, row.repair_rev)
    return res


# ---------------------------------------------------------------- 이음 단위 모으기

def _rows_of(insp_seq: int, s: Session, joint_seq: int | None = None) -> list[QiNdeAi]:
    q = select(QiNdeAi).where(QiNdeAi.insp_seq == insp_seq)
    if joint_seq is not None:
        q = q.where(QiNdeAi.joint_seq == joint_seq)
    out = []
    live: dict[tuple[int, int], bool] = {}
    for a in s.scalars(q.order_by(QiNdeAi.ai_seq)):
        k = (a.attach_group_seq, a.serl)
        if k not in live:
            f = s.get(SyAttachFile, k)
            live[k] = f is not None and not f.is_deleted
        if live[k]:
            out.append(a)
    return out


def classify(rows: list[QiNdeAi], s: Session) -> str | None:
    """이음의 영상들 → 한 분류. 한 장이라도 흔적있음이면 흔적있음, 모두 흔적없음이어야 흔적없음. 영상이 없으면 None."""
    names = {nm(a.status, s) for a in rows}
    if not names:
        return None
    for n in _PRIORITY:
        if n in names:
            return n
    return None


def _mark_count(rows: list[QiNdeAi]) -> int:
    n = 0
    for a in rows:
        try:
            n += len(json.loads(a.marks or "[]"))
        except ValueError:
            pass
    return n


def joint_text(rows: list[QiNdeAi], s: Session) -> str | None:
    """이음 목록의 선판독 칸 글: `흔적 2`·`없음`·`확인불가`·`없음(꺼짐)`·`실패`·`대기`. 영상이 없으면 None."""
    c = classify(rows, s)
    if c is None:
        return None
    if c == "흔적있음":
        n = _mark_count(rows)
        return f"흔적 {n}" if n else "흔적"
    return {"흔적없음": "없음", "꺼짐": "없음(꺼짐)"}.get(c, c)


def joint_ai(insp_seq: int, s: Session) -> dict[tuple[int, int], dict]:
    """묶음의 이음마다 선판독 요약 `{(joint_seq, repair_rev): {ai_status, ai_text, ai_rank, ai_cnt}}`. 영상이 없는 이음은 빠진다."""
    by: dict[tuple[int, int], list[QiNdeAi]] = {}
    for a in _rows_of(insp_seq, s):
        by.setdefault((a.joint_seq, a.repair_rev), []).append(a)
    out = {}
    for k, rows in by.items():
        c = classify(rows, s)
        out[k] = {"ai_status": c, "ai_text": joint_text(rows, s), "ai_rank": _RANK.get(c, 1), "ai_cnt": len(rows)}
    return out


def attach_to_joints(insp_seq: int, joints: list[dict], s: Session) -> None:
    """`nde_batch_view`의 이음 행에 선판독 요약을 더한다(영상이 없으면 칸은 None, 순번은 `확인불가`와 같게 1)."""
    info = joint_ai(insp_seq, s)
    for d in joints:
        x = info.get((d["joint_seq"], d["repair_rev"]))
        d.update(x if x else {"ai_status": None, "ai_text": None, "ai_rank": _RANK["확인불가"], "ai_cnt": 0})


# ---------------------------------------------------------------- 판독 화면(P05-05)

def ai_images(insp_seq: int, joint_seq: int, repair_rev: int, s: Session, *, mark_viewed: bool = True) -> list[dict]:
    """이음 판독 창이 보이는 영상별 선판독. 뽑힘 여부(`sample_pick`)는 싣지 않는다. 창을 여는 것은 첫 영상을 연 것으로 친다(`reader_viewed`).
    `first_view` = 이 열기 전에 한 번도 열리지 않았는가(처음 여는 영상은 표시를 끈 채로 연다 — 5.3절)."""
    rows = [a for a in _rows_of(insp_seq, s, joint_seq) if a.repair_rev == repair_rev]
    out = []
    for k, a in enumerate(rows):
        f = s.get(SyAttachFile, (a.attach_group_seq, a.serl))
        size = None
        if f is not None and a.status and nm(a.status, s) == "흔적있음":
            try:
                from plant_common import attach as attachmod

                size = image_size(attachmod.read_file(a.attach_group_seq, a.serl, session=s)[1])
            except Exception:  # noqa: BLE001
                size = None
        marks = []
        try:
            marks = json.loads(a.marks or "[]")
        except ValueError:
            pass
        out.append({"ai_seq": a.ai_seq, "serl": a.serl, "file_name": f.file_name if f else None, "status": nm(a.status, s), "reason": a.reason,
                    "film_score": float(a.film_score) if a.film_score is not None else None, "marks": marks,
                    "img_w": size[0] if size else None, "img_h": size[1] if size else None, "model_cd": a.model_cd,
                    "threshold_cd": a.threshold_cd, "read_at": a.read_at.isoformat(sep=" ") if a.read_at else None,
                    "first_view": not a.reader_viewed})
        if mark_viewed and k == 0:  # 창이 처음 보여 주는 영상. 다른 영상은 화면이 고를 때 `mark_seen`을 부른다
            a.reader_viewed = True
    s.flush()
    return out


def mark_seen(ai_seq: int, s: Session, *, zoom: bool = False) -> QiNdeAi:
    """영상을 열었다(`reader_viewed`), 확대 보기를 열었다(`zoom_viewed`)."""
    a = s.get(QiNdeAi, int(ai_seq))
    if a is None:
        from plant_common.errors import NotFound

        raise NotFound("선판독 영상이 아닙니다.")
    a.reader_viewed = True
    if zoom:
        a.zoom_viewed = True
    s.flush()
    return a


def zoom_pending(insp_seq: int, joint_seq: int, repair_rev: int, s: Session) -> bool:
    """무작위 확인에 뽑힌(`흔적없음` 중) 영상 중 확대 보기를 한 번도 열지 않은 것이 있는가."""
    return any(a.sample_pick and not a.zoom_viewed and nm(a.status, s) == "흔적없음"
               for a in _rows_of(insp_seq, s, joint_seq) if a.repair_rev == repair_rev)


def check_zoom(insp_seq: int, joint_seq: int, repair_rev: int, joint_no: str, s: Session) -> str | None:
    """POP 판독 저장 때: 뽑힌 영상의 확대 보기를 안 열었으면 거절 문구(뽑혔다는 말은 하지 않는다), 아니면 None."""
    if zoom_pending(insp_seq, joint_seq, repair_rev, s):
        return f"{joint_no}: 영상을 확대해서 자세히 본 뒤 저장하십시오(확대 보기 필요)."
    return None


# ---------------------------------------------------------------- 엇갈림(5.4절)

def _judge_joint(i: QiInsp, s: Session, joint_seq: int, repair_rev: int) -> str | None:
    j = s.get(QiNdeJoint, (i.insp_seq, joint_seq, repair_rev))
    rows = [a for a in _rows_of(i.insp_seq, s, joint_seq) if a.repair_rev == repair_rev]
    if j is None or not rows:
        return None
    verdict, ai = nm(j.judge, s), classify(rows, s)
    mm = None
    if verdict in ("불합격", "보류") and ai == "흔적없음":
        mm = "놓침"
    elif verdict == "합격" and ai == "흔적있음":
        mm = "흔적합격"
    was = {nm(a.mismatch, s) for a in rows}
    code = cd("5533", mm, s) if mm else None
    for a in rows:
        a.mismatch = code
    s.flush()
    if mm == "놓침" and "놓침" not in was:
        recips = group_users("QAMGR", i.plant_seq, s) + [("U", u) for u in _sy.group_members("SYSADMIN", session=s)]
        notify("QI-AI-MISS", recips, {"plant_seq": i.plant_seq, "ref_table": "qi_insp", "ref_seq": i.insp_seq, "sec_grade": i.sec_grade},
               {"insp_no": i.insp_no, "joint_no": j.joint_no, "judge": verdict}, f"AIMISS:{i.insp_seq}:{joint_seq}:{repair_rev}",
               merge_key=f"AIMISS:{i.insp_no}", s=s)
    return mm


def on_confirm(i: QiInsp, s: Session) -> dict[str, int]:
    """묶음 확정(정정 확정 포함) 때 이음마다 검사원 판정과 AI 분류를 대조한다. 반환 `{놓침: n, 흔적합격: n}`."""
    out: dict[str, int] = {}
    seen = {(a.joint_seq, a.repair_rev) for a in _rows_of(i.insp_seq, s)}
    for jseq, rev in sorted(seen):
        mm = _judge_joint(i, s, jseq, rev)
        if mm:
            out[mm] = out.get(mm, 0) + 1
    return out


def clear_mismatch(i: QiInsp, s: Session) -> None:
    """확정을 취소해 판정이 빠지면 엇갈림 표시도 뺀다."""
    for a in _rows_of(i.insp_seq, s):
        a.mismatch = None
    s.flush()


def mismatch_counts(s: Session, insp_seq: int | None = None) -> dict[str, int]:
    """엇갈림 건수(영상 줄이 아니라 이음 단위). 주간 보고용."""
    q = select(QiNdeAi.insp_seq, QiNdeAi.joint_seq, QiNdeAi.repair_rev, QiNdeAi.mismatch).where(QiNdeAi.mismatch.is_not(None))
    if insp_seq is not None:
        q = q.where(QiNdeAi.insp_seq == insp_seq)
    seen = {(a, b, c): d for a, b, c, d in s.execute(q)}
    out: dict[str, int] = {}
    for v in seen.values():
        n = nm(v, s)
        out[n] = out.get(n, 0) + 1
    return out


__all__ = ["enabled", "enqueue_new_images", "nde_media", "rt_results", "parse_results", "classify", "joint_ai", "attach_to_joints", "ai_images",
           "mark_seen", "zoom_pending", "check_zoom", "on_confirm", "clear_mismatch", "mismatch_counts", "image_size"]
