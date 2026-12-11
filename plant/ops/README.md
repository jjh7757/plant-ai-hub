# plant/ops — 운영 도구

AI 계층 설계 `docs/설계/50-AI/02` 4.4절(운영 수집기), `03` 1.2절(흐름)·5.2절(`monitor_op`)·6.2절(메일 중계)의 구현이다.
백업·복구 시험(`plantbackup`)과 감사 앵커 수거는 아직 없다(AI 1차 순서 4의 나머지).

```
plant/ops/
  collector/   운영 수집기 plantcollect (독립 Python 패키지, uv)
  mail/        메일 중계용 자체 서명 인증서 생성(make_cert.py). certs/는 저장소에서 무시된다
```

## 1. 운영 수집기 `plantcollect`

점검 네 가지를 돌려 **상태가 바뀔 때만** 허브 IF-AI-22(`POST /if/v1/hub/ops/alerts`)로 보낸다. 서명은 연동 서명 v2, 계정은 `ops-to-hub`이고 공용 `plant_common`의 `IfClient`를 그대로 쓴다.

| 점검 | 주기 | 출처 | 내용과 판정 |
|---|---|---|---|
| 서비스 | 5분 | 서버점검 | 시스템 `/health`(ERP·MES·그룹웨어·허브는 `/api/v1/health`, PMS는 `/api/v1/pms/health`)와 메일 중계 SMTP(EHLO). **2회 연속** 응답이 없으면 상 |
| 디스크 | 1시간 | 서버점검 | 여유율 10% 미만 상, 20% 미만 중 |
| SQL Server | 1시간 | 서버점검 | 로그인 `monitor_op`. 연결 불가 상, DB 로그 사용률 80% 이상 중, 마지막 로그 백업 1시간 초과 중(복구 모델 FULL이고 전체 백업이 있는 DB만). 마지막 전체·로그 백업 시각과 파일 크기는 숫자로 요약에 싣는다 |
| 메일 중계 | 15분 | 메일중계 | 보냄·지연·반송 건수, 큐 길이, 반송 주소 상위. 반송률 20% 이상 상(시도 5건 이상일 때), 큐 50건 이상 중 |

- **바뀔 때만 보낸다.** 점검 대상마다 지난 단계(정상·하·중·상)를 상태 파일에 두고, 달라질 때 한 건 보낸다. 정상으로 돌아오면 심각도 `정보`의 "(복구)" 한 건이다. 같은 상태가 이어지면 보내지 않는다.
- **매일 07:00 요약.** 출처마다 한 건(`서버점검` 요약, `메일중계` 요약), 심각도 `정보`, 출처 사건 ID `summary|날짜`. 07:00 이후 처음 도는 주기에 보내고, 하루 한 번이다.
- **출처 사건 ID** = `점검ID|새단계|시각(초)`. 보냄이 실패하면(5xx·연결 오류) 같은 사건을 대기열에 두고 같은 ID로 다시 보내므로 허브가 중복을 건너뛴다. 4xx(업무 거절)는 `dead`로 옮기고 다음 건으로 간다.
- 상태 파일 `collector/data/state.json`과 암호화한 키는 저장소에서 무시된다.

### 설치와 실행

```powershell
cd plant/ops/collector
uv sync
# 환경 파일(저장소에서 무시되는 ops.local.env): 값은 화면에 내지 않는다
#   PLANTCOLLECT_ENC_KEY=<Fernet 키>          인증키(서명 키)를 디스크에 암호화하는 키
#   PLANTCOLLECT_MSSQL_PASSWORD=<monitor_op>  plant/.env의 MONITOR_OP_DB_PASSWORD와 같은 값
#   (그 밖의 변수는 plantcollect/config.py 머리말 표)
# 인증키 짝짓기: 허브에서 발급해 수집기에 넣는다(키 원문은 화면·파일·명령 인자에 나가지 않는다)
cd ../..; python plant/tools/pair_systems.py --env-file live.env --only ops-to-hub   # (--ops-env-file ops.local.env, --hub-port 8500)
cd plant/ops/collector
uv run --env-file ops.local.env plantcollect once --dry-run   # 사건만 보여 준다
uv run --env-file ops.local.env plantcollect once [--only services,disk,sql,mail] [--summary]
uv run --env-file ops.local.env plantcollect run              # 주기대로 계속
uv run --env-file ops.local.env plantcollect status
uv run pytest
```

`pair_systems.py`의 `ops-to-hub`는 허브가 `hub reset`된 뒤에 한다(받음 계정이 seed로 생긴다). 수동으로는
`hub ifkey issue ops-to-hub`의 표준 출력을 환경 변수 `PLANT_IF_KEY`로 받아 `plantcollect ifkey input ops-to-hub --base-url http://127.0.0.1:8500`.

### SQL 로그인 `monitor_op`

`plant/db/init.sql`이 만든다: `VIEW SERVER STATE`와 `msdb.dbo.backupset` SELECT만. 앱 DB에는 사용자로 넣지 않아 데이터를 읽지 못하고 `BACKUP`도 못 한다(확인함).
로그 사용률·파일 크기는 `sys.dm_os_performance_counters`로 읽는다(앱 DB에 사용자가 없으면 `sys.master_files`·`DBCC SQLPERF`에 그 DB가 안 보인다).
비밀번호는 `plant/.env`의 `MONITOR_OP_DB_PASSWORD`. 이미 만든 볼륨에는 `cd plant; docker compose run --rm mssql-init`.
(msdb의 `backupmediafamily` 등 `public`에 원래 열린 보기는 읽을 수 있다.)

