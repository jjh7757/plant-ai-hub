# plant/ops — 운영 도구

AI 계층 설계 `docs/설계/50-AI/02` 4.4절(운영 수집기), `03` 1.2절(흐름)·5.2절(`monitor_op`)·6.2절(메일 중계)의 구현이다.
백업·복구 시험·감사 앵커 수거(`plantbackup`)는 3절(AI 03 5절, 1차 순서 6)이다.

```
plant/ops/
  collector/   운영 수집기 plantcollect (독립 Python 패키지, uv)
  backup/      백업 서버 도구 plantbackup (독립 Python 패키지, uv)
  mail/        메일 중계용 자체 서명 인증서 생성(make_cert.py). certs/는 저장소에서 무시된다
```

## 1. 운영 수집기 `plantcollect`

점검 열한 가지를 돌려 **상태가 바뀔 때만** 허브 IF-AI-22(`POST /if/v1/hub/ops/alerts`)로 보낸다. 서명은 연동 서명 v2, 계정은 `ops-to-hub`이고 공용 `plant_common`의 `IfClient`를 그대로 쓴다.

| 점검 | 주기 | 출처 | 내용과 판정 |
|---|---|---|---|
| 서비스 | 5분 | 서버점검 | 시스템 `/health`(ERP·MES·그룹웨어·허브는 `/api/v1/health`, PMS는 `/api/v1/pms/health`)와 메일 중계 SMTP(EHLO). **2회 연속** 응답이 없으면 상. 같은 목록에 DB까지 묻는 `…/health/db`(웹은 살아도 DB가 실패하면 503)를 다른 이름(`erp-db` 등)으로 넣을 수 있다(AI 25 2.3절) |
| 서버 `host` | 5분 | 서버점검 | 서버마다 도는 exporter(`node_exporter`·`windows_exporter`)의 `/metrics`. 응답 없음 2회 연속 상, CPU 5분 평균 90% 이상이 3회 이어지면 중, 쓸 수 있는 메모리 10% 미만 중·5% 미만 상. `PLANTCOLLECT_HOSTS`를 정해야 돈다 |
| 디스크 | 1시간 | 서버점검 | 여유율 10% 미만 상, 20% 미만 중 |
| SQL Server | 1시간 | 서버점검 | 로그인 `monitor_op`. 연결 불가 상, DB 로그 사용률 80% 이상 중, 마지막 로그 백업 1시간 초과 중(복구 모델 FULL이고 전체 백업이 있는 DB만). 마지막 전체·로그 백업 시각과 파일 크기는 숫자로 요약에 싣는다 |
| 메일 중계 | 15분 | 메일중계 | 보냄·지연·반송 건수, 큐 길이, 반송 주소 상위. 반송률 20% 이상 상(시도 5건 이상일 때), 큐 50건 이상 중 |
| 방화벽 `fw` | 15분 | 방화벽 | 차단 기록. 사내에서 포트 탐색 상, 밖에서 탐색·같은 곳으로 반복 차단·출발지 위조 중 |
| 메일 인증 `mailauth` | 15분 | 메일보안 | 수신 검사 기록. 사칭 거절 하(10통 이상 중), 우리 메일의 SPF·DKIM 실패 중, DMARC까지 실패 상 |
| 원격 접속 `remote` | 15분 | VPN | 게이트웨이 로그와 접속 이력. 실패 반복 중, 실패 뒤 성공 상, 업무 시간 밖 접속 하 |
| 자료 반출 `dlp` | 15분(읽는 창은 최근 1시간) | DLP | 메일 검사기의 판정 기록. 보내는 사람마다 통제기술 차단 1통·차단과 보류 3통 이상·차단 뒤 우회 의심은 상, 차단과 보류 1~2통은 중. 허용된 것도 파일 20개·50MB 이상이면 상. 판정 기록을 못 읽음(2회 연속)·검사 오류 줄은 상 |
| 메일 왕복 `mailprobe` | 보내기 15분(`PLANTCOLLECT_MAIL_PROBE_EVERY_SEC`), 찾기는 매 주기 | 메일중계 | `PLANTCOLLECT_MAIL_PROBE`(`smtp=주소:포트,to=받는주소,api=메일함 API 주소`, AI 25 2.4절). 제목에 고유 표식(`[plantcollect-probe] <임의 값>`)을 넣은 시험 메일을 보내 메일함(지금은 mailpit만: `/api/v1/search`로 찾고 `/api/v1/messages` DELETE로 지움)에서 찾는다. 보내는 주기에는 보내고 바로 돌아오고, 다음 주기들에서 한 번씩(5초 제한) 찾는다. 보낸 지 60초가 지나도 못 찾으면 못 닿음이다. 닿은 메일은 바로 지운다. 못 닿으면 `mail:probe` 상(2회 연속), 보내기 실패는 `mail:probe:send` 상(2회 연속). 받는 주소·내용은 경보에 싣지 않고 `metrics`에는 걸린 초만 싣는다. 보내기와 찾기를 나눠 수집기의 주기를 붙잡지 않는다. 수집기가 다시 시작되면 남은 표식을 이어서 찾고, 1시간 넘은 표식은 판정 없이 지운다 |
| 인증서 `cert` | 6시간 | 서버점검 | `PLANTCOLLECT_CERTS`의 TLS 인증서 만료(AI 24 3절). 대상은 PEM 파일 경로 또는 `tls://주소:포트[@SNI]`(검증 없이 상대가 내민 인증서를 받는다). 점검 ID `cert:<이름>:days`: 남은 날수 30일 이하 중, 7일 이하·이미 지남 상. 읽지 못함 2회 연속 중(`cert:<이름>:read`). 숫자(남은 날수·만료 시각·발급자와 주체의 CN)만 싣고 인증서 본문은 싣지 않는다. 날짜만 보고 사슬·폐기·이름 일치는 보지 않는다. 설정이 틀리면 시작 때 멈춘다 |

