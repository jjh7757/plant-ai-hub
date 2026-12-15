"""허브로 보내기(경보 IF-AI-22, 지금 상태 IF-AI-24). 연동 서명 v2와 계정 `ops-to-hub`. 키 원문은 디스크에 없다(암호화한 서명 키만)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from plant_common.integration.client import IfClient, IfResponse, failure_note
from plant_common.integration.signing import derive_sign_key, key_hash, key_hint
from plant_common.security import Cipher

from .config import Config
from .state import State

ALERTS_PATH = "/if/v1/hub/ops/alerts"
STATUS_PATH = "/if/v1/hub/ops/status"


class KeyMissing(Exception):
    pass


def store_key(cfg: Config, raw: str, base_url: str | None) -> str:
    """`ifkey input`: 허브가 발급한 인증키(원문)에서 서명 키를 만들어 PLANTCOLLECT_ENC_KEY로 암호화해 둔다. 원문은 저장하지 않는다."""
    if not cfg.enc_key:
        raise KeyMissing("PLANTCOLLECT_ENC_KEY가 없습니다(Fernet 키를 환경 변수로 넣으십시오).")
    if len(raw) < 16:
        raise KeyMissing("인증키가 너무 짧습니다.")
    path: Path = cfg.key_path
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    same = old.get("key_hash") == key_hash(raw)
    rec = {"account": cfg.account, "key_hash": key_hash(raw), "key_hint": key_hint(raw),
           "key_enc": Cipher(cfg.enc_key).encrypt(derive_sign_key(raw)).decode("ascii"),
           "base_url": (base_url or old.get("base_url") or cfg.hub_url).rstrip("/")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return f"{cfg.account}: " + ("이미 넣은 키와 같습니다." if same else f"인증키를 넣었습니다(끝 4자리 {rec['key_hint']}).") \
        + f" 상대주소 {rec['base_url']}"


def load_client(cfg: Config) -> IfClient:
    if not cfg.key_path.exists():
        raise KeyMissing(f"{cfg.account} 인증키가 없습니다. 허브에서 `hub ifkey issue {cfg.account}`로 발급해 "
                         f"`plantcollect ifkey input {cfg.account}`로 넣으십시오.")
    if not cfg.enc_key:
        raise KeyMissing("PLANTCOLLECT_ENC_KEY가 없습니다.")
    rec = json.loads(cfg.key_path.read_text(encoding="utf-8"))
    sign_key = Cipher(cfg.enc_key).decrypt(rec["key_enc"].encode("ascii"))
    return IfClient(base_url=rec.get("base_url") or cfg.hub_url, account_id=cfg.account, sign_key=sign_key)


def send_status(cfg: Config, report: dict, client: IfClient | None = None) -> IfResponse:
    return (client or load_client(cfg)).request("POST", STATUS_PATH, payload=report)


@dataclass
class SendReport:
    sent: int = 0
    skipped: int = 0  # 허브가 이미 받았다고 건너뜀(같은 출처 사건 ID)
    dead: int = 0  # 업무 거절(4xx): 다시 보내도 같다
    retry_later: bool = False  # 5xx·연결 오류: 남겨 두고 다음 주기에
    error: str | None = None


def send_pending(cfg: Config, state: State, client: IfClient | None = None) -> SendReport:
    """쌓인 사건을 순서대로 보낸다. 성공(200번대)은 지우고, 업무 거절(4xx)은 `dead`로 옮기고, 5xx·연결 오류는 남기고 멈춘다."""
    rep = SendReport()
    if not state.pending:
        return rep
    client = client or load_client(cfg)
    while state.pending:
        ev = state.pending[0]
        r = client.request("POST", ALERTS_PATH, payload=ev)
        if r.ok:
            body = r.body if isinstance(r.body, dict) else {}
            if body.get("skipped"):
                rep.skipped += 1
            else:
                rep.sent += 1
            state.pending.pop(0)
        elif r.retryable:
            rep.retry_later, rep.error = True, f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
            break
        else:
            note = failure_note(r, f"HTTP {r.status}")
            state.dead.append({"event": ev, "reason": note, "body": (r.text or "")[:300]})
            state.pending.pop(0)
            rep.dead += 1
            rep.error = note
    return rep


RECORDS_PATH = "/if/v1/hub/ops/records"
RECORDS_PER_REQUEST = 500  # IF-AI-25 한 번에 받는 상한


@dataclass
class RecordsReport:
    sent: int = 0
    skipped: int = 0  # 허브가 이미 받았다고 건너뜀(같은 source_id)
    rejected: int = 0  # 허브가 거절한 건수(403·404 예전 판, 422). 다시 보내도 같다
    refused: bool = False  # 403·404: 허브가 이 인터페이스를 모른다(예전 판이거나 계정에 허용되지 않음). 한동안 쉰다
    retry_later: bool = False  # 5xx·연결 오류: 커서를 옮기지 않는다
    error: str | None = None

    @property
    def advance(self) -> bool:
        """커서를 앞으로 옮겨도 되는가: 다 받았거나, 거절돼서 다시 보내도 소용없을 때."""
        return not self.retry_later


def send_records(cfg: Config, records: list[dict], client: IfClient | None = None) -> RecordsReport:
    """500건씩 나눠 보낸다. 5xx·연결 오류는 멈추고(받은 앞 묶음은 다음에 source_id로 건너뛴다), 업무 거절은 그 묶음을 버린다(422는 다음 묶음으로)."""
    rep = RecordsReport()
    if not records:
        return rep
    client = client or load_client(cfg)
    for i in range(0, len(records), RECORDS_PER_REQUEST):
        chunk = records[i:i + RECORDS_PER_REQUEST]
        r = client.request("POST", RECORDS_PATH, payload={"records": chunk})
        if r.ok:
            body = r.body if isinstance(r.body, dict) else {}
            rep.skipped += int(body.get("skipped") or 0)
            rep.sent += int(body.get("processed", len(chunk)) or 0)
        elif r.retryable or r.status == 429:
            rep.retry_later, rep.error = True, f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
            break
        else:
            rep.rejected += len(records) - i if r.status in (403, 404) else len(chunk)
            rep.error = failure_note(r, f"HTTP {r.status}")
            if r.status in (403, 404):
                rep.refused = True
                break
    return rep
