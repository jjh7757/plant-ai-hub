"""허브로 보내기(IF-AI-21)와 앵커 가져오기(IF-AI-23). 연동 서명 v2, 계정 `backup-to-hub`.
키 저장은 운영 수집기와 같다: 인증키 원문은 디스크에 없고 서명 키만 PLANTBACKUP_ENC_KEY로 암호화해 둔다."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from plant_common.integration.client import IfClient, failure_note
from plant_common.integration.signing import derive_sign_key, key_hash, key_hint
from plant_common.security import Cipher

from .config import Config
from .store import enqueue_report, move

REPORT_PATH = "/if/v1/hub/ops/backup-runs"
ANCHOR_PATH = "/if/v1/hub/audit/anchors"


class KeyMissing(Exception):
    pass


def store_key(cfg: Config, raw: str, base_url: str | None) -> str:
    """`ifkey input`: 허브가 발급한 인증키(원문)에서 서명 키를 만들어 암호화해 둔다. 원문은 저장하지 않는다."""
    if not cfg.enc_key:
        raise KeyMissing("PLANTBACKUP_ENC_KEY가 없습니다(Fernet 키를 환경 변수로 넣으십시오).")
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
                         f"`plantbackup ifkey input {cfg.account}`로 넣으십시오.")
    if not cfg.enc_key:
        raise KeyMissing("PLANTBACKUP_ENC_KEY가 없습니다.")
    rec = json.loads(cfg.key_path.read_text(encoding="utf-8"))
    sign_key = Cipher(cfg.enc_key).decrypt(rec["key_enc"].encode("ascii"))
    return IfClient(base_url=rec.get("base_url") or cfg.hub_url, account_id=cfg.account, sign_key=sign_key)


@dataclass
class SendReport:
    sent: int = 0
    skipped: int = 0
    dead: int = 0
    retry_later: bool = False
    error: str | None = None
    notes: list[str] = field(default_factory=list)


def send_outbox(cfg: Config, client: IfClient | None = None) -> SendReport:
    """대기열을 오래된 순으로 보낸다. 200번대는 `sent/`로, 업무 거절(4xx)은 `dead/`로 옮기고, 5xx·연결 오류는 남기고 멈춘다."""
    rep = SendReport()
    files = sorted(cfg.outbox_dir.glob("*.json")) if cfg.outbox_dir.exists() else []
    if not files:
        return rep
    client = client or load_client(cfg)
    for p in files:
        payload = json.loads(p.read_text(encoding="utf-8"))
        r = client.request("POST", REPORT_PATH, payload=payload)
        if r.ok:
            body = r.body if isinstance(r.body, dict) else {}
            rep.skipped += 1 if body.get("skipped") else 0
            rep.sent += 0 if body.get("skipped") else 1
            move(p, cfg.sent_dir)
        elif r.retryable:
            rep.retry_later, rep.error = True, f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
            break
        else:
            rep.dead += 1
            rep.error = failure_note(r, f"HTTP {r.status}") + " " + (r.text or "")[:200]
            move(p, cfg.data_dir / "dead")
    return rep


def report(cfg: Config, payload: dict, *, send: bool = True, client: IfClient | None = None) -> SendReport:
    """대기열에 두고 바로 보낸다. 키가 없거나 허브가 안 받으면 대기열에 남는다(예외를 내지 않는다)."""
    enqueue_report(cfg, payload)
    if not send:
        return SendReport(notes=["대기열에만 두었습니다."])
    try:
        return send_outbox(cfg, client)
    except KeyMissing as e:
        return SendReport(retry_later=True, error=str(e))