포트 탐색 경보의 숫자에는 탐색한 출발지 수 `scanner_count`와 첫 출발지가 노린 포트 `ports`(상위 10)가 있다. 경보 조사 에이전트가 침해와 점검 도구를 가르는 데 쓴다(AI 02 9절).

방화벽·메일 인증·원격 접속은 망 실습 환경(`plant/netlab`)의 기록을 읽는다. 컨테이너 이름을 정해야 돌고(기본은 꺼짐), 설정은 `netlab`의 `gen.py`가 `.generated/collector.env`로 만든다. 기준과 이유는 AI 05 5절이다.

**자료 반출(`dlp`)** 은 `PLANTCOLLECT_DLP_CONTAINER`(메일 검사기 `plant/netlab/dlp`)의 표준 출력에서 판정 JSON 줄(AI 07 3절)을 읽는다. 기준은 AI 07 4절이다. 다른 점검과 다른 점:
- **창은 늘 최근 1시간**이다(읽은 곳부터가 아니다). 그래서 읽기 커서도 하루 요약 합계도 없다. 조건이 사라지면 그 점검은 정상으로 돌아가 복구 알림이 가고, 상태 파일에서도 지운다.
- 점검 ID는 `dlp:send:<계정 또는 주소>`·`dlp:volume:<…>`·`dlp:scanner`. 묶는 단위는 정책의 계정 목록에 있는 `sender`, 없으면 보낸 컴퓨터 주소다(보낸 사람 칸은 상대가 적는 값이다). 경보에는 `user`(계정, 알 때만)와 `asset`(보낸 컴퓨터 이름, `PLANTCOLLECT_FW_HOSTS`의 주소=이름)를 싣는다. 점검은 한 번에 40개까지 만든다.
- **"차단 뒤 우회"** 는 판정 줄만으로 알 수 있는 범위에서 정했다. 같은 묶음에서 첫 차단보다 뒤에 (1) `보류`(위장·검사불가)가 나왔거나 (2) 차단된 메일과 같은 문서 번호의 `허용`이 **승인 없이** 나갔을 때다. 승인이 있으면 받는 곳을 바로잡아 다시 보낸 것(주소 오타)이라 우회가 아니다. 파일 이름이나 크기가 비슷하다는 것만으로는 보지 않는다(내용 비교는 검사기의 일이다).
- 검사 오류 줄은 판정 줄이 아닌 줄 중 `error`·`fatal`·`traceback`·`exception`·`오류` 같은 낱말이 든 줄이다(계약에 오류 줄 모양이 없어 이렇게 읽는다). 읽지 못한 판정 줄은 오류로 보지 않고 숫자(`unreadable`)로만 남긴다.
- 파일 이름과 받는 도메인은 바깥 사람이 정할 수 있는 글이라 **제목에는 넣지 않고** 내용에만 링크·메일 주소·`www.`를 떼고 짧게 넣는다.

서버 점검은 `PLANTCOLLECT_HOSTS=docker01=http://127.0.0.1:9110/metrics,dc01=http://<주소>:9182/metrics`처럼 정한다. `plant/docker-compose.yml`의 `node-exporter`가 9110에 뜬다. **컨테이너가 아니라 Docker가 도는 Linux(이 PC에서는 WSL2 VM)의 값**이고, Windows 호스트의 값이 아니다. exporter에는 로그인이 없으므로 수집기에서만 닿게 막는다(AI 03 1.2절).

**Windows 서비스 상태(AI 25 3절).** `PLANTCOLLECT_HOST_SERVICES=서버이름=서비스|서비스,…`로 정한 서버는 같은 응답의 `windows_service_state`도 읽는다. 서버 이름은 `PLANTCOLLECT_HOSTS`에 있어야 한다. 점검 ID `host:<서버>:svc:<서비스>`: 실행 중이면 정상, 멈췄으면 상(2회 연속), 지표에 그 서비스가 없으면 중(이름이나 exporter의 `service` 수집 항목 확인). Linux 서버(node_exporter)에 걸면 중 한 건(`host:<서버>:svcs`). 서비스 이름은 대소문자를 가리지 않는다. 기본은 빈 값이고 시연 서버에는 AD가 없어 넣지 않는다. 경보는 수집기 길(R1)로 허브 메일이 나가고, Prometheus 규칙 `AD서비스멈춤`은 화면 전용으로 그대로 둔다.

