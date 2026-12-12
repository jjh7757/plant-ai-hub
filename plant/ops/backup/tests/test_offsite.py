"""오프사이트: 기본은 계획만, 업로드는 PutObject만(잠금 헤더 포함)."""
import pytest

from plantbackup import files as filesmod
from plantbackup import offsite
from plantbackup import sqlite_engine as eng
from plantbackup import anchors as anc

from .conftest import make_erp
from .test_anchors import A


class FakeS3:
    def __init__(self):
        self.puts = []

    def put_object(self, **kw):
        kw["Body"] = kw["Body"].read()
        self.puts.append(kw)

    def __getattr__(self, name):  # 지우기·목록·다중 파트 등은 부르면 안 된다
        raise AssertionError(f"PutObject 밖의 호출: {name}")


@pytest.fixture
def ready(cfg):
    make_erp(cfg.sqlite["erp"])
    eng.backup(cfg, "erp", "전체")
    filesmod.backup_files(cfg, "erp")
    anc.append(cfg.anchor_path, A)
    cfg.s3_bucket, cfg.s3_anchor_bucket, cfg.s3_kms_key_id = "garam-backup", "garam-anchor", "arn:aws:kms:ap-northeast-2:000000000000:key/test"
    return cfg


def test_default_is_dry_run_and_sends_nothing(ready):
    s = offsite.run(ready, client=FakeS3())  # client가 있어도 upload가 아니면 부르지 않는다
    assert s["dry_run"] and s["planned"] > 5 and s["uploaded"] == 0
    assert any("garam-anchor" in x for x in s["items"]) and any("GOVERNANCE" in x for x in s["items"])


def test_upload_uses_put_object_with_lock_and_skips_same_hash(ready):
    fake = FakeS3()
    s = offsite.run(ready, upload=True, client=fake)
    assert s["uploaded"] == s["planned"] == len(fake.puts)
    p = next(x for x in fake.puts if x["Bucket"] == "garam-anchor")
    assert p["Key"] == "anchors/anchors.jsonl" and p["ObjectLockMode"] == "GOVERNANCE" and p["ChecksumAlgorithm"] == "SHA256"
    assert p["ServerSideEncryption"] == "aws:kms" and p["SSEKMSKeyId"].endswith("key/test")
    b = next(x for x in fake.puts if x["Bucket"] == "garam-backup" and x["Key"].endswith(".bak") is False and x["Key"].endswith(".db"))
    assert b["Key"].startswith("backup/") and (p["ObjectLockRetainUntilDate"] - b["ObjectLockRetainUntilDate"]).days > 1000  # 앵커 5년 > 백업 35일
    again = offsite.run(ready, upload=True, client=FakeS3())
    assert again["planned"] == 0 and again["uploaded"] == 0  # 같은 해시는 다시 보내지 않는다


def test_upload_requires_bucket(cfg):
    make_erp(cfg.sqlite["erp"])
    eng.backup(cfg, "erp", "전체")
    with pytest.raises(ValueError):
        offsite.run(cfg, upload=True, client=FakeS3())
