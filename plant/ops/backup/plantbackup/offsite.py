"""오프사이트 사본(S3). 코드와 설정만 있고 기본은 `--dry-run`이다: 무엇을 어느 키로 어떤 보존 헤더와 보낼지 보여 줄 뿐 전송하지 않는다.

- 백업 역할은 `s3:PutObject`와 `kms:GenerateDataKey`만 가진다(AI 03 3.3절). 그래서 이 모듈은 `put_object`만 부른다(목록·삭제·덮어쓰기 없음).
  객체 키가 이미 있으면 새 버전이 되고(버전 관리), 같은 내용(해시가 같은)은 `state`에 올려 둔 것으로 보고 다시 보내지 않는다.
- 객체 잠금 헤더: `ObjectLockMode`(시연 GOVERNANCE, 운영 설계 COMPLIANCE)와 `ObjectLockRetainUntilDate`(백업 35일, 앵커 5년).
- 체크섬(`ChecksumAlgorithm = SHA256`)과 KMS 암호화(`aws:kms`)를 함께 보낸다.
- 엔드포인트는 `PLANTBACKUP_S3_ENDPOINT_URL`(S3 인터페이스 엔드포인트 DNS). 자격 증명은 boto3 기본 체인(IAM Roles Anywhere의 단기 자격 증명)이고 이 코드와 설정에 두지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from .config import Config
from .store import load_state, save_state
from .util import now, sha256_file


@dataclass
class Item:
    path: Path
    key: str
    bucket: str
    retain_days: int
    sha256: str
    size: int


def plan(cfg: Config) -> list[Item]:
    """보낼 것: 백업 저장소의 .bak·목록·첨부 사본(백업 버킷)과 앵커 보관 파일(앵커 버킷). 이미 보낸 같은 해시는 뺀다."""
    state = load_state(cfg).get("offsite", {})
    items: list[Item] = []
    roots = [(cfg.store, cfg.s3_bucket, cfg.s3_retain_days, "")] + [(cfg.files_dir, cfg.s3_bucket, cfg.s3_retain_days, "files/")]
    for root, bucket, days, pre in roots:
        if root.exists():
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    items.append(_item(cfg, p, pre + p.relative_to(root).as_posix(), bucket, days))
    if cfg.anchor_path.exists():
        items.append(_item(cfg, cfg.anchor_path, "anchors/anchors.jsonl", cfg.s3_anchor_bucket, cfg.s3_anchor_retain_days))
    return [i for i in items if state.get(f"{i.bucket}/{i.key}") != i.sha256]


def _item(cfg: Config, p: Path, rel: str, bucket: str, days: int) -> Item:
    return Item(p, cfg.s3_prefix + rel if bucket == cfg.s3_bucket else rel, bucket, days, sha256_file(p), p.stat().st_size)


def put_args(cfg: Config, it: Item) -> dict[str, Any]:
    until = now() + timedelta(days=it.retain_days)
    a: dict[str, Any] = {"Bucket": it.bucket, "Key": it.key, "ChecksumAlgorithm": "SHA256",
                         "ObjectLockMode": cfg.s3_lock_mode, "ObjectLockRetainUntilDate": until,
                         "Metadata": {"sha256": it.sha256}}
    if cfg.s3_kms_key_id:
        a.update(ServerSideEncryption="aws:kms", SSEKMSKeyId=cfg.s3_kms_key_id)
    return a


def run(cfg: Config, *, upload: bool = False, client=None) -> dict:
    """`upload=False`(기본)는 계획만 낸다. 반환: {planned, uploaded, dry_run, items:[…]}."""
    items = plan(cfg)
    summary = {"dry_run": not upload, "planned": len(items), "uploaded": 0, "bytes": sum(i.size for i in items),
               "items": [f"s3://{i.bucket or '(버킷 미설정)'}/{i.key} ({i.size}B, 보존 {i.retain_days}일, {cfg.s3_lock_mode})" for i in items]}
    if not upload:
        return summary
    if not cfg.s3_bucket or (cfg.anchor_path.exists() and not cfg.s3_anchor_bucket):
        raise ValueError("PLANTBACKUP_S3_BUCKET(앵커가 있으면 S3_ANCHOR_BUCKET도)을 설정해야 업로드합니다.")
    if client is None:
        import boto3  # `uv sync --extra offsite`

        kw = {"endpoint_url": cfg.s3_endpoint_url} if cfg.s3_endpoint_url else {}
        client = boto3.client("s3", **kw)
    state = load_state(cfg)
    sent = state.setdefault("offsite", {})
    for it in items:
        with open(it.path, "rb") as f:
            client.put_object(Body=f, **put_args(cfg, it))
        sent[f"{it.bucket}/{it.key}"] = it.sha256
        summary["uploaded"] += 1
    save_state(cfg, state)
    return summary