AD 실습(`plant/adlab`, DC01 10.90.40.21)에 연결하는 예는 아래다. windows_exporter는 `service` 수집이 켜져 있고(`adlab/tools/provision.py`) 9182에서 듣는다. **수집기가 닿을 수 있는 대역을 확인한다.** DC01의 Windows 방화벽은 `10.90.60.0/24`(감시망)와 `10.90.40.20`에서 온 9182만 받고, 망 방화벽도 `10.90.60.0/24 → 10.90.40.21:9182`(F17)만 연다. 수집기를 그 밖(업무망·개발 PC)에서 돌리면 응답 없음 2회 연속 상이 난다. 로컬 KVM 실습에서는 호스트에 `127.0.0.1:9182`로 열려 있다.

```powershell
$env:PLANTCOLLECT_HOSTS = "dc01=http://10.90.40.21:9182/metrics"   # 개발 PC에서 호스트로 열린 것을 쓰면 http://127.0.0.1:9182/metrics
$env:PLANTCOLLECT_HOST_SERVICES = "dc01=NTDS|DNS|Kdc|Netlogon|W32Time"
uv run --env-file ops.local.env plantcollect once --only host --dry-run
```

- CPU 값 확인(2026-12-13): 같은 30초 동안 `/proc/stat`을 따로 읽어 비교했다. 쉴 때 5.2% 대 5.0%, 8코어에 부하를 줬을 때 72.9% 대 72.6%.
- 첫 점검에는 CPU가 없다. 지난번과의 차이로 계산하기 때문이다. 재부팅했거나 15분 넘게 쉰 뒤에도 한 번 건너뛴다.

```powershell
uv run --env-file ops.local.env --env-file ../../netlab/.generated/collector.env plantcollect once --only fw,mailauth,remote --dry-run
```

- **바뀔 때만 보낸다.** 점검 대상마다 지난 단계(정상·하·중·상)를 상태 파일에 두고, 달라질 때 한 건 보낸다. 정상으로 돌아오면 심각도 `정보`의 "(복구)" 한 건이다. 같은 상태가 이어지면 보내지 않는다.
- **매일 07:00 요약.** 출처마다 한 건(`서버점검`·`메일중계`, 켰으면 `방화벽`·`메일보안`·`VPN`), 심각도 `정보`, 출처 사건 ID `summary|날짜`. 07:00 이후 처음 도는 주기에 보내고, 하루 한 번이다.
- **출처 사건 ID** = `점검ID|새단계|시각(초)`. 보냄이 실패하면(5xx·연결 오류) 같은 사건을 대기열에 두고 같은 ID로 다시 보내므로 허브가 중복을 건너뛴다. 4xx(업무 거절)는 `dead`로 옮기고 다음 건으로 간다.
- **지금 상태는 따로 보낸다(IF-AI-24, `POST /if/v1/hub/ops/status`).** 5분마다, 바뀌면 바로. 허브의 모니터링 화면(H14)이 쓴다. 허브가 예전 판이라 거절해도 경보는 그대로 간다. 받음 계정의 허용 인터페이스에 24가 있어야 하므로 이미 만든 허브는 `hub reset`을 해야 한다.
- 한 번 실패해 아직 알리지 않은 점검(2회 연속 규칙)은 정상을 **마지막으로 확인한 시각**을 그대로 보낸다. 한 번도 확인하지 못한 대상은 보고하지 않는다.
- 상태 파일 `collector/data/state.json`과 암호화한 키는 저장소에서 무시된다.
- **시연 날짜.** `PLANTCOLLECT_DEMO_TODAY`(백업 도구의 `PLANTBACKUP_DEMO_TODAY`와 같은 규칙)를 주면 보내는 사건의 시각·요약 날짜·"…이후" 시각만 그날로 옮긴다. 점검 주기와 메일 중계 읽기 창은 실제 시계를 쓴다(중계 기록이 실제 시각이다). 첫 메일 창은 "지금 − 15분"이라 바로 앞 실행의 메일도 센다. 시연(`plant/tools/live_ai_demo.py`)은 실행마다 새 `PLANTCOLLECT_DATA_DIR`에 상태 파일을 미리 두고 `mail_cursor`를 그 실행의 시작 시각으로 적어 이 실행의 메일만 센다.

### 기록 보내기(IF-AI-25)

경보와 따로, 경보 조사 에이전트가 나중에 조건을 걸어 찾아볼 **원본에 가까운 기록**을 허브 `POST /if/v1/hub/ops/records`로 보낸다(AI 06 2절). 코드는 `plantcollect/records.py`. 아래 설정이 하나도 없으면 아무것도 하지 않는다(경보만 보내는 예전 동작 그대로).

