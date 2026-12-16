"""연동 계정 둘의 서명 키. 조치 서버가 발급하고 허브가 넣는다(`tools/pair_systems.py --respond`). 원문은 저장하지 않는다."""

from __future__ import annotations

import json

from plant_common.integration.signing import derive_sign_key, key_hint, new_auth_key
from plant_common.security import Cipher

from .config import Config

READ, EXEC = "hub-to-ops", "hubx-to-ops"  # 상태 읽기(허브 서버), 조치(허브의 실행기만)
ACCOUNTS = (READ, EXEC)


def _path(cfg: Config):
    return cfg.data_dir / "ifkeys.json"


def _load(cfg: Config) -> dict:
    p = _path(cfg)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def issue(cfg: Config, account: str) -> str:
    if account not in ACCOUNTS:
        raise ValueError(f"모르는 계정: {account} (가능: {', '.join(ACCOUNTS)})")
    if not cfg.enc_key:
        raise ValueError("PLANTRESPOND_ENC_KEY가 없습니다.")
    raw = new_auth_key()
    rows = {**_load(cfg), account: {"key_enc": Cipher(cfg.enc_key).encrypt(derive_sign_key(raw)).decode("ascii"), "hint": key_hint(raw)}}
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    _path(cfg).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return raw


def sign_key(cfg: Config, account: str) -> bytes | None:
    """요청마다 파일에서 읽는다: 다시 발급하면 서버를 다시 띄우지 않아도 된다."""
    row = _load(cfg).get(account)
    return Cipher(cfg.enc_key).decrypt(row["key_enc"].encode("ascii")) if row and cfg.enc_key else None
