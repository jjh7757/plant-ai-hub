"""설정: 환경 변수(접두 `PLANTBACKUP_`). 비밀값은 환경 변수로만 받고 로그·화면에 내지 않는다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `PLANTBACKUP_ENGINE` | `mssql` | `mssql`(SQL Server 컨테이너 둘) 또는 `sqlite`(개발 PC·점검의 `*_live.db`) |
| `PLANTBACKUP_DATA_DIR` | `./data` | 백업 저장소·앵커 보관·상태·대기열·암호화한 키. 저장소에서 무시된다 |
| `PLANTBACKUP_TARGETS` | `erp,pms,mes,gw,hub` | 대상 DB(시스템) |
| `PLANTBACKUP_ENC_KEY` | (필수: 허브로 보낼 때) | 허브가 준 인증키(서명 키)를 디스크에 암호화해 두는 Fernet 키 |
| `PLANTBACKUP_HUB_URL`·`_ACCOUNT` | `http://127.0.0.1:8500`·`backup-to-hub` | 허브와 연동 계정 |
| `PLANTBACKUP_MSSQL_HOST`·`_PORT`·`_USER`·`_PASSWORD` | `127.0.0.1`·`1433`·`backup_op`·(필수) | 운영 인스턴스 백업 로그인(각 DB db_backupoperator만) |
| `PLANTBACKUP_RT_HOST`·`_PORT`·`_USER`·`_PASSWORD` | `127.0.0.1`·`1434`·`restore_rt`·(필수) | 복구 시험 인스턴스의 복원 로그인(dbcreator) |
| `PLANTBACKUP_RT_CONTAINER` | `plant-mssql-rt` | 복구 시험 컨테이너. 대기 볼륨의 읽기 전용 마운트에서 .bak을 가져오는 길이기도 하다 |
| `PLANTBACKUP_STAGING_DIR` | (빔) | 백업 대기 볼륨을 읽기 전용 공유로 연 경로. 있으면 그 경로에서 복사하고, 없으면 `docker cp`로 컨테이너의 마운트에서 가져온다 |
| `PLANTBACKUP_STAGING_PATH` | `/var/opt/mssql/backup` | SQL Server 쪽에서 본 대기 볼륨 경로 |
| `PLANTBACKUP_RT_SHARE_DIR`·`_RT_SHARE_PATH` | (빔)·`/var/opt/mssql/rtin` | 복구 시험 인스턴스와 나눠 쓰는 작업 폴더(백업 서버 쪽 경로·복구 시험 인스턴스 쪽 경로). 있으면 복구 시험 사본을 `docker cp` 대신 이 폴더로 옮긴다(시연 서버 `plant/showcase`처럼 `docker` 명령이 없는 곳) |
| `PLANTBACKUP_ATTACH` | (빔) | `erp=경로,pms=경로,…` 첨부 폴더(읽기 전용 공유) |
| `PLANTBACKUP_SQLITE` | (빔) | sqlite 엔진: `erp=경로,…` DB 파일 |
| `PLANTBACKUP_CERT_DIR` | `./certs` | 백업 인증서·개인키 파일(봉인 사본 작업용). 저장소에서 무시된다 |
| `PLANTBACKUP_LOCK_WAIT_SEC` | `1800` | 저장소를 바꾸는 명령이 `<DATA_DIR>/.run.lock`을 기다리는 상한(초). 넘으면 종료 코드 75 |
| `PLANTBACKUP_ROW_TOLERANCE` | `0.01` | 행 수 대조 허용 비율(로그 적용분 차이). 최소 5행은 허용 |
| `PLANTBACKUP_DEMO_TODAY` | (빔) | 시연 날짜(`2026-12-18`, 또는 `2026-12-19@2026-12-16`=시연 날짜@실제 기준일로 하루마다 넘어감). 보고 시각의 날짜만 옮긴다(`util.now`). 허브가 시연 날짜로 떠 있을 때 백업·복구 시험 시각을 허브의 "지금"과 맞춘다 |
| `PLANTBACKUP_S3_BUCKET`·`_S3_ENDPOINT_URL`·`_S3_PREFIX`·`_S3_KMS_KEY_ID`·`_S3_RETAIN_DAYS` | (빔)·(빔)·`backup/`·(빔)·`35` | 오프사이트(3.4절). 업로드는 `--upload`를 줘야 한다 |
| `PLANTBACKUP_S3_ANCHOR_BUCKET`·`_S3_ANCHOR_RETAIN_DAYS`·`_S3_LOCK_MODE` | (빔)·`1825`·`GOVERNANCE` | 앵커 버킷(5년), 객체 잠금 모드(시연 GOVERNANCE, 운영 설계 COMPLIANCE) |
| `MSSQL_SA_PASSWORD`·`MSSQL_RT_SA_PASSWORD`·`BACKUP_CERT_KEY_PASSWORD` | | `cert-export`·`cert-import`(관리 작업)만 읽는다. 일상 명령은 쓰지 않는다 |
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_TARGETS = ("erp", "pms", "mes", "gw", "hub")


def _pairs(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.split(","):
        k, sep, v = part.strip().partition("=")
        if sep and k.strip():
            out[k.strip()] = v.strip()
    return out


@dataclass
class Config:
    engine: str = "mssql"
    data_dir: Path = Path("data")
    targets: tuple[str, ...] = DEFAULT_TARGETS
    enc_key: str = ""
    hub_url: str = "http://127.0.0.1:8500"
    account: str = "backup-to-hub"
    mssql_host: str = "127.0.0.1"
    mssql_port: int = 1433
    mssql_user: str = "backup_op"
    mssql_password: str = ""
    rt_host: str = "127.0.0.1"
    rt_port: int = 1434
    rt_user: str = "restore_rt"
    rt_password: str = ""
    rt_container: str = "plant-mssql-rt"
    staging_dir: str = ""
    staging_path: str = "/var/opt/mssql/backup"
    rt_share_dir: str = ""
    rt_share_path: str = "/var/opt/mssql/rtin"
    attach: dict[str, str] = field(default_factory=dict)
    sqlite: dict[str, str] = field(default_factory=dict)
    cert_dir: Path = Path("certs")
    row_tolerance: float = 0.01
    attach_link_strict: bool = True
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_prefix: str = "backup/"
    s3_kms_key_id: str = ""
    s3_retain_days: int = 35
    s3_anchor_bucket: str = ""
    s3_anchor_retain_days: int = 1825
    s3_lock_mode: str = "GOVERNANCE"
    cert_name: str = "plant_backup_cert"

    # ---- 경로 ----
    @property
    def store(self) -> Path:
        """백업 저장소(백업 서버 쪽). 엔진별로 나눈다."""
        return self.data_dir / "store" / self.engine

    def target_dir(self, target: str) -> Path:
        return self.store / target

    @property
    def manifest_dir(self) -> Path:
        return self.store / "manifests"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "store" / "files"

    @property
    def anchor_path(self) -> Path:
        return self.data_dir / "anchors" / "anchors.jsonl"

    @property
    def outbox_dir(self) -> Path:
        return self.data_dir / "outbox"

    @property
    def sent_dir(self) -> Path:
        return self.data_dir / "sent"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "ifkeys" / f"{self.account}.json"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        e = os.environ if env is None else env
        g = lambda k, d="": e.get("PLANTBACKUP_" + k, d)  # noqa: E731
        targets = tuple(x.strip() for x in g("TARGETS", ",".join(DEFAULT_TARGETS)).split(",") if x.strip())
        return cls(
            engine=g("ENGINE", "mssql"), data_dir=Path(g("DATA_DIR", "data")), targets=targets, enc_key=g("ENC_KEY"),
            hub_url=g("HUB_URL", "http://127.0.0.1:8500").rstrip("/"), account=g("ACCOUNT", "backup-to-hub"),
            mssql_host=g("MSSQL_HOST", "127.0.0.1"), mssql_port=int(g("MSSQL_PORT", "1433")),
            mssql_user=g("MSSQL_USER", "backup_op"), mssql_password=g("MSSQL_PASSWORD"),
            rt_host=g("RT_HOST", "127.0.0.1"), rt_port=int(g("RT_PORT", "1434")), rt_user=g("RT_USER", "restore_rt"),
            rt_password=g("RT_PASSWORD"), rt_container=g("RT_CONTAINER", "plant-mssql-rt"),
            staging_dir=g("STAGING_DIR"), staging_path=g("STAGING_PATH", "/var/opt/mssql/backup").rstrip("/"),
            rt_share_dir=g("RT_SHARE_DIR"), rt_share_path=g("RT_SHARE_PATH", "/var/opt/mssql/rtin").rstrip("/"),
            attach=_pairs(g("ATTACH")), sqlite=_pairs(g("SQLITE")), cert_dir=Path(g("CERT_DIR", "certs")),
            row_tolerance=float(g("ROW_TOLERANCE", "0.01")), attach_link_strict=g("ATTACH_LINK_STRICT", "1") != "0",
            s3_bucket=g("S3_BUCKET"), s3_endpoint_url=g("S3_ENDPOINT_URL"), s3_prefix=g("S3_PREFIX", "backup/"),
            s3_kms_key_id=g("S3_KMS_KEY_ID"), s3_retain_days=int(g("S3_RETAIN_DAYS", "35")), s3_anchor_bucket=g("S3_ANCHOR_BUCKET"),
            s3_anchor_retain_days=int(g("S3_ANCHOR_RETAIN_DAYS", "1825")), s3_lock_mode=g("S3_LOCK_MODE", "GOVERNANCE"))