| 종류 | 원본 | 묶음·상한 |
|---|---|---|
| 통신 | 방화벽 `drops.log`·`spoof.log`(`PLANTCOLLECT_FW_CONTAINER`) | 같은 (분, 출발지, 목적지, 포트) 한 줄, values `count`. 파일마다 300줄 |
| 로그인 | 원격 접속 성공(DB 이력, 계정 포함)·실패(로그, 계정은 보내지 않는다) | 같은 분·주소의 실패 한 줄(`count`). 각 300줄 |
| 로그 | `PLANTCOLLECT_REC_CONTAINERS`의 `docker logs --timestamps`, `PLANTCOLLECT_REC_FILES`의 로그 파일 | 곳마다 오류·경고 150줄 + 그 밖 최근 50줄. 파일은 읽은 위치를 상태에 두고 처음엔 끝 64KB. 시각을 못 읽으면 읽은 시각 |
| 변경 | `PLANTCOLLECT_REC_CONFIGS`의 설정 파일에서 추가·삭제된 줄, 컨테이너 시작·중지(`docker inspect`의 StartedAt·FinishedAt·ExitCode) | 파일마다 40줄. 설정 파일은 첫 실행에 기준만 저장 |
| 프로세스 | `docker top <컨테이너> -eo pid,user,etimes,pcpu,args`(Docker Desktop Windows에서 확인함) | 주기마다 한 묶음(같은 `at`), 컨테이너마다 200줄 |
| 반출 | 메일 검사기(`PLANTCOLLECT_DLP_CONTAINER`)의 판정 JSON 줄 | 메일 한 통·받는 도메인마다 한 줄(`source_id`는 메일 id와 받는 도메인). 한 번에 300줄, 넘으면 차단·보류를 먼저 남긴다. 호스트 `relay`·서비스 `mail`, 계정(`sender`, 알 때만)·처리(허용·차단·보류), 글에 첨부 이름·걸린 규칙·문서·승인 |
| 용량 | SQL Server 로그 상태·열린 트랜잭션(`PLANTCOLLECT_MSSQL_HOST`와 `_PASSWORD`가 있으면), 폴더 크기(`PLANTCOLLECT_FOLDERS=이름=디스크라벨:경로\|패턴\|보관일`, 여러 개면 `;`) | 서비스 `db-log`·`db-tran`·`folder`. 바뀔 때나 10분마다만 보낸다. 로그를 비우지 못하는 이유(`wait`)는 SQL Server 값(`wait_raw`)을 그대로 쓰지 않고 직접 판정한다. SQL 문장은 읽지 않는다. 코드 `plantcollect/capacity.py`, 설계 `docs/설계/50-AI/11-용량-부족.md` |

- **먼저 보낸다.** 1분마다, 그리고 새 사건이 생긴 주기에는 바로 모아 **경보보다 먼저** 500건씩 보낸다(조사가 시작될 때 그 무렵의 기록이 허브에 있어야 한다). `once --only`로 점검을 고르면 `records`를 넣어야 돈다.
- **상한을 넘으면** 잘랐다는 `로그` 한 줄(서비스 `plantcollect`)을 더한다. 포트 탐색으로 줄이 폭증해도 한 번에 보내는 양이 정해져 있다.
- **비밀값은 가린다.** `text`에서 `password=…`·`--token …`·`PASS: …`·`Authorization: Bearer …`·`XXX_PASSWORD=…` 꼴을 `***`로, `http(s)://`는 떼고, 1,000자로 자른다. 허브의 글 칸 규칙에 맞지 않는 값은 `_`로 바꾸거나 그 칸을 뺀다(한 줄 때문에 묶음 전체가 422가 되지 않게). 설정 파일은 비밀값이 든 것을 넣지 않는다 — 비교하려고 상태 파일에 줄(가린 것)을 둔다.
- **실패해도 다시 보낼 수 있다.** 허브가 받은 뒤에만 읽은 위치(커서)를 옮기고, 같은 기록은 `source_id`(내용 해시)로 허브가 건너뛴다. 오래 끊겨도 6시간 전부터만 읽는다. 허브가 예전 판이라 거절(403·404)하면 경보와 상태 보고는 그대로 가고 기록만 10분 쉰다. 기록을 모으다 죽어도 기존 점검은 돈다.
- `PLANTCOLLECT_DEMO_TODAY`가 있으면 기록의 `at`도 같은 날로 옮긴다.
- 보기: `plantcollect records --dry-run [--head N] [--kind 통신]`(건수와 앞 몇 줄), `once --dry-run`에도 기록 건수가 나온다. 실습망 값은 `gen.py`가 `.generated/collector.env`에 만든다(업무 컨테이너 전부, 비밀 아닌 설정 파일 넷).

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
uv run --env-file ops.local.env plantcollect once [--only services,host,disk,sql,mail,fw,mailauth,remote,records] [--summary]
uv run --env-file ops.local.env plantcollect records --dry-run   # 기록(IF-AI-25)만 모아 건수와 앞 몇 줄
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
- 발신 도메인은 `ALLOWED_SENDER_DOMAINS`(기본 `garampower.example`, 환경 변수 `MAIL_SENDER_DOMAINS`로 바꿈). SPF·DKIM·DMARC는 이 중계에는 2차다(실습 환경 `plant/netlab`에서만 적용·검증했다).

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