## 2. 사내 메일 중계(AI 03 6.2절)

`plant/docker-compose.yml`의 컨테이너 둘이다.

| 컨테이너 | 이미지 | 역할 | 호스트 포트 |
|---|---|---|---|
| `plant-mail-relay` | `boky/postfix` | 메일 중계. 다섯 시스템이 보내는 유일한 SMTP | `127.0.0.1:2525` |
| `plant-mail-system` | `axllent/mailpit` | 회사 메일 시스템 대역. 웹 메일함 | `http://127.0.0.1:8025` |

- 중계는 `plant-mail` 망(172.28.10.0/24)에서만 받는다(`mynetworks`). 밖에서 오면 `Client host rejected`(루프백에서 시험해 확인). 수신지는 `reject_unauth_destination`이라 open relay가 아니다.
- **한계**: Docker Desktop은 호스트에서 게시된 포트로 오는 연결의 출발지를 망 게이트웨이(172.28.10.1)로 바꿔서, 이 PC에서는 "호스트의 어떤 프로세스든 받음"이 된다. 포트를 `127.0.0.1`에만 연 것이 그 대응이다. 운영에서는 중계가 사내 대역 IP로 직접 받는다.
- 중계 → 메일함은 **STARTTLS 필수**(`smtp_tls_security_level = encrypt`, 메일함은 `MP_SMTP_REQUIRE_STARTTLS`). 인증서는 자체 서명이라 검증은 하지 않는다(`encrypt`는 암호화만 요구). 운영은 사내 CA 인증서와 `verify`로 바꾼다.
- 발신 도메인은 `ALLOWED_SENDER_DOMAINS`(기본 `garampower.example`, 환경 변수 `MAIL_SENDER_DOMAINS`로 바꿈). SPF·DKIM·DMARC는 2차다.

```powershell
cd plant
uv run --directory ops/collector python ../mail/make_cert.py     # 한 번: ops/mail/certs/ 에 인증서
docker compose up -d mail-relay mail-system                      # (SQL Server까지 같이면 docker compose up -d)
# 확인: 메일 한 통을 중계로 보내고(스크립트는 파일로), 메일함에 들어왔는지 본다
curl http://127.0.0.1:8025/api/v1/messages                       # 또는 브라우저로 http://127.0.0.1:8025
docker logs plant-mail-relay | Select-String "status=sent"       # status=sent (250 ...) 한 줄
```

### 수집기가 중계 기록을 읽는 법

컨테이너 로그를 `docker logs --since <지난 읽기 끝> --until <지금> plant-mail-relay`로 읽고(창이 겹치거나 빠지지 않는다), 큐 길이는 `docker exec plant-mail-relay postqueue -p`로 읽는다.
그래서 수집기를 도는 곳에 `docker` 명령이 있어야 한다. 읽지 못하면 2회 연속 뒤에 `중`(메일 중계 기록을 읽지 못함)으로 알리고, 못 읽은 창은 다음에 다시 읽는다.
운영에서 중계가 다른 서버에 있으면 로그를 파일로 남겨 읽는 구현으로 바꾼다(`checks/mail.py`의 `log_reader`·`queue_reader`만 갈아 끼우면 된다).

### 다섯 시스템이 중계로 보내게 하기

- **PMS·MES·그룹웨어**: 시스템 설정 화면의 알림·메일 항목(PMS `01.nt.smtp_host`·`smtp_port` 등)에 호스트 `127.0.0.1`, 포트 `2525`, 사용자·비밀번호 없음. 중계가 인증 없이 사내 대역을 받는다.
- **ERP·AI 허브**: 공용 `SmtpMailer`(2026-12-12)를 쓴다. 각 환경 파일에 `ERP_SMTP_HOST=127.0.0.1`·`ERP_SMTP_PORT=2525`(허브는 `HUB_`)를 넣으면 중계로 보내고, 없으면 지금처럼 `mail.log`에 기록한다. 공용 메일러로 중계 → 메일함 도착을 확인했다.

## 3. 남은 것

- **운영 모드 기동 거부**(AI 03 7절 #3·#4): `*_ENV=prod`에서 `LogMailer`·개발 키로 뜨면 기동을 거부하는 것은 네 시스템 코드 수정이 필요해 이번에 하지 않았다.
- 에이전트 둘(9510·9520)의 `/health`: 에이전트가 생기면 `PLANTCOLLECT_SERVICES`에 더한다.
- 디스크: 데이터 볼륨·백업 대기 볼륨·백업 저장소의 실제 경로(`PLANTCOLLECT_DISKS`)는 배치가 정해지면 넣는다. 지금은 수집기의 작업 드라이브 하나다.
- 메일 판정에서 "반송 주소 상위"는 `metrics.top_bounced`로 가고, 지연 건수는 큐 길이로만 판정한다.
- 서비스 점검의 응답 확인은 HTTP 200뿐이다(내용 검사 없음).