## 3. 백업과 복구 시험 `plantbackup` (AI 03 5절)

`plant/ops/backup/`. 백업 서버가 운영 SQL Server에 암호화 백업을 내리고, 대기 볼륨에서 **읽기 전용으로 가져와** 백업 저장소에 두고, 별도 SQL Server(복구 시험 인스턴스)에서 복원해 본 뒤 결과를 허브 IF-AI-21로 보낸다. 감사 앵커는 IF-AI-23으로 가져와 추가 전용 파일에 쌓는다.

**잠금과 종료 코드.** 저장소를 바꾸는 명령(`full`·`diff`·`log`·`files`·`restore-test`·`anchors`·`prune`·`report`·`offsite`)은 `<DATA_DIR>/.run.lock`(fcntl.flock)을 잡고 한 번에 하나씩 돈다. 기다리는 상한은 `PLANTBACKUP_LOCK_WAIT_SEC`(기본 1800초). 종료 코드: `0` 성공(백업은 됐고 허브 보고만 실패해 대기열에 남아도 0, 출력에 "대기열에 남김"), `1` 백업·시험 자체 실패, `75` 잠금 시간 초과. `prune`은 백업 저장소와 함께 `PLANTBACKUP_STAGING_DIR`(대기 폴더)의 `<대상>_*.bak` 중 `--days`보다 오래된 것도 지운다. Windows에서는 잠금이 없다(개발용).

### 3.1 구성

| 구성요소 | 내용 |
|---|---|
| 운영 `plant-mssql` | 데이터 볼륨 `mssql-data`와 **백업 대기 볼륨 `mssql-backup`**(`/var/opt/mssql/backup`)을 따로 둔다. 다섯 DB는 복구 모델 FULL |
| 복구 시험 `plant-mssql-rt` | 별도 SQL Server(`127.0.0.1:1434`), 자기 볼륨 `mssql-rt-data`, `mssql-backup`을 **읽기 전용(`:ro`) 마운트**(읽기 전용 공유의 대용) |
| 로그인 `backup_op`(운영) | 각 DB `db_backupoperator`**만**. `dbcreator`·`db_datareader` 없음. 목록의 행 수를 위해 메타데이터 보기(VIEW DEFINITION·VIEW DATABASE STATE)만 더했다. master의 인증서 `plant_backup_cert`에 VIEW DEFINITION |
| 로그인 `restore_rt`(복구 시험) | 그 인스턴스 안에서만 sysadmin(아래 3.6 "설계와 다른 점"). 운영 인스턴스에는 없는 로그인 |
| 인증서 `plant_backup_cert` | 운영 master에 만들어 .bak을 AES_256으로 암호화한다. 개인키는 내보내 봉인 보관, 복구 시험 인스턴스에는 들여와 쓴다 |
| 백업 저장소 | `plant/ops/backup/data/store/`(저장소에서 무시). 운영에서는 백업 서버의 별도 디스크 |
| 앵커 보관 | `data/anchors/anchors.jsonl`(추가 전용, 줄마다 앞 줄 해시로 잇는다) |

```powershell
cd plant
docker compose up -d                       # 운영 + 복구 시험 + 메일(처음에 mssql-init·mssql-rt-init이 로그인·인증서를 만든다)
# 이미 만든 볼륨에 백업 로그인·인증서만 더할 때: docker compose run --rm mssql-init ; docker compose run --rm mssql-rt-init
cd ops/backup
uv sync
# 환경 파일 backup.local.env(저장소에서 무시): PLANTBACKUP_ENC_KEY(Fernet 키), PLANTBACKUP_MSSQL_PASSWORD(=BACKUP_OP_DB_PASSWORD),
#   PLANTBACKUP_RT_PASSWORD(=RESTORE_RT_DB_PASSWORD), PLANTBACKUP_ATTACH(erp=경로,…). 나머지는 plantbackup/config.py 머리말 표. 비밀번호는 화면에 내지 않는다.
$E = "--env-file", "../../.env", "--env-file", "backup.local.env"
uv run @E plantbackup cert-export          # 한 번: 운영 인증서·개인키를 certs/로(3.3절 봉인 보관). 컨테이너 안 파일은 지운다
uv run @E plantbackup cert-import          # 한 번(또는 복구 시험 ⓪이 알아서): 복구 시험 인스턴스에 들여오고 restore_rt에 권한
cd ../../..; python plant/tools/pair_systems.py --env-file <허브 환경 파일> --only backup-to-hub   # (--backup-env-file backup.local.env, --hub-port 8500) 허브 reset 뒤
cd plant/ops/backup
uv run @E plantbackup full | diff | log [--only erp,hub] [--no-report]
uv run @E plantbackup files [--only erp]
uv run @E plantbackup restore-test [--only hub]
uv run @E plantbackup anchors [--report] [--from-start]
uv run @E plantbackup report               # 허브가 안 받아 대기열에 남은 보고를 다시 보낸다
uv run @E plantbackup offsite              # 기본 --dry-run. 실제 전송은 --upload(설정과 자격 증명이 있을 때만)
uv run @E plantbackup status ; uv run @E plantbackup prune --days 14
uv run pytest
```

### 3.2 무엇을 어떻게 하나

- **백업(`full`·`diff`·`log`)**: `BACKUP DATABASE/LOG … WITH CHECKSUM, COMPRESSION, ENCRYPTION (AES_256, SERVER CERTIFICATE = plant_backup_cert)`를 대기 볼륨에 쓰게 하고, 백업 서버가 읽기 전용으로 가져와(`PLANTBACKUP_STAGING_DIR`가 있으면 그 공유 경로에서 복사, 없으면 `docker cp`) SHA-256·크기·표별 행 수를 **목록(manifest)** 에 적는다(`data/store/mssql/manifests/`, 목록 해시는 `manifest_hash`로 보고). 실패한 백업은 저장소에 남기지 않고 보고만 한다.
- **첨부(`files`)**: 첨부 폴더를 읽어 SHA-256 목록을 만들고, 지난 목록과 해시·크기가 같은 파일은 다시 복사하지 않는다.
- **복구 시험(`restore-test`)**: 설계 5.3절 ⓪~⑧. ⓪ 인증서 확인(없으면 봉인 사본에서 들여온다) → ① 사본 해시 확인 후 `RESTORE VERIFYONLY … WITH CHECKSUM`과 헤더(`aes_256`) 확인 → ② `{db}_rt`로 전체+차등+로그 복원(로그는 LSN으로 이미 포함된 것을 거른다) → ③ `DBCC CHECKDB` → ④ 행 수 대조(허용: 표별 `max(5행, 1%)`, 차이는 결과에 적는다) → ⑤ 첨부 표본 20개 해시 대조와 DB 첨부 행이 가리키는 파일 존재(`sy_attach_file.file_hash`, `dv_file_ver.sha256`) → ⑥ 허브만: 감사 사슬을 다시 계산하고 보관한 앵커와 대조(백업 이후의 앵커는 "어긋남"이 아니라 "백업 이후") → ⑦ `{db}_rt` 삭제, ②~⑦의 시간이 `rto_sec` → ⑧ 보고(`kind=복구시험`). 하나라도 실패면 종료 코드 1이다.
- **앵커(`anchors`)**: IF-AI-23(`after_seq`)로 쪽 단위 수거, 이미 쌓은 순번은 건너뛰고 같은 순번에 다른 해시가 오면 "어긋남"으로 알린다(보관본은 그대로). 하루 한 번(또는 `--report`) 목록 전체를 IF-AI-21 `kind=앵커`로 보고한다(허브는 가장 최근 보고 하나를 사본으로 쓴다). 어긋남·보관 파일 훼손이 있으면 목록을 보내지 않고 `실패`로 알린다.
- **보고(`report`)**: 모든 명령이 끝에 IF-AI-21을 부르고, 보내지 못한 것은 `data/outbox/`에 남긴다. 실행 ID가 같아 다시 보내도 허브가 건너뛴다. 연동 서명 v2, 계정 `backup-to-hub`, 키 저장은 수집기와 같다(인증키 원문은 저장하지 않고 서명 키만 `PLANTBACKUP_ENC_KEY`로 암호화).
- **엔진 `sqlite`**(`PLANTBACKUP_ENGINE=sqlite`, `PLANTBACKUP_SQLITE=erp=경로,…`): 개발·점검(`*_live.db`)용 같은 절차. SQLite 백업 API, `PRAGMA integrity_check`, 행 수, 첨부 표본, 허브 감사 사슬 + 앵커. **차이**: 전체 사본뿐(차등·로그·시점 복구 없음), 암호화 없음(`encrypted` = 안함), `RESTORE VERIFYONLY` 대신 사본 해시 확인.
- **오프사이트(`offsite`)**: `put_object`만 쓴다(백업 역할은 `PutObject`·`GenerateDataKey`만, 지우기·덮어쓰기 없음). `ObjectLockMode`(시연 GOVERNANCE)와 `ObjectLockRetainUntilDate`(백업 35일, 앵커 5년), `ChecksumAlgorithm=SHA256`, KMS 암호화를 헤더로 보낸다. 엔드포인트는 `PLANTBACKUP_S3_ENDPOINT_URL`(S3 인터페이스 엔드포인트 DNS). 같은 해시는 다시 보내지 않는다. **기본은 `--dry-run`이고 이번에는 한 번도 보내지 않았다.**

### 3.3 키·인증서 봉인 보관 절차

백업은 인증서 없이는 풀 수 없고, 연동 키·감사 본문은 `*_ENC_KEY` 없이는 열 수 없다(AI 03 5.1절·7절 #8).

1. 인증서 발급·교체 때 `plantbackup cert-export`로 `plant_backup_cert.cer`와 개인키 `plant_backup_cert.pvk`를 만든다(운영 컨테이너 안의 파일은 지워진다). 개인키 암호는 `BACKUP_CERT_KEY_PASSWORD`.
2. **파일과 암호를 따로 봉인한다.** (가) 인증서·개인키 파일(.cer·.pvk), (나) 개인키 암호, (다) 시스템별 `*_ENC_KEY`·`*_SECRET_KEY`와 허브 `HUB_ENC_KEY`·`HUB_EXEC_ENC_KEY`를 각각 봉투 둘 이상으로 나눠 **서로 다른 두 사람**이 보관한다(한 사람이 파일과 암호를 함께 갖지 않는다). 백업 저장소·오프사이트와 같은 곳에 두지 않는다(오프라인 매체, 금고).
3. 보관 뒤 `certs/`의 사본은 지운다(작업용이다). 복구 시험 ⓪이 "봉인 사본에서 들여오기"를 정기적으로 시험한다: 시험 때 보관자가 파일을 내주고, `cert-import`가 성공해야 한다.
4. 교체: 인증서는 1년마다 새로 만든다(AI 03 8절). 새 인증서로 바꿔도 **옛 인증서는 그 인증서로 만든 백업의 보관 기간(오프사이트 35일) 동안 봉인 보관**한다. 교체를 하면 옛 사본의 보관 기록(날짜·보관자)을 남긴다.
5. 인증서 만료일을 넘겨도 복원은 된다(만료 인증서로 새 백업을 만들 수 없을 뿐). 개인키를 잃으면 그 인증서로 만든 백업은 영영 풀 수 없다.

### 3.4 예약(AI 03 5.1절 주기)

백업 서버의 예약 작업이 부른다. `uv run --directory <경로>/plant/ops/backup --env-file … plantbackup …`.

| 작업 | 주기 | 명령 |
|---|---|---|
| 전체 | 매일 01:30 | `plantbackup full` |
| 첨부 | 매일 02:00 | `plantbackup files` |
| 차등 | 매일 13:30 | `plantbackup diff` |
| 로그 | 30분마다 | `plantbackup log` |
| 앵커 수거 | 매시 5분 | `plantbackup anchors` (하루 한 번 목록 보고는 자동) |
| 복구 시험 | 매주 일요일 03:00 | `plantbackup restore-test` |
| 오프사이트 | 매일 04:00 | `plantbackup offsite --upload` |
| 정리 | 매일 05:00 | `plantbackup prune --days 14` |

```powershell
# Windows 작업 스케줄러(예: 전체 백업 매일 01:30)
$a = New-ScheduledTaskAction -Execute "uv" -Argument "run --directory C:\plant\ops\backup --env-file C:\plant\ops\backup\backup.local.env plantbackup full"
Register-ScheduledTask -TaskName "plantbackup-full" -Action $a -Trigger (New-ScheduledTaskTrigger -Daily -At 01:30) -User "SYSTEM"
# 로그 백업은 -Once -At 00:00 -RepetitionInterval (New-TimeSpan -Minutes 30), 복구 시험은 -Weekly -DaysOfWeek Sunday -At 03:00
```

```cron
# cron(백업 서버가 리눅스일 때). PLANTBACKUP_*는 /etc/plantbackup.env에서 읽는다
30 1 * * *   cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup full
0  2 * * *   cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup files
30 13 * * *  cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup diff
*/30 * * * * cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup log
5  * * * *   cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup anchors
0  3 * * 0   cd /opt/plant/ops/backup && uv run --env-file /etc/plantbackup.env plantbackup restore-test
```

운영 서버의 **대기 볼륨 정리**(2일 지난 .bak)는 운영 쪽 작업이다(백업 서버는 읽기 전용이라 지울 수 없다): `find /var/opt/mssql/backup -name '*.bak' -mtime +2 -delete`. 로그 백업은 전체 백업이 한 번 있어야 시작되고, 전체 백업 사이에 차등이 없으면 복원 사슬은 전체 + 로그다. 수집기(`plantcollect`)는 로그 백업이 1시간 넘게 없으면 `중`으로 알린다.

### 3.5 분기 재해 복구 리허설(사람이 한다, 분기마다)

1차는 절차 문서만 있다(실행은 미룸). 목표 RTO 4시간, RPO 30분.

1. 빈 서버(또는 새 컨테이너 쌍)에 SQL Server 2022를 설치한다. 운영 데이터 볼륨과 백업 저장소는 **쓰지 않는다**(재해로 잃었다고 가정).
2. 오프사이트 버킷에서 최근 전체·차등·로그와 첨부 사본, 앵커 버킷의 `anchors.jsonl`을 내려받는다(조회 권한이 있는 복구 담당자 자격으로. 백업 역할에는 읽기가 없다).
3. 봉인 보관자 두 사람이 인증서·개인키·암호·`*_ENC_KEY`를 꺼낸다. 새 서버 master에 마스터 키를 만들고 `CREATE CERTIFICATE … FROM FILE … WITH PRIVATE KEY`로 인증서를 들여온다(`cert-import` 참고).
4. 다섯 DB를 전체 → 차등 → 로그(NORECOVERY 사슬) → RECOVERY로 복원한다(`restore-test` ②와 같은 순서). 로그인(`*_app`·`hub_*`)과 권한을 `plant/db/init.sql`·`hub reset` 권한 단계로 맞춘다.
5. 첨부 폴더를 사본에서 되돌리고 목록의 SHA-256로 확인한다. 환경 변수에 봉인했던 키를 넣고 다섯 시스템을 띄운다.
6. 확인: 각 시스템 로그인, 연동(`/health`와 IF 시험 한 건), 허브 `hub audit verify`(앵커 사본과 사슬 일치), 아침 점검 한 번.
7. 걸린 시간(복원 시작~로그인 가능)을 RTO 실측으로 적고, 막힌 곳을 이 문서에 고친다. 리허설 기록(날짜, 담당, 시간, 문제)을 남긴다.

### 3.6 설계와 다르게 한 것

- `restore_rt`를 복구 시험 인스턴스 안에서 **sysadmin**으로 했다(설계 5.2절은 dbcreator + 인증서). 복원한 DB의 소유자 SID가 백업 원본(sa)으로 남아 dbcreator 로그인은 복원한 DB에 들어가지 못해(`Failed to open the explicitly specified database`, 확인함) CHECKDB·행 수 대조를 할 수 없었다. 운영 인스턴스에는 이 로그인이 없다.
- `backup_op`에 메타데이터 읽기(VIEW DEFINITION·VIEW DATABASE STATE)를 더했다. 목록에 표별 행 수를 적으려면 필요하고, 데이터는 읽지 못한다(SELECT 거부 확인).
- 대기 볼륨에서 가져오는 길은 `docker cp`(복구 시험 컨테이너의 읽기 전용 마운트)다. 운영은 읽기 전용 공유(`PLANTBACKUP_STAGING_DIR`).
- 복구 시험 ④의 기준 행 수는 사슬의 **마지막 백업이 적은 값**이다(전체 백업 시점 값이 아니다. 로그 적용분 차이를 줄이려는 것).

### 3.7 실측(개인 PC, SQL Server 컨테이너 두 대)

| 날짜 | 표 수(erp/pms/mes/gw/hub) | 행 수 차이 | 무결성 검사 | DB마다 걸린 시간 |
|---|---|---|---|---|
| 2026-12-12 | 216/108/175/85/37 = 621 | 허용 범위 안(통과) | 통과 | 2~4초 |
| 2026-12-16 | 216/108/175/85/43 = 627 | 0 | 통과 | 2초 |

전체 + 차등 + 로그 + 첨부 백업 뒤 `restore-test`. 행 수는 사슬의 마지막 백업이 적은 값과 복원본을 맞춘 것이다. 12-16은 허브 없이 돌려(`--no-report`) 감사 앵커 대조는 하지 않았다. 실행 기록은 `backup/data_rt20261216/실행기록.txt`(저장소에서 무시).

## 4. 남은 것

- 백업: 첨부 폴더·대기 볼륨의 디스크 점검 경로(`PLANTCOLLECT_DISKS`)는 배치가 정해지면 넣는다. ~~허브가 mssql일 때 앵커 보고는 허브의 실제 앵커 수거와 이어서 확인한다(3절).~~ SQL Server 허브에서 수거·보고·`hub audit verify` 사본 대조까지 확인했다(`plant/docs/실연동-점검.md` 4.9절). 시연 날짜로 떠 있는 허브에 보고할 때는 `PLANTBACKUP_DEMO_TODAY`를 허브와 같은 날로 준다.
- **운영 모드 기동 거부**(AI 03 7절 #3·#4): `*_ENV=prod`에서 `LogMailer`·개발 키로 뜨면 기동을 거부하는 것은 네 시스템 코드 수정이 필요해 이번에 하지 않았다.
- 에이전트 `/health`: 아침 점검(9510)과 헬프데스크(9520)가 생겼다. `PLANTCOLLECT_SERVICES`에 `http://127.0.0.1:9510/health`와 `http://127.0.0.1:9520/health`를 더한다.
- 시연 서버(`plant/showcase`)는 위 항목 가운데 서버 CPU·메모리(`PLANTCOLLECT_HOSTS`), 에이전트 `/health` 셋(`PLANTCOLLECT_SERVICES`), PMS·MES·그룹웨어 로그 파일(`PLANTCOLLECT_REC_FILES`)을 compose에서 켠다(AI 23 1절, `plant/showcase/README.md`). 기본값은 그대로다. 개발 PC에서는 exporter·에이전트가 늘 떠 있지 않아 켜면 거짓 경보가 난다.
- 디스크: 데이터 볼륨·백업 대기 볼륨·백업 저장소의 실제 경로(`PLANTCOLLECT_DISKS`)는 배치가 정해지면 넣는다. 지금은 수집기의 작업 드라이브 하나다.
- 메일 판정에서 "반송 주소 상위"는 `metrics.top_bounced`로 가고, 지연 건수는 큐 길이로만 판정한다.
- 서비스 점검의 응답 확인은 HTTP 200뿐이다(내용 검사 없음).
