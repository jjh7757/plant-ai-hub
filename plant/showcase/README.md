# plant/showcase — 공개 시연 서버(EC2 한 대)

`plant/` 전체(ERP·PMS·MES·그룹웨어·AI 허브, 에이전트 셋(아침 점검·헬프데스크·경보 조사), 승인 실행기, 운영 수집기, 백업 도구, 사내 모델)를
AWS EC2 **한 대**에 올려 자기 도메인으로 연다. 가상 회사 "(가칭) 발전기자재 주식회사"의 가상 자료이고, 누구나 들어오는 서버다.

- **필요할 때만 켠다.** 평소에는 꺼 둔다(Actions `showcase` → `start`·`stop`). 꺼 두면 디스크·IP 값만 나간다(아래 비용).
- **접근 제한 없이 연다.** 안내 화면의 단추로 바로 들어가거나(아래 "바로 로그인"), 각 시스템의 로그인·2단계 인증을 그대로 쓴다. 인증번호는 공개 메일함(`mail.`)에서 본다.
- 배포 경로는 GitHub OIDC → ECR → SSM → EC2(장기 키 없음). `envs/demo`(인터넷 경로 없는 AWS 연동 시연)와는 VPC·상태·권한이 모두 따로다.

## 구조

```
 방문자 ──https──▶ EIP ─▶ 보안그룹(80·443만, 22 없음) ─▶ EC2 t3.xlarge (Ubuntu 24.04, gp3 60GB 암호화, IMDSv2 홉 1)
                                                            │
  ┌─────────────────────────────── docker compose ─────────┴──────────────────────────────────────────┐
  │ caddy (edge 망 + pod 망)  호스트 80·443만. Let's Encrypt 자동 인증서. 하위 도메인 → pod:포트           │
  │   │                                                                                               │
  │   ▼ pod 망(internal: 인터넷 경로 없음)                                                            │
  │ ┌──────────── "파드": 네트워크 이름공간 하나를 나눠 쓰는 컨테이너들(127.0.0.1로 서로 닿는다) ─────────┐ │
  │ │ erp :8100  pms :8200  mes :8300  gw :8400  hub :8500   (화면은 백엔드가 / 에서 준다, 0.0.0.0)     │ │
  │ │ *-worker ×5(연동 대기열 송신·작업)  hub-executor(승인 실행기, 실행 계정 키는 여기만)               │ │
  │ │ ops-morning :9510  helpdesk :9520  incident :9530 (모두 127.0.0.1)  collector(수집기, IF-AI-22)  │ │
  │ │ mssql 127.0.0.1:1433(SQL Server 2022)  mailpit SMTP 127.0.0.1:1025 / 화면 :8025                  │ │
  │ │ llama 127.0.0.1:8600(llama.cpp b13171 CPU, API 키 파일, 시작 때 GGUF sha256 대조)                │ │
  │ │ seeder(재시드 때만)                                                                               │ │
  │ └─────────────────────────────────────────────────────────────────────────────────────────────────┘ │
  │ mssql-rt(복구 시험 인스턴스, 재시드 때만, pod 망에서 mssql-rt:1433)                                   │
  │ model-fetch(egress 망만, 재시드 때 Hugging Face에서 원본 목록·파일)                                   │
  └───────────────────────────────────────────────────────────────────────────────────────────────────────┘
       ▲ SSM(Actions deploy·reseed)        ▲ ECR(이미지 받기)        ▲ S3 모델 버킷(GGUF, 비공개·KMS·버전)
```

- **파드**: 로컬 시연(`plant/tools/live_ai_demo.py`)과 같은 주소(127.0.0.1:8100~8600, 9510·9520·9530)를 그대로 쓰려고 앱·DB·메일함·추론 서버를
  `network_mode: service:pod`로 한 이름공간에 넣었다. 연동 상대 주소, 에이전트 `call_url`, 허브 `[lg.local] base_url`(루프백·사설 숫자 IP만 받는다)이
  바뀌지 않는다. 컨테이너는 따로라 메모리 상한·받는 비밀값이 컨테이너마다 다르다.
- **이미지 둘**: 앱 이미지 하나(다섯 시스템·에이전트·운영 도구·화면 빌드, `Dockerfile`, 약 1.2GB)와 추론 서버 이미지 하나(`llama/Dockerfile`, 약 180MB).
  앱 이미지를 시스템마다 나누지 않은 까닭: 다섯 백엔드가 같은 `plant_common`과 같은 Python 3.13을 쓰고, 시드가 다섯 시스템 CLI를 모두 부르며,
  배포 단위가 "한 커밋"이라 이미지가 하나여야 시드·서버·에이전트가 같은 코드로 돈다. 추론 서버는 C++ 빌드라 바뀌는 때가 달라(b13171 고정) 나눴다.
- **메일 중계(Postfix)는 쓰지 않는다.** 시스템이 메일함(Mailpit)에 바로 보낸다. 중계 기록을 읽는 수집기 점검은 docker 소켓이 필요해 공개 서버에는 두지 않았다
  (`PLANTCOLLECT_MAIL_CONTAINER=""`). 그래서 아침 점검 브리핑의 "메일 중계" 줄은 이 서버에서 나오지 않는다.
- **수집기의 꺼진 점검을 이 서버에서만 켠다**(AI 23 1절. 저장소 기본값 `plantcollect/config.py`는 그대로다).
  - 서버 CPU·메모리: `node-exporter` 서비스(이미지 판 번호 고정, 바깥 포트 없음, 호스트 `/proc`·`/sys`·`/`를 읽기 전용으로 붙임, CPU·메모리 지표만. `/`에 `rslave`를 주지 않는다: 호스트의 `/`가 shared가 아니면(Docker Desktop) 컨테이너가 뜨지 않아 `up` 전체가 실패한다. 빼서 잃는 것은 컨테이너가 뜬 뒤 새로 붙는 마운트가 파일 시스템 지표에 보이지 않는 것인데, 파일 시스템 지표는 끄고 있고 로그 볼륨 여유는 수집기가 볼륨을 직접 재며(`disk:app`), 로그 볼륨의 루프 마운트도 `deploy.sh`가 compose보다 먼저 붙인다)가 파드 망에 붙고, 수집기가 `PLANTCOLLECT_HOSTS=showcase=http://node-exporter:9100/metrics`로 읽는다. 점검 ID는 `host:showcase:*`다.
  - 에이전트 생존: `PLANTCOLLECT_SERVICES`에 아침 점검(9510)·헬프데스크(9520)·경보 조사(9530)의 `/health`를 더했다. 셋 다 조건 없이 늘 뜨는 서비스라 넣었다(RT 판독 서버는 이 서버에 없어 넣지 않았다).
  - 업무 서버 로그: PMS·MES·그룹웨어는 `lab/logrun.py`로 감싸 화면 글을 로그 볼륨의 `pms.log`·`mes.log`·`gw.log`에도 적고(5MB가 넘으면 새로 씀, 못 적어도 서버는 돔), 수집기 `PLANTCOLLECT_REC_FILES`가 ERP의 `erp.log`와 함께 읽는다. 시험은 `showcase/tests/test_logrun.py`다.
  - 인증서 만료(AI 24 3절): `PLANTCOLLECT_CERTS`에 원격 접속 게이트웨이(`remote`, 365일 자체 서명)·메일 `mx`·`partner`(825일)의 인증서 파일 셋을 넣는다. `gear-init`이 켤 때마다 세 `.crt`만 볼륨 `gear-pubcerts`에 복사하고, 수집기가 그 볼륨을 `/run/gear-certs`에 읽기 전용으로 붙인다(열쇠가 든 볼륨은 붙이지 않는다). 장비가 꺼진 서버에서는 값이 비어 점검하지 않는다. 바깥 HTTPS(Caddy, Let's Encrypt 자동 갱신)는 `SHOWCASE_CERT_CADDY`를 사이트 이름으로 정했을 때만 `tls://caddy:443@이름`으로 더한다(기본은 꺼짐).
  - DB까지 보는 생존 확인(AI 25 2.3절): `PLANTCOLLECT_SERVICES`에 `erp-db`·`pms-db`·`mes-db`·`gw-db`·`hub-db`를 더했다(각 시스템의 `/health/db`, PMS는 `/api/v1/pms/health/db`). 웹은 살고 DB만 죽으면 `erp`는 정상, `erp-db`는 상이다. 이 주소들은 시스템 쪽 코드와 같은 배포여야 한다(없는 주소는 404라 상 경보가 난다).
  - 메일 왕복(AI 25 2.4절): `PLANTCOLLECT_MAIL_PROBE=smtp=127.0.0.1:1025,to=monitor-probe@garampower.example,api=http://127.0.0.1:8025`. 수집기가 앱이 쓰는 mailpit SMTP로 시험 메일을 보내 다음 주기들에서 메일함 API로 찾고 지운다(보낸 지 60초가 지나도 없으면 못 닿음). 같은 파드라 닿고, 메일함의 조회·삭제 API에는 인증이 없다(`MP_SEND_API_AUTH_FILE`은 보내기 API만 막는다. 바깥 `mail.<도메인>`의 DELETE는 Caddy가 막지만 파드 안 8025는 Caddy를 거치지 않는다). 중계는 없어 "앱이 쓰는 SMTP → 메일함"까지만 본다. 시험 메일은 15분(`PLANTCOLLECT_MAIL_PROBE_EVERY_SEC` 기본)마다 한 통이고, 수집기의 10초 주기(`PLANTCOLLECT_EVERY_SEC`)는 찾기에만 쓴다. 닿는 즉시 지워진다.
  - 경보 폭주의 공용 기반(AI 25 1.3절): 시연 허브 설정 `[op.storm] depends = { mssql = [웹 다섯, *-db 다섯] }`를 `tools/make_hub_toml.py`가 더한다(`sql:conn` 경보의 asset이 `mssql`이다). 허브 코드와 같은 배포여야 한다.
  - 허브 설정: 이미지 빌드 때 `tools/make_hub_toml.py`가 저장소 `hub.toml`에서 시연용 `hub.showcase.toml`을 만들면서 `[op.watch] remote_accounts = ["ext01"]`(외부 업체 계정의 승인 없는 원격 접속 감시, AI 23 3절)과 `change_hosts = ["erp", "fw", "dns"]`(수집기가 설정 파일을 보는 서버의 승인 없는 변경 감시, AI 24 1절)를 넣는다. 저장소 `hub.toml`의 기본은 둘 다 빈 목록이다. `backup_ignore_dbs`는 비워 둔다: 이 서버의 SQL Server DB는 erp·pms·mes·gw·hub뿐이고 모두 백업 대상이다.
- **llama.cpp**는 공식 저장소 태그 `b13171` 소스 묶음을 받아 sha256을 대조한 뒤 CPU용으로 빌드한다(`GGML_CPU_ALL_VARIANTS`, `GGML_NATIVE=OFF`).
  보안 옵션은 시연 PC의 `.claude/launch.json` `local-llm`과 같다(루프백, `--api-key-file`, `--no-webui --no-slots --offline -np 1`, 생각 기능 끔).
  컨텍스트만 8192로 줄였다(16k면 KV 캐시가 2GB, 32층 × KV 머리 8 × 128 × fp16).

## 하위 도메인

기준 도메인은 변수(`SHOWCASE_DOMAIN`, 예 `plant.ai-agent-develop.cloud`). DNS A 레코드는 `plant`와 `*.plant` 두 개(같은 EIP).

| 주소 | 가는 곳 | 비고 |
|---|---|---|
| `https://<도메인>/` | 안내 화면(`caddy/site/index.html`) | 맨 앞은 조사 체험이다. 문제를 고르면 로그인과 조사 시작까지 한 번에 된다(AI 02 9.9절). 나머지 화면은 "다른 화면 둘러보기"를 펼치면 나오고, 누르면 정해 둔 담당자로 바로 들어가는 단추(아래 "바로 로그인"), 메일함 링크, "가상 회사·공개 서버" 알림 |
| `https://erp.<도메인>/` | ERP :8100 | |
| `https://pms.<도메인>/` | PMS :8200 | 메일 속 링크(`PMS_BASE_URL`)가 이 주소 |
| `https://mes.<도메인>/` | MES :8300 | 현장 단말 `/pop/` |
| `https://gw.<도메인>/` | 그룹웨어 :8400 | ERP가 결재 화면으로 보내는 주소(`GW_BASE_URL`), 바로가기(`GW_ERP_URL` 등) |
| `https://hub.<도메인>/` | AI 허브 :8500 | 설정 링크 메일(`HUB_PUBLIC_URL`) |
| `https://mail.<도메인>/` | 메일함 화면 :8025 | 2단계 인증번호·브리핑 메일. 지우기(DELETE)·보내기 API는 막았다 |

모든 하위 도메인에서 `/if/*`(시스템 사이 연동), `/agent/*`(에이전트 API), `/docs`·`/openapi.json`은 Caddy가 404로 막는다(파드 안에서만 쓴다).
응답에 `X-Robots-Tag: noindex`를 붙인다.

## 바로 로그인

안내 화면의 단추는 `POST {시스템}/…/auth/demo?user=사번&next=경로`를 부른다(`plant_common/web/demo_login.py`). 사번·비밀번호·인증번호를 입력하지 않고 그 담당자의 세션이 열린다.

- **기본은 꺼져 있다.** `docker-compose.yml`의 `ERP_DEMO_LOGIN`·`PMS_DEMO_LOGIN`·`MES_DEMO_LOGIN`·`GW_DEMO_LOGIN`·`HUB_DEMO_LOGIN`에 적힌 사번만 된다. 설정이 없는 서버에는 이 주소가 없다.
- 사번(숫자)만 적을 수 있어 `admin`·`hubadmin`은 넣을 수 없다. 넣으면 앱이 뜨지 않는다.
- 건너뛰는 것은 비밀번호와 로그인 2단계 인증뿐이다. 잠긴 계정은 열리지 않고, 허브에서 승인할 때 묻는 인증번호도 그대로다. 허브 감사 기록에는 "시연 바로 로그인"으로 남는다.
- ERP와 MES는 첫 화면이 비어 있어 자료가 보이는 화면을 바로 연다(ERP 프로젝트구매발주품목조회, MES 작업반공정진행). 화면 주소 `/#/s/화면ID?조건=값`에 적은 값으로 조회조건을 채우고 바로 조회한다. `SHOWCASE_DAY`를 바꾸면 ERP 단추의 발주일 범위도 맞춘다.
- 비밀번호와 메일함이 이미 공개된 서버라 두었다. 실제 자료가 있는 서버에서는 켜지 않는다.

## 메모리 배분(t3.xlarge 16GB)

| 컨테이너 | 상한 | 로컬 실측(시드 뒤 평상시, `docker stats`) | 비고 |
|---|---|---|---|
| mssql | 2560MB | 1.58GB | `MSSQL_MEMORY_LIMIT_MB=2048` |
| llama | 5.5GB(2026-12-17, 6GB에서 낮춤) | 1.7GB(쉴 때) · 시드 중 1.9GB | GGUF 3.7GB는 mmap이라 쓰는 만큼만 잡힌다. KV 8k. CPU 4(`LLAMA_CPUS`, 서버 3). **프롬프트 캐시 `--cache-ram 256`(`LLM_CACHE_RAM`)·컨텍스트 체크포인트 `--ctx-checkpoints 4`(`LLM_CTX_CHECKPOINTS`)**: 이 판의 기본(8192MiB·32)은 지난 질문의 상태를 메모리에 쌓아 오래 돌수록 스왑과 모델 다시 읽기로 느려졌다. 줄인 뒤 질문 30번 동안 anon 1.4GiB로 늘지 않았고 스왑 0, 상한 도달 0(2026-12-17 로컬, 아래 "추론 서버 메모리 실측") |
| erp · mes | 각 512MB | 123MB · 147MB | |
| pms · gw | 각 384MB | 93MB · 83MB | |
| hub | 640MB | 69MB | |
| *-worker ×5 | 각 256MB | 62~129MB | mes-worker가 가장 크다 |
| hub-executor · ops-morning · helpdesk · incident | 각 192MB | 61 · 58 · 58 · 58MB(incident는 2026-12-15 로컬 실측) | |
| collector · mailpit · caddy | 각 128MB | 52 · 17 · 14MB | |
| pod | 32MB | 2MB | |
| respond · lab-relay | 256MB · 48MB | 85MB · 16MB | 조사 화면의 조치를 받는 서버와 파드로 가는 소켓 길(2026-12-16 로컬 실측) |
| 장비 `gear-*` 26개(프로필 `gear`) | 합 약 2.5GB: remote 384 · desktop 320 · relay 320 · dlp 256 · rspamd 256 · mx 192 · guac-db 160 · guacd 128 · pc 96 · 그 밖 64 이하, 이름공간(-net·ns) 각 8MB | 0.9GB(쉴 때) · 최고 1.07GB(일곱 문제를 도는 동안, 2026-12-17 로컬) | 조사 체험의 장비(`gear/compose.yaml`). tmpfs도 상한에 든다 |
| **평상시 합계** | **상한 약 15.8GB**(장비 2.5GB 포함. llama 6GB였다면 16.3GB) | 장비 없이 약 4.4GB(incident 더하기 전) | 빠듯하다. 상한은 모두 동시에 차지 않는 값이고 스왑 4GB가 있다 |
| 재시드 때 더해지는 것 | mssql-rt 2GB, seeder 4GB | mssql-rt 0.76GB, seeder 0.6GB(안에서 다섯 서버·에이전트를 띄운 때) | 그동안 상시 앱 15개(상한 약 4.5GB)와 장비(약 2.5GB)는 멈춘다 → 상한 합 약 14.8GB |

## 추론 서버 메모리 실측(2026-12-17 로컬)

서로 다른 질문(프롬프트 886토큰) 30번을 차례로 보냈다. 같은 컨테이너 cgroup의 값이다.

| | 기본(캐시 8192MiB, 체크포인트 32) | 캐시 256MiB, 체크포인트 4 |
|---|---|---|
| 앞 3번 → 30번 뒤 anon | 1.3GiB → 2.9GiB(계속 늘어 상한 6GB로 다가감) | 1.37GiB → 1.38GiB(늘지 않음) |
| 스왑 | 0 → 1.5GiB(늘어나는 중) | 0 |
| 상한에 닿은 횟수 | 0 → 11,567 | 0 |
| 한 번 걸린 시간 | 18.3초 → 19.4초 | 15.5~22초(차이 없음) |

- 오래 돌린 기본 설정은 anon 3.6GiB·스왑 4.1GiB(스왑 모두 참)·상한 도달 124만 번·모델 다시 읽기 4천만이었고 조사 한 건이 10분 넘게 걸렸다. 줄인 뒤 조사(dblog 57초, disklog 80초, erpconf 61초)가 다시 1분 안팎으로 끝났다.
- 한 조사 안에서 같은 앞부분을 다시 쓰는 빠르기는 그대로다(앞 820토큰을 슬롯의 KV에서 재사용, 두 번째 호출부터 1.6~2.6초. 줄이기 전과 같다).
- 필요한 메모리: anon 약 1.4GiB + 모델 파일 페이지 3.6GiB = 약 5.0GiB(cgroup 최고 5.18GB). 모델 파일이 상주하지 못하면 다시 읽느라 느려지므로 상한은 5.5GB가 아래 한계다. 지금 6GB는 여유 약 1GB다.

## 비밀값

| 무엇 | 어디서 만드나 | 어디에 있나 |
|---|---|---|
| SQL 로그인 비밀번호 16개(실습용 DB만 쓰는 lab_op 포함: sa, 시스템 *_app, hub_owner·hub_app·hub_exec, monitor_op, backup_op, 마스터 키, 백업 인증서 키, 복구 시험 sa·restore_rt 등) | 서버, 처음 `deploy` 때 `server/init_secrets.py`(표준 라이브러리 `secrets`) | `/opt/plant-showcase/secrets/showcase.env`(root 0600, 폴더 0700) |
| 시스템 세션 키·Fernet 키(`*_SECRET_KEY`, `*_ENC_KEY`, `HUB_EXEC_ENC_KEY`, `PLANTCOLLECT_ENC_KEY`, `PLANTBACKUP_ENC_KEY`) | 위와 같음 | 위와 같음 |
| 관리자 비밀번호(`admin`·`hubadmin`) | 위와 같음(공개하지 않는다) | 위와 같음 |
| 사내 모델 API 키(`LLM_API_KEY`) | 위와 같음 | 위 파일 → llama 컨테이너는 tmpfs `/run/llm/api-key`로 옮기고 환경 변수를 지운다 |
| 메일함 보내기 API 막기 | 위와 같음(아무도 모르는 비밀번호의 `{SHA}` 해시만) | `secrets/mailpit-send-api.htpasswd` |
| 연동 계정 키 17개(RT 선판독 계정 둘 포함), 에이전트 비밀(앱 키·서명 비밀) | 재시드 때 시드가 각 시스템 CLI로 발급 | 각 시스템 DB(Fernet 암호화), 에이전트 `.env`는 에이전트 볼륨(0700)에만 |

- 저장소·이미지·Actions 기록에는 비밀값이 없다. 이미지 빌드 마지막 단계가 `*.local.env`·`.env`·`*.pvk`·`*.gguf`가 들어 있으면 빌드를 실패시킨다.
- 컨테이너는 필요한 비밀만 받는다(예: 실행 계정 키는 `hub-executor`만, DB 소유자 비밀번호는 `seeder`만). 시드가 쓰는 접속 주소 파일은 seeder의 tmpfs에만 있다.
- 시드 출력은 키·비밀번호·인증번호를 내지 않는다(SSM 출력이 Actions 기록에 남는다). 로컬 확인 때 비밀값 35개가 시드 기록에 없는지 대조했다.
- 남는 점: 비밀값은 compose 환경 변수로 넘기므로 서버의 root는 `docker inspect`로 볼 수 있다(서버에는 SSH가 없고 SSM은 Actions 역할로만 쓴다).

## 시연 날짜

- 시연 시나리오의 "오늘"은 2026-12-19다(준비일 2026-12-18). 시나리오 날짜는 2026-12-19에 한 달 앞당겼다(`plant/tools/rebase_dates.py`, 그 전에는 2027-01-19).
- 상시 앱은 **실제 날짜로 돈다**(날짜를 옮기는 폭 0). 서버의 `/opt/plant-showcase/day.env`(비밀 아님)에 `SHOWCASE_TODAY=<재시드한 날>@<재시드한 날>`(시연 날짜@실제 기준일, 둘이 같아 폭 0)을 쓴다. 재시드가 2026-12-19 뒤에 돌면 시드 자료는 "며칠 전" 자료가 된다. 허브의 아침 점검은 매일 07:30(실제 시각)에 돈다.
- 재시드는 시드가 성공하면 day.env를 새로 쓴다(시드가 실패하면 기존 파일을 그대로 둔다. 없으면 만든다). 그래서 예전 꼴(`2027-01-19@2026-12-16`)의 day.env는 다음 재시드가 덮어쓴다. 배포는 파일이 없을 때만 오늘(KST)로 만든다. compose를 부르는 `server/*.sh`는 `server/dayenv.sh`의 `set_compose`로 이 파일을 함께 넘긴다. day.env가 없으면 compose 기본값 `2026-12-19`가 "뜬 날을 그 날짜로" 옮긴다(로컬 확인용).
- 시드 중 아침 점검 에이전트는 `OPS_MORNING_DEMO_TODAY=2026-12-19@2026-12-19`(폭 0)로 띄운다. 에이전트가 글의 날짜를 실제 날짜로 바꿔 쓰는 장치(`clock.to_real`)가 시드 때는 아무것도 바꾸지 않아, 시드가 만든 브리핑의 제목·기간이 재시드한 날과 상관없이 시나리오 날짜(2026-12-19, 12-18~12-19)로 남는다. 허브는 시드 중 여전히 시계를 옮기고(`HUB_DEMO_TODAY`), 아침 점검은 조회 시각을 허브의 `as_of`에서 받아 판정이 어긋나지 않는다. 헬프데스크·경보 조사는 글에 날짜를 바꿔 쓰지 않아 허브와 같은 옮김을 그대로 둔다.
- 시드(`seeder`)만 기준일 없는 `SHOWCASE_DAY`(기본 2026-12-19)를 쓴다. 시드 안에서 시계를 12-18과 12-19로 옮겨 나눠 쓰기 때문이다.
- **재시드 뒤 첫 감시.** 그래서 시드가 남긴 허브의 백업 기록, 예약 작업 기록(작업 행의 만든 시각, 시드가 손으로 돌린 실행), 수집기 보고를 받은 시각은 시나리오 시각이고, 실제 날짜로 도는 허브 감시(`OP.WATCH`, 5분마다)가 그대로 보면 "전체 백업 24시간 초과"와 "예약 작업이 제때 돌지 않았습니다"가 난다. 수집 기록 정리(60분 간격, 시드에서 돈 적 없음)는 어느 날 재시드해도, 매일 작업은 2026-12-21쯤부터 재시드하면 해당한다. 감시 규칙은 실제 운영 판정이라 그대로 두고, 재시드 5단계가 순서로 막는다.
  1. 허브 작업자(`hub-worker`)만 빼고 띄운다(`--scale hub-worker=0`). 감시는 작업자가 돌린다.
  2. 백업 서비스가 재시드 표시를 보고 실제 시각으로 체인(full → log → files → prune)을 한 번 도는 것을 기다린다(최대 30분).
  3. `boot/catch_up_jobs.py`(허브 컨테이너 안, 실제 시각)가 먼저 수집기 보고가 실제 시각으로 들어올 때까지 기다린다(최대 7분. 허브가 받은 마지막 보고 시각도 시나리오 시각이고 수집기는 5분마다 보고하므로, 먼저 감시가 돌면 "수집기 보고가 N분째 없습니다"가 난다). 이어 감시가 다음 예정 실행보다 먼저 늦음으로 볼 작업을 감시의 판정 함수로 골라 한 번 수동 실행하고, 지금 감시가 보면 이상인 것을 찍는다. 정리 작업은 어차피 그 시각에 할 일이고, 퇴직자 계정 대조·문서 대사는 지금 자료로 판정한다(경보가 나면 다음 날 아침에도 날 실제 판정이다). 2026-12-22쯤부터 재시드하면 아침 점검도 골라져 실제 날짜의 브리핑·메일이 하나 더 생기고 모델을 한 번 부른다(하루 한도 안).
  4. 작업자까지 띄운다. 첫 감시는 작업자가 뜨고 5분 뒤다.
  수집기의 `sql:<DB>:logbackup`(1시간)은 SQL Server의 실제 시계로 재고, 아침 점검(07:30)은 다음 날 01:00 체인 뒤라 같은 문제가 없다. 복구 시험은 재시드 때만 하므로 2026-12-27쯤부터 재시드하면 아침 점검에 "복구 시험 N일 경과"(중, 메일 없음)가 남는다.

## 공개 서버의 위험과 대응

| 위험 | 대응 |
|---|---|
| 방문자가 자료를 바꾸거나 지운다 | 재시드(`reseed`)로 처음 상태. 시드는 DB 다섯을 지우고 다시 만든다 |
| 시연 계정 비밀번호가 공개돼 있다 | 가상 회사·가상 자료뿐. 비밀번호는 서버마다 정한다(`SHOWCASE_DEMO_PASSWORD`, 기본은 저장소 값). 관리자 계정은 무작위 비밀번호로 공개하지 않는다 |
| 2단계 인증번호가 공개 메일함에 보인다 | 공개 시연이라 의도한 것. 메일함 지우기·보내기 API는 막아 다른 사람의 인증번호 메일을 지우거나 가짜 메일을 넣지 못한다 |
| 사내 모델(CPU) 호출 남용 | 허브 호출 한도: 헬프데스크 하루 150회, 사람당 시간당 10턴, 아침 점검 하루 10회, 경보 조사 하루 40회(`sy_env`, 시드가 넣음). 경보 조사는 허브가 한 시간 여섯 건까지만 연다. 추론 서버는 병렬 1, CPU 상한 |
| 방문자가 관리 화면에 외부 주소를 넣어 서버가 밖으로 요청 | 앱 컨테이너는 인터넷 경로 없는 내부 망(pod)에만 있다(Bedrock을 켜면 중계로 Bedrock 주소 한 곳만 닿는다). 허브 `[lg.local]`은 파일 설정이라 화면에서 못 바꾼다 |
| 연동·에이전트 API를 밖에서 두드림 | `/if/*`·`/agent/*`·`/docs`는 Caddy에서 404. 에이전트·SQL Server·추론 서버는 127.0.0.1에만 묶였다 |
| 서버 침입 뒤 AWS로 번짐 | 인스턴스 역할은 SSM 관리 + 이 ECR 받기 + 모델 버킷 읽기 + Bedrock 전용 역할 맡기뿐. IMDSv2만, 홉 한도 1이라 컨테이너에서는 자격 증명에 닿지 않는다. SSH 없음 |
| 검색 엔진 색인 | `X-Robots-Tag: noindex`, 안내 화면 `robots` 메타 |
| 크레딧 고갈로 느려짐 | t3 `unlimited`(기준선 넘는 만큼 따로 청구, 아래 비용). 꺼 두면 0 |
| Let's Encrypt 발급 실패 반복(제한) | DNS A 레코드를 먼저 달고 `deploy`한다(아래 순서) |

## 조사 화면의 조치가 바꾸는 것

**공격 쪽(장비).** 경보 조사 화면에서 주소 차단이나 서버 분리를 누르면 장비 방화벽(`gear-fw`)과 같은 이름공간(`gear-ns`)의 조치 서버가 nft 표로 실제로 막는다(AI 02 9.8절). 공개 서버의 방화벽과 호스트는 바뀌지 않는다.

- 장비(`gear/compose.yaml`, 프로필 `gear`)는 조사 기록(plant/netlab)과 같은 주소의 실제 서버·메일 중계·DLP·원격 접속 게이트웨이·데스크톱이다. `planted`·`dns`·`dlp-mistake`·`dlp-stolen`을 여기서 실제로 일으킨다(`gear/acts.py`, `lab/lab.py`의 "장비" 자리). 상자 하나하나는 `gear/상자.md`.
- 장비 망에서 호스트·인터넷·메타데이터로 나가는 길은 호스트의 `gear-host-guard`(`gear/host-guard.sh`, docker.service 덧붙임)가 막는다. `deploy.sh`가 깔고 걸린 것을 확인한 뒤에만 장비를 켠다(`gear/guard-env.sh`가 `runtime.env`에 `COMPOSE_PROFILES=gear`). 안 걸리면 장비 없이 뜨고, 장비의 네 문제만 실패하며 나머지 세 문제와 조치 서버는 돈다. `health.sh`가 막기·상자·메타데이터 차단을 본다.
- 장비 이미지는 Actions가 내용 해시 태그로 ECR에 올리고(`gear/images.sh push`, 바뀐 것만), 서버는 받기만 한다. 비밀값(DKIM 키, 인증서, 게이트웨이 DB·계정)은 서버에서 `gear-init`이 처음 한 번 볼륨에 만든다. 재시드해도 남는다.
- 계정 잠금은 장비의 원격 접속 게이트웨이 DB(소켓 peer 인증)에만 한다. docker 소켓은 주지 않는다: 다시 시작은 `lab/svc.py`가 파일로 부탁한다(`erp`는 업무 ERP, `dns`는 장비의 사내 DNS).
- 장비를 합치기 전 판(`lab-*` 실습망)에서 올릴 때는 `deploy.sh`가 `gear/drop-old-lab.sh`로 옛 망 넷과 거기 붙은 `respond`·`lab-*`를 먼저 지운다(망은 `--remove-orphans`로 지워지지 않고 대역이 겹친다).
  **옛 판으로 되돌릴 때**는 반대로 장비 망이 걸리므로, 옛 판을 배포하기 전에 서버에서 손으로 지운다:
  ```sh
  cd /opt/plant-showcase/app/showcase
  docker ps -aq --filter label=com.docker.compose.project=plant-showcase --filter label=com.docker.compose.service=respond | xargs -r docker rm -f
  docker ps -a --filter label=com.docker.compose.project=plant-showcase --format '{{.ID}} {{.Label "com.docker.compose.service"}}' | awk '$2 ~ /^gear-/ {print $1}' | xargs -r docker rm -f
  for n in outside dmz vdi user factory server hub backup mgmt infer; do docker network ls -q --filter label=com.docker.compose.project=plant-showcase --filter label=com.docker.compose.network=$n | xargs -r docker network rm; done
  ```
  장비 볼륨(키·인증서)은 남겨 두면 다시 올릴 때 그대로 쓴다. host-guard는 그대로 두어도 옛 판에 해가 없다(다리 `gear+`가 없으면 아무것도 맞지 않는다).
- 운영 수집기는 도커 소켓 없이 상자 볼륨을 읽는다(`gear/shim/docker`가 `docker` 자리). 상자가 멈춘 뒤 3분(`GEAR_GRACE_SEC`)까지는 빈 답으로 넘겨, 장비를 다시 만들거나 늦게 뜰 때 "기록 조회 실패" 가짜 경보가 나지 않게 한다. 그 뒤에도 멈춰 있으면 경보가 난다.

**업무 ERP**(AI 02 9.9절). ERP 문제를 시작하면 이 서버의 **업무 ERP가 실제로 멈춘다**. 설정 되돌리기와 다시 시작도 업무 ERP에 한다.

- ERP 컨테이너의 첫 프로그램은 `lab/erp_run.py`다. 설정 파일(볼륨 `erp-conf`)을 환경 변수 위에 얹어 ERP를 띄우고, 스스로 끝나면 5초마다 다시 띄우며, 로그를 볼륨 `erp-run`에도 남긴다.
- 조치 서버가 ERP에 할 수 있는 것은 그 설정 파일을 바꾸는 것과 다시 시작을 부탁하는 것, 상태 주소를 보는 것뿐이다(`lab/relay.py`의 유닉스 소켓). ERP의 비밀값은 설정 파일에 두지 않는다.
- 8분 동안 아무도 조치하지 않거나 누가 다른 문제를 시작하면 저절로 되돌아온다. 그동안 ERP 주소는 안내 화면(`caddy/site/down/erp.html`, 502)을 준다.
- 끄려면 `HUB_DRILL_LIVE`를 비운다. 그러면 ERP·DB 로그·로그 볼륨 문제도 저장된 기록으로 한다.
- 손으로 되돌리기: `docker compose exec respond sh -c 'cp /run/erp-conf/erp.env.good /run/erp-conf/erp.env && python3 /app/plant/showcase/lab/svc.py restart erp'`
- 방문자가 건 차단은 길어도 24시간 뒤에 풀리고, 재시드하면 바로 풀린다.

**업무 DB의 로그와 업무 서버의 로그 볼륨**(AI 11, 13). `dblog`와 `disklog`도 **이 서버에서 실제로 일으킨다**(`HUB_DRILL_LIVE`). 시작하면 아래 일이 실제로 일어나고, 운영 수집기가 잰 값으로 경보가 난다.

| 자리 | 평소 | 시작하면 | 되돌림 |
|---|---|---|---|
| 업무 DB `erp`의 로그(`sql/lab_db.sql`) | 로그 파일 256MB 고정(상한도 같다), 거의 비어 있다 | `lab/lab.py`가 대량 입력용 표 `lab.bulk_in`에 자료를 실제로 넣어 사용률을 86%쯤까지 올리고 표를 비운다(자료는 남기지 않는다). 90%에 닿으면 입력을 멈추고 로그 백업을 부탁한다 | **백업 서비스에 로그 백업을 부탁한다**(아래). 아무도 조치하지 않으면 8분 뒤 같은 길로 |
| 로그 볼륨(볼륨 `applog`, 1GB 안팎의 실제 파일 시스템) | `app-*.log`: 보관 기간(7일)이 지난 것 14개 + 작은 오늘 로그, ERP의 `erp.log`도 여기. 여유 약 25% 이상 | 오늘 로그에 실제로 글을 써서 여유를 13%쯤으로(수집기의 `disk:app`이 중) | 조치 "오래된 파일 정리". 아무도 조치하지 않으면 8분 뒤 평소 상태를 다시 만든다 |
| 장비(`gear-*`) | 정상 | `planted` 프로그램 심기, `dns` 사내 DNS의 SPF·DKIM을 틀리게, `dlp-mistake` 틀린 주소로 도면 메일, `dlp-stolen` 훔친 계정으로 원격 접속 → 탐색 → 도면 메일 | 다른 문제를 시작하거나 8분 뒤 `acts.undo` |
| 원격 접속 계정(장비의 게이트웨이 DB) | 잠기지 않음 | (조치로 잠글 수 있다) | 조사를 시작하면 잠금을 푼다 |

- **로그 볼륨**: 서버는 `deploy.sh`가 만든 1GB 이미지 파일(`/opt/plant-showcase/applog.img`, ext4, 예약 블록 없음)을 루프로 붙이고 바인드로 쓴다(`runtime.env`의 `APPLOG_*`, `/etc/fstab`에도 적는다). 서버의 루트 디스크는 채우지 않는다. 로컬은 크기를 정한 tmpfs(1GB)다. 파일은 구멍 파일이 아니라 실제로 쓴 글이다. 여유율은 수집기가 `disk_usage`로 잰 값 그대로다. **로그 볼륨이 가득 차도 ERP는 멈추지 않는다**(`erp_run.py`는 못 적은 줄을 버린다).
  로컬 tmpfs는 쓴 컨테이너의 메모리로 세어져 조치 서버(256MB 상한)가 죽는다. 로컬에서는 `respond`의 `mem_limit`을 1.5GB 이상으로 올린다(서버의 루프 파일은 페이지 캐시라 상관없다).
- **로그 백업은 조치 서버가 하지 않는다.** 조치 서버는 root이고 공격을 재현하는 망에 붙어 있어, 업무 백업의 비밀번호·암호화 키·저장소(`backup-data`)를 주지 않는다. `lab/ask_backup.py`가 볼륨 `backup-ask`(조치 서버만 쓴다)에 `<id> log erp` 한 줄을 쓰고, 백업 서비스(`backup`)가 `backup-out`의 `ack`에 `<id> ok`·`<id> fail <까닭>`을 쓴다(60초까지 기다린다). 그래서 `plantbackup`의 같은 저장소에 로그 백업이 이어진다(체인이 끊기지 않는다). 다른 저장소에 백업하거나 복구 모델을 바꿔 로그를 비우는 일은 없다.
- 로그인 `lab_op`는 `erp.lab.bulk_in`에 넣고 비우기, 서버 상태 읽기(로그 사용률·열린 작업·마지막 백업 시각)만 한다. erp의 다른 표는 읽지도 쓰지도 못하고 백업 권한도 없다(`tests/test_lab.py`가 `lab_db.sql`의 권한을 대조하고, 로컬에서 SQL Server가 거절하는 것을 확인했다).
- 조치 서버는 자기 방화벽을 바꾸므로 파드와 이름공간을 나누지 못한다. SQL Server를 망에 여는 대신 두 컨테이너만 마운트하는 유닉스 소켓으로 잇는다(`lab/relay.py`).
- 수집기는 `PLANTCOLLECT_EVERY_SEC=10`으로 모든 점검을 10초마다 한다. `disk:app`(로그 볼륨)과 `sql:erp:logused`가 경보의 열쇠이고, SQL 점검 숫자에 `open_tran`(로그를 쓴 채 열려 있는 작업 수)이 붙어 규칙이 "끝나지 않은 작업이 로그를 붙잡음"을 낮춘다. 정기 로그 백업이 매시 10분·40분에 돌므로 그 직후에는 경보가 오지 않을 수 있다(그때는 조사가 실패로 끝난다). 체험이 로그를 채운 뒤 15초 안에 경보가 나서 겹치는 일은 드물고, 겹치면 정상 백업이 로그를 비운 것이라 사실과 맞다.
- 90% 안전장치: 체험 중이 아닐 때도 조치 서버가 로그 사용률을 보다가 90%에 닿으면 바로 백업을 부탁한다(실패하면 20초 뒤 다시).
- 장비가 꺼져 있으면(host-guard 미적용 등) 장비의 네 문제는 경보가 오지 않아 실패로 끝난다. 저장된 기록으로 하려면 `HUB_DRILL_LIVE`에서 뺀다.

## 비용(서울, 온디맨드, AWS Price List API로 확인 2026-12-12)

| 항목 | 단가 | 켜 둔 동안 | 꺼 둔 동안 |
|---|---|---|---|
| t3.xlarge | $0.208/시간 | $0.208/시간 | 0 |
| 공인 IPv4(EIP) | $0.005/시간(사용 중·유휴 같음) | $0.005/시간 | $0.005/시간 |
| gp3 60GB | $0.0912/GB-월 | 약 $0.0075/시간 | 약 $0.0075/시간(월 $5.5) |
| t3 unlimited 초과 크레딧 | $0.05/vCPU-시간 | 재시드·추론이 몰릴 때만(4 vCPU를 한 시간 꽉 쓰면 최대 약 $0.12) | 0 |
| 세부 모니터링 | $0.30/지표-월(켜 둔 시간만큼 나눔) | 약 $0.003/시간 | 0 |
| ECR 약 1.5GB | $0.10/GB-월 | 월 약 $0.15 | 같음 |
| S3 모델 3.7GB | $0.025/GB-월 | 월 약 $0.09 | 같음 |
| **합계** | | **약 $0.22~0.34/시간**(하루 8시간 켜면 약 $1.8~2.7) | **약 $0.013/시간(월 약 $9.4)** |

데이터 전송(나가는 트래픽)은 시연 규모에서 작아 넣지 않았다. 지우면(`down`) 모두 0.

## 처음 켜기

사용자가 할 일이다(관리자 자격 증명이 있는 PC, 저장소 뿌리에서). 순서가 중요하다: DNS를 먼저 달아야 Caddy가 인증서를 받는다.

1. **CI 역할 두 개**(한 번만): `infra-policy.json`에 시연 서버 권한을 더했고 새 역할 `github-actions-plant-showcase`가 생긴다.
   ```powershell
   gh api repos/jjh7757/plant-ai-hub/actions/oidc/customization/sub --jq .sub_claim_prefix
   uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243          # 할 일 보기
   uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243 --apply  # 역할 둘·정책 맞추기
   ```
2. **GitHub 환경과 변수**:
   ```powershell
   # 환경 showcase: main 브랜치만, 승인자 없음 (aws-infra는 이미 있다: 승인자 저장소 주인, main만)
   gh api -X PUT repos/jjh7757/plant-ai-hub/environments/showcase --input - <<'EOF'
   {"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
   EOF
   gh api -X POST repos/jjh7757/plant-ai-hub/environments/showcase/deployment-branch-policies -f name=main -f type=branch
   gh variable set AWS_SHOWCASE_ROLE_ARN --body "arn:aws:iam::<계정>:role/github-actions-plant-showcase"
   gh variable set SHOWCASE_DOMAIN --body "plant.ai-agent-develop.cloud"
   gh variable set SHOWCASE_DEMO_PASSWORD --body "<공개해도 되는 시연 비밀번호(9자 이상, 숫자·소문자·특수문자)>"
   ```
   (PowerShell이면 `--input -` 대신 JSON을 파일로 써서 `--input 파일`.)
3. **`up`**: Actions → `showcase` → `up`(환경 `aws-infra` 승인). 요약에 공인 IP와 모델을 올릴 S3 주소가 나온다.
4. **모델 올리기**(GGUF 3.7GB, 이 PC의 변환본):
   ```powershell
   aws s3 cp C:\Users\jjh7757\plant-llm\models\kanana-2-3b-instruct-q8_0.gguf s3://plant-showcase-<계정>-models/kanana-2-3b-instruct/kanana-2-3b-instruct-q8_0.gguf --region ap-northeast-2
   (Get-FileHash C:\Users\jjh7757\plant-llm\models\kanana-2-3b-instruct-q8_0.gguf -Algorithm SHA256).Hash   # 1CE1B6A7...D5A7 이어야 한다
   ```
5. **DNS(가비아)**: `ai-agent-develop.cloud` 레코드 관리에서 A 레코드 둘 — 호스트 `plant` → 공인 IP, 호스트 `*.plant` → 공인 IP(TTL 600).
   `nslookup erp.plant.ai-agent-develop.cloud`가 그 IP를 낼 때까지 기다린다.
6. **`deploy`**: Actions → `showcase` → `deploy`. 이미지 둘 빌드·푸시 → 서버가 모델을 받아 sha256 대조 → 비밀값 생성 → 처음이면 모델 원본(약 7GB)을 받고 시드까지(20~40분 예상, 로컬 실측 재시드 9분).
   SSM 결과가 `Success`가 아니면 작업이 실패한다.
7. 확인: `https://plant.ai-agent-develop.cloud/` 안내 화면 → 허브에 `120015`로 로그인 → 아침 점검 결과.
8. 다 보면 **`stop`**. 다음에 쓸 때 **`start`**(컨테이너는 스스로 다시 뜬다. 추론 서버는 GGUF 대조로 1분쯤 걸린다).
   방문자가 많이 바꿔 놓았으면 **`reseed`**. 그만 쓸 때 **`down`**(ECR·모델 버킷까지 지운다).

서버 안에서 직접 보려면 SSM 세션(`aws ssm start-session --target <인스턴스>`) → `sudo plant-showcase status`.

Caddy는 모든 사이트의 방문 기록(주소·시각·브라우저·본 화면)을 볼륨 `caddy-logs`의 `/var/log/caddy/access.log`에 JSON으로 남긴다. 10MiB씩 최대 10개, 30일까지 두며 배포·재시드 때 지워지지 않는다. 쿠키와 Authorization 머리말은 Caddy가 기본으로 가린다. SSM 세션에서 `sudo docker exec plant-showcase-caddy-1 tail -n 50 /var/log/caddy/access.log`로 본다. 방문자 주소가 남으므로 서버 밖으로 꺼내지 않는다.

## 외부 모델 켜고 끄기(경보 조사와 아침 점검 의견)

기본은 **사내 모델**이고 외부로 나가는 길이 없다. 원할 때만 경보의 단계별 조사와 아침 점검의 "[모델 의견] 먼저 볼 것"을 외부 모델로 켰다가 되돌린다. 시연은 `api`로 하고(2026-12-16 사용자 결정), `bedrock`은 동작만 확인해 둔다.

| 방식 | 단계별 조사 | 아침 점검 의견 | 자격 증명 |
|---|---|---|---|
| `local`(기본) | 꺼짐(규칙만) | 사내 모델 kanana(`briefing.compose = "local"`) | 없음 |
| `api` | Anthropic API `claude-opus-5-5`(생각 medium) | 같은 모델, effort low, 호출당 출력 4000토큰까지 | Parameter Store에 넣어 둔 API 키 |
| `bedrock` | 글로벌 프로필 `global.anthropic.claude-opus-4-6-v1` | 같은 모델(생각 끔) | 역할 `plant-showcase-bedrock`의 한 시간짜리 임시 자격 증명 |

헬프데스크·조사 요약은 켜도 사내 모델이다(`[lg.routing]`이 `local`이라 사내 모델을 못 쓰면 외부로 넘기지 않고 모델 없이 끝난다). 아침 점검 의견은 외부 모델일 때 대외비 자료를 메타데이터만 보낸다. 외부 모델이 실패하거나(키 없음·오류·출력 한도) 한도를 넘으면 브리핑과 메일에 "모델 의견을 생략했습니다(사유)"가 나간다. 2026-12-17 전에는 저장소 기본(`auto`)대로 아침 점검 의견이 외부 `stub`으로 가 "[시험 응답 …]"이 나갔다.
방문자가 외부 모델 요금을 만드는 것은 **조사 체험**(AI 02 9.9절) 하나이고, 횟수 제한은 없고 한 번에 하나씩 한다(2026-12-17 사용자 결정). 아침 점검은 예약 작업이 하루 한 번 부른다. 요금은 아래 하루 한도가 막는다.
조사 체험은 새 표(`op_drill`)를 쓰므로 이 기능이 처음 들어간 배포 뒤에는 재시드해야 한다.

| Actions `showcase` | 하는 일 | 요금 |
|---|---|---|
| `llm-status` | 지금 방식, 중계와 임시 자격 증명·API 키가 있는지 | 없음 |
| `llm-api` | Parameter Store에서 키 읽기 → 중계 → 허브를 API 설정으로 다시 띄움 → 길 확인. 하나라도 안 되면 사내 모델로 되돌리고 실패로 끝난다 | 켜는 것 자체는 없음 |
| `llm-bedrock` | 임시 자격 증명 → 중계 → 허브를 Bedrock 설정으로 다시 띄움 → 길 확인. 하나라도 안 되면 사내 모델로 되돌리고 실패로 끝난다 | 켜는 것 자체는 없음 |
| `llm-check` | 켠 모델에 짧은 질문 하나로 실제 호출 확인 | 아주 조금 |
| `llm-local` | 사내 모델로 되돌림. 중계를 내리고 자격 증명과 키를 지운다 | 없음 |

다섯 동작 모두 서버가 꺼져 있으면 켠다. 다 쓰면 `stop`. 켠 방식은 `deploy`·`reseed`·`stop`/`start` 뒤에도 그대로다(`/opt/plant-showcase/llm-mode`).
재시드가 벌이는 경보 조사는 어느 쪽이든 사내 모델로 돈다(시드는 늘 `hub.showcase.toml`을 쓴다).

**`api`를 쓰기 전에 한 번만 할 준비**: Anthropic 콘솔에서 이 서버만 쓰는 키를 만들고 사용 한도를 건다. 키를 파일 하나에 적어 아래처럼 넣고, 파일은 지운다
(값이 명령 기록에 남지 않게 `file://`로 준다). 서버 역할은 이미 Parameter Store를 읽을 수 있어 `up`이나 경계 정책 갱신은 필요 없다.

```powershell
aws ssm put-parameter --region ap-northeast-2 --name /plant-showcase/anthropic-api-key --type SecureString --overwrite --value file://key.txt
```

키를 바꾸면 다시 넣고 `llm-api`를 한 번 더 돌린다. 그만 쓸 때는 `llm-local` 뒤 `aws ssm delete-parameter`로 지우고 콘솔에서도 키를 끈다.

**`bedrock`을 쓰기 전에 한 번만 할 준비**(순서대로. 앞의 둘이 빠지면 `llm-bedrock`이 되돌아온다):
1. 경계 정책 갱신(관리자 자격 증명이 있는 PC): 위 "처음 켜기" 1번의 `bootstrap_ci.py … --apply`. 작업 역할이 `plant-showcase-bedrock`을 맡을 수 있게 한 줄이 늘었다.
2. `up`: 역할 `plant-showcase-bedrock`을 만든다. 계획에 **서버(`aws_instance`)가 다시 만들어지거나 바뀐다고 나오면 승인하지 않는다**(바뀔 것은 IAM뿐이다).
3. `deploy`: 중계·전환 스크립트가 든 이미지를 올린다.

| 지키는 것 | 방법 |
|---|---|
| 나가는 길은 하나 | 파드 망은 그대로 인터넷이 없다. 중계(`bedrock/proxy.py`)가 켠 방식의 주소 하나(서울 리전 `bedrock-runtime` 또는 `api.anthropic.com`)의 443만 잇고 나머지는 403. 켰을 때만 뜬다 |
| 권한은 모델 하나 | 역할 `plant-showcase-bedrock`은 그 모델의 `bedrock:InvokeModel`뿐. 서버 역할의 자격 증명은 컨테이너에 주지 않는다(IMDS 홉 1 그대로) |
| API 키(`api`) | Parameter Store의 SecureString → 서버의 root만 읽는 비밀값 파일 → 허브 웹 컨테이너의 환경 변수. 저장소·이미지·Actions 기록에 없고 `llm-local`이면 서버에서 지운다 |
| 키를 두지 않는다(`bedrock`) | 한 시간짜리 임시 자격 증명을 systemd 타이머가 15분마다 새로 받아 허브 웹 컨테이너만 읽는 폴더에 쓴다 |
| 요금 | 허브 한도: 경보 조사 모델 호출 하루 400회(`SHOWCASE_QUOTA_INCIDENT_CALLS`)와 입력 600만·출력 60만 토큰(`…_IN`·`…_OUT`), 조사로는 80건쯤이다. 넘으면 그날은 규칙과 사내 모델로만 조사한다. 배포 때마다 `seed.py quotas`로 넣는다. 조사 체험의 횟수 제한은 없다(`SHOWCASE_DRILL_PER_DAY`, 숫자를 넣으면 24시간에 그만큼), 경보로 시작하는 조사 한 시간 여섯 건. 2026-12-16 Sonnet 4.6 실측은 조사 한 건에 호출 평균 4.6번·약 0.24달러였다. Opus 5.5(`api`)는 약 0.4달러였고, Opus 4.6의 조사 한 건 요금은 아직 재지 않았다(한도는 호출 횟수이고 금액이 아니다). 아침 점검 의견은 하루 호출 10회(`SHOWCASE_QUOTA_MORNING_CALLS`), 입력 6만·출력 6천 토큰(`seed.py quotas`의 기본값, 허브 seed 값과 같음)이고 한 번 호출은 출력(생각 포함) 4000토큰까지다. 한도는 부르기 전에 보므로 하루 출력은 6천 + 한 번(4000)을 넘지 않는다. 실제 호출 요금은 아직 재지 않았다 |
| 자료 | 글로벌 프로필은 추론을 AWS가 고르는 리전에서 한다. Anthropic API도 서울 밖에서 처리된다. 꾸민 자료만 있는 이 서버에서만 쓴다(`demo_data_only = true`, 감사 기록에 `cross_region`). 아침 점검 의견도 가명 토큰·유출 검사·주입 의심 생략을 거친다 |

로컬 확인(2026-12-16, AWS에 적용·배포하지 않음): `showcase/tests` 22개 통과. 실제 앱 컨테이너에서 Bedrock 방식은 Bedrock 주소까지 닿고 다른 주소·메타데이터는 막히며,
사내 모델 방식은 모두 막힌다. `llm.sh`는 가짜 `docker`·`aws`·`systemctl`로 켜기·끄기·실패 때 되돌리기를 확인했다. **실제 역할로 한 호출과 서버의 systemd는 아직 확인하지 않았다.** 이 확인은 모델이 Sonnet 4.6일 때 한 것이다.

모델을 Opus 4.6으로 바꿈(2026-12-16). 이 계정에서 Opus 5.5·5·4.8·4.7은 `AccessDeniedException`(not available for this account)으로 거절되고 4.6은 응답한다.
개인 PC에서 서버용 설정(`hub.bedrock.toml`)과 허브의 `BedrockInvestigator`로 꾸민 사고를 조회부터 결론까지 부른 것만 확인했다(조사 정확도는 재지 않음).

`api` 방식을 더함(2026-12-16, AWS에 적용·배포하지 않음). `showcase/tests` 24개 통과. 중계를 거쳐 `api.anthropic.com`까지 닿고 가짜 키는 401로 거절된다.
`llm.sh`는 가짜 `docker`·`aws`·`systemctl`로 켜기, 켠 채 다시 배포, `bedrock`과 오가기, 끄기, 키가 없거나 틀리거나 길이 막힐 때 되돌리기를 확인했고 출력과 명령 인자에 키가 없었다.
**확인하지 못한 것:** 서버가 Parameter Store에서 실제 키를 읽는 것, 서버에서의 실제 조사, 바꾼 뒤의 `terraform validate`.

## 파일

| 파일 | 하는 일 |
|---|---|
| `Dockerfile`(+`Dockerfile.dockerignore`) | 앱 이미지. 화면 다섯 빌드(node) → Python 3.13 + uv로 시스템·에이전트·도구 가상 환경 → `hub.showcase.toml` 생성 |
| `llama/Dockerfile`, `llama/entrypoint.sh` | 추론 서버 이미지(b13171 소스 빌드), 시작 때 GGUF sha256 대조·API 키 파일 |
| `docker-compose.yml` | 위 구조 전부. 일회성은 profile `reseed`(mssql-rt·seeder), `fetch`(model-fetch) |
| `caddy/Caddyfile`, `caddy/site/` | 하위 도메인, 보안 머리말, 안내 화면(Caddy 템플릿으로 도메인·비밀번호를 넣는다) |
| `sql/cert_export.sql`, `sql/cert_import.sql` | 백업 인증서를 복구 시험 인스턴스로 넘기기(docker 소켓 없이 sqlcmd로) |
| `seed/seed.py` | 시드·재시드(파드 안). `tools/live_ai_demo.py`의 도우미를 불러 서버 모양으로 바꿔 끼운다. 경보 조사 단계(ERP만 내려 상 경보 → 조사 기록 → 복구)와 옮겨 실은 조사 기록 싣기 포함 |
| `seed/model_fetch.py` | `hub model upstream` + 원본 파일 받기(해시 대조) |
| `seed/set_demo_password.py` | 네 시스템의 시연 비밀번호를 서버 값으로(그 시스템의 `set_password` 그대로) |
| `server/plant-showcase.sh` | 서버 명령(user_data가 설치). 이미지 받기·구성 꺼내기 → `deploy.sh` |
| `server/llm.sh` | 경보 조사 모델 바꾸기(사내 모델 ↔ Bedrock), 임시 자격 증명 새로 받기 |
| `bedrock/proxy.py`, `bedrock/aws.config`, `bedrock/check.py` | Bedrock 주소 하나만 잇는 중계, 허브의 자격 증명 설정(키 없음), 길 확인 |
| `tests/` | 위 두 방식의 설정과 중계 시험(`cd plant/hub/backend; uv run pytest ../../showcase/tests`) |
| `server/deploy.sh`, `server/reseed.sh`, `server/health.sh`, `server/init_secrets.py` | 배포·재시드·확인·비밀값 |
| `tools/make_hub_toml.py` | 이미지 빌드 때 허브 설정(사내 모델 켬, 아침 점검 의견·헬프데스크·경보 조사 요약 모두 사내, 단계별 조사 `[lg.investigate]`는 꺼진 채인지 확인). 단계별 조사와 아침 점검 의견만 외부 모델로 켠 `hub.bedrock.toml`·`hub.api.toml`도 만든다 |
| `../infra/terraform/envs/showcase/` | VPC·EC2·EIP·보안그룹·ECR·모델 버킷·인스턴스 역할, `user_data.sh.tftpl` |
| `../infra/ci/showcase-deploy-policy.json` | 배포 역할 권한 |
| `../../.github/workflows/showcase.yml` | up·deploy·reseed·start·stop·down·llm-* |

저장소 코드에서 바꾼 것(기본 동작은 그대로, 환경 변수가 있을 때만 달라진다):
- PMS·그룹웨어(웹 서버와 `gw worker`) 메일을 `mailer_from_env`로: `PMS_SMTP_HOST`·`GW_SMTP_HOST`가 있으면 SMTP, 없으면 전처럼 기록 파일.
- 백업 도구 `PLANTBACKUP_RT_SHARE_DIR`·`_RT_SHARE_PATH`: 복구 시험 사본을 `docker cp` 대신 공유 폴더로(시험 `ops/backup/tests/test_rt_share.py`).
- 에이전트 `OPS_MORNING_HUB_TIMEOUT_SEC`·`HELPDESK_HUB_TIMEOUT_SEC`·`INCIDENT_HUB_TIMEOUT_SEC`: 허브 호출 대기(기본 60초). CPU 추론 서버용.
- 경보 조사 에이전트(`agents/incident`)는 코드를 바꾸지 않고 이미지에 넣었다. 허브 `[lg.investigate]`는 끈 채라 규칙 판정 + 요약 한 번(`incident.compose` → 사내 모델)으로 기록을 만든다.

## 백업 서비스(`backup`, `backupd/backupd.py`)

시연 날짜가 매일 넘어가 아침 점검이 매일 도는데 백업은 재시드 때 시드가 한 번 할 뿐이라, 다음 날부터 "24시간 안에 성공한 전체 백업 없음"과 "허브 감사 앵커 백업 1시간 초과"가 늘 뜬다. 이를 메우는 상시 서비스다. 표준 라이브러리만 쓰는 스크립트가 이미지 안의 `plantbackup`을 부른다. 백업 체인은 이 서비스 한 곳만 만든다.

- 일정(시연 서버의 시·분, KST): 매일 01:00 `full` → `log` → `files` → `prune --days 14`, 매시 05분 `anchors`(`--report` 없이: 하루 첫 실행이 목록을 보고한다), 매시 10분·40분 정기 `log`(복구 시점 목표 30분, 잠금은 5초만 기다리고 종료 코드 75면 그 번은 건너뛰고 로그 한 줄만 남긴다. 01:00 체인의 `log`는 그 칸의 몫으로 친다). 백업 기록(`op_backup_run`)이 하루 약 240줄 쌓이므로 아침 점검 브리핑은 대상·종류별 마지막 한 줄과 기간 횟수·실패 수로 줄여 싣는다. 복구 시험은 복구용 인스턴스가 재시드 때만 떠서 하지 않는다(7일 뒤 "복구 시험 오래됨"은 사실이라 둔다). 켜질 때 마지막 전체 목록이 24시간보다 오래되었으면 체인을 한 번 돈다.
- 요청 파일 규약(조사 체험의 "로그 백업", `lab/ask_backup.py`): 조치 서버가 `backup-ask`(이 서비스는 `:ro`)의 `want`에 `<id> log erp` 한 줄(id는 소문자 16진 8~32자)을 쓰면, `plantbackup log --only erp`(잠금 대기 50초)를 돌리고 `backup-out`의 `ack`에 `<id> ok` 또는 `<id> fail 잠금 시간 초과|백업 실패`를 임시 파일 교체로 쓴다. 꼴이 다르면 무시하고 ack도 쓰지 않는다. 같은 id는 한 번만, 켜질 때 있던 요청은 하지 않는다. 백업은 됐고 허브 보고만 실패하면 `ok`다.
- 일정 작업과 요청은 스레드가 다르고, 저장소는 `plantbackup`의 파일 잠금(`<data_dir>/.run.lock`)이 순서를 지킨다(`PLANTBACKUP_LOCK_WAIT_SEC`, 넘으면 종료 코드 75).
- 재시드 때: `server/reseed.sh`가 시드 동안 `backup`을 멈추고(`APPS`), 5단계 `up -d`가 다시 띄운다. 시드의 full이 새 사슬의 시작이다.
  시드는 끝날 때 재시드 표시(`<data_dir>/.reseed-chain`)를 남기고, 이 서비스는 켜질 때 표시가 있으면 목록 나이와 상관없이 체인을 한 번 돌고 표시를 지운다.
  시드의 백업 기록은 허브 시계를 시나리오 날짜로 옮긴 채 남아(예: 12-19 17:30), 2026-12-19 뒤에 재시드하면 허브 감시가 다섯 대상 모두 "전체 백업 24시간 초과"(상, 즉시 메일)를 냈기 때문이다(2026-12-20 로컬 재시드). 아래 "재시드 뒤 첫 감시"를 본다.
- 사용자 10500·그룹 10001(대기 폴더 `mssql-backup` 쓰기: 오래된 .bak 정리), 첨부 볼륨은 `:ro`, `cap_drop: [ALL]`, 읽기 전용 루트, 메모리 256m. 시험: `cd plant/hub/backend; uv run pytest ../../showcase/tests`.

## 시작 대기(`boot/wait_up.py`)

`up -d`로 한꺼번에 다시 만들면 `hub-worker`와 `collector`가 시스템보다 먼저 떠서 첫 점검이 "응답 실패(2회 연속)" 가짜 경보와 아침 점검 조회 오류를 만든다(수집기 점검 간격이 10초). 그래서 두 서비스는 다섯 시스템(erp·pms·mes·gw·hub)의 상태 주소가 모두 200이 될 때까지 기다린 뒤 원래 명령으로 바꿔 실행한다(`exec`라 종료 신호는 원래 명령이 받는다). 120초가 지나도 안 뜨면 어느 주소인지 한 줄 남기고 그대로 시작한다(조사 체험이 ERP를 멈춰 둔 때도 수집·배포는 계속돼야 한다). `backup`도 허브(8500) 상태 주소만 기다린 뒤 시작한다(켜질 때 도는 앵커 수거가 연결 거부로 실패해 아침 점검에 "hub 앵커 백업 경고"가 남지 않게. SQL Server는 `depends_on`으로 이미 기다린다). 시험: `cd plant/hub/backend; uv run pytest ../../showcase/tests/test_wait_up.py`.

## 시드 순서와 경보 조사

DB reset → 짝짓기 → 새 거래 → 백업·복구 시험 → 수집기 1회 → 사내 모델 반입 → 에이전트 셋 등록·설치 → 아침 점검 → 견본 대조 → 헬프데스크 두 건(PMS 잠금 해제는 승인·실행까지, 그룹웨어는 승인 대기)
→ **경보 조사**(아침 점검 대조가 끝난 뒤라야 브리핑 내용이 달라지지 않는다) → **옮겨 실은 조사 기록** → 시연 비밀번호·공개 서버 한도 → **경보 통지 처리**(`hub op settle-alerts`) → 메일함 정리.

- 경보 조사: 시드가 띄운 임시 ERP 프로세스만 멈추고 수집기를 돈다. 서비스 점검은 응답 없음 2회 연속이어야 경보(심각도 상, 출처 서버점검, 견본 아님)라 두 번 돈다.
  허브 작업 `OP.ALERT.INVESTIGATE`가 조사 건을 열고(경보를 20초 기다려 묶음) 에이전트가 규칙 판정(`해당 서비스만 중단`)과 사내 모델 요약으로 기록을 올린다.
  시드는 상태 완료·첫째 원인·IT-OPS 메일 둘·모델 호출이 모두 `incident.compose`·사내 경로인지 확인하고, ERP를 다시 띄워 복구를 확인한다.
- 옮겨 실은 기록: 이 서버는 인터넷으로 나가지 않아 Gemini를 부르지 못한다. 개발 PC의 실습망과 시험용 DB·폴더에서 단계별 조사한 기록(`plant/hub/demo/investigations/*.json`)을 `hub demo load-investigations`로 싣고 화면에는 표시가 붙는다. 파일이 없으면 해당 없음.
- 경보 통지 처리: 시드 중에는 상시 허브 작업자가 없어 ⑤단계 ERP 정지 경보(이미 복구됨)에 통지 줄이 없다. 두면 상시 앱이 뜨자마자 "[AI 허브 긴급] ERP 응답 실패" 메일이 공개 메일함에 들어오므로, 메일함 정리 전에 `hub op settle-alerts`로 통지 줄 없는 상 경보를 `시드처리`로 표시한다(표시 ≥ 1, 통지 대기 0을 확인). 허브의 통지 규칙은 그대로다.
- 모델 호출 한도 키 `LG_CALLS.incident`(기본 400, `SHOWCASE_QUOTA_INCIDENT_CALLS`)는 허브 seed가 만든 키를 시드와 배포가 고친다.
- 걸리는 시간·메모리·사내 모델 요약 시간은 아직 재지 않았다.

## 로컬 확인

x86 Docker Desktop(16 CPU, 15.3GiB)에서 서버와 같은 compose로 띄워 봤다. 도메인 `plant.localhost`, Caddy는 HTTP 18080(인증서 없이,
`CADDY_SITE_PREFIX=http://`), 모델 GGUF·원본은 이 PC의 폴더를 마운트(서버는 S3에서 받아 sha256 대조, `server/deploy.sh`).

```bash
cd plant/showcase
mkdir -p .local && cp <아래 예시> .local/local.conf        # 설정(커밋하지 않는다)
python server/init_secrets.py .secrets                      # 비밀값(커밋하지 않는다)
docker build -f llama/Dockerfile -t plant-showcase-llama:b13171 llama
(cd .. && docker build -f showcase/Dockerfile -t plant-showcase-app:dev .)
export MSYS_NO_PATHCONV=1                                   # Git Bash
SHOWCASE_BASE="$PWD/.local" SHOWCASE_APPDIR="$PWD" SHOWCASE_RUNTIME_ENV=.local/local.conf \
  SHOWCASE_SECRETS_ENV=.secrets/showcase.env bash server/reseed.sh
docker compose --env-file .local/local.conf --env-file .secrets/showcase.env down -v   # 끝나면 내린다
```

`.local/local.conf` 예시: `COMPOSE_PROJECT_NAME=plant-showcase`, `APP_IMAGE=plant-showcase-app:dev`, `LLAMA_IMAGE=plant-showcase-llama:b13171`,
`MODEL_DIR=C:/Users/<나>/plant-llm/models`, `MODEL_FILE=kanana-2-3b-instruct-q8_0.gguf`, `MODEL_SHA256=1ce1b6a7…d5a7`,
`MODEL_SRC_DIR=C:/Users/<나>/plant-llm/kanana-2-3b-instruct`, `SECRETS_DIR=<절대 경로>/.secrets`, `SHOWCASE_DOMAIN=plant.localhost`,
`SHOWCASE_SCHEME=http`, `SHOWCASE_URL_SUFFIX=:18080`, `CADDY_SITE_PREFIX=http://`, `SHOWCASE_HTTP_PORT=18080`, `SHOWCASE_HTTPS_PORT=18443`,
`SHOWCASE_SECURE_COOKIE=0`, `SHOWCASE_APP_ENV=dev`, `SHOWCASE_DEMO_PASSWORD=<시연 비밀번호>`.
(호스트 포트 1433·1434·2525·8025·8100~8600·9510·9520·9530은 쓰지 않는다. 시연 PC의 기존 컨테이너와 겹치지 않는다.)

### 로컬 확인 결과 (2026-12-12)

| 항목 | 결과 |
|---|---|
| 이미지 | 앱 `plant-showcase-app` 1.22GB, 추론 `plant-showcase-llama:b13171` 183MB(소스 묶음 sha256 대조, `--version` 1.1.1-dev) |
| 재시드 전체(`server/reseed.sh`) | **9분**, 종료 코드 0. 그중 시드 8.1분: reset 다섯 나란히 99초, 짝짓기 15개, 새 거래 아홉 흐름 91초, 백업 전체·로그·첨부·복구 시험 15초, 반입(원본 12개·GGUF 대조) 80초, 반입 시험 45초, 브리핑 43초, 헬프데스크 13초 |
| 시드 대조 | **통과 82 · 실패 0 · 견본과 다름 0 · 해당 없음 1**(브리핑의 "메일 중계" 줄: 이 서버에는 중계가 없다) |
| 복구 시험 | 다섯 DB 모두 성공(복구 시험 인스턴스, 공유 폴더 경유), rto 1~2초 |
| 사내 모델 반입 | upstream(고정 revision) → intake 원본 12개 해시 통과 → eval `경고`(데이터 구획 속 지시·주소 만들기 경고, 요약·한국어 통과) → 신청자 승인 409 `same_person` → 다른 IT-OPS(110008)가 메일 인증번호로 승인 → 게이트웨이 `usable=True` |
| 아침 점검 브리핑 | **사내 모델로 작성**: 감사 LLM호출 `tier 사내 · provider local · model kanana-2-3b-instruct-q8 · route_why auto_full_text`, 머리줄 "모델: local/kanana-2-3b-instruct-q8 · 보냄 4 · 메타데이터만 1 · 제외 0", 모델 구역 "[모델 의견] 먼저 볼 것 (사내 모델)". 주입 의심 경보는 프롬프트에서 빠짐(`suspect_withheld 1`), 메일 2통(IT-OPS 둘) |
| 하위 도메인 | 안내·erp·pms·mes·gw·hub·mail 모두 **200**(Caddy 경유). 파드 안 health 여섯 통과 |
| 막은 것 | `/if/*`·`/agent/*`·`/docs`·`/openapi.json` 404, 메일함 DELETE 403, 보내기 API 401. `X-Robots-Tag`·`nosniff`·`X-Frame-Options` 붙음 |
| 방문자 흐름 | Caddy를 거쳐 허브에 `120015` + 시연 비밀번호 → 공개 메일함에서 인증번호 → 브리핑 목록 200(모델 사용 표시). `150012`는 로그인되고 브리핑은 403(IT-OPS만) |
| 운영 모드 | erp·hub를 `*_ENV=prod`(서버 기본)로 다시 띄워 health 200, 로그인 401(틀린 비밀번호) 확인 |
| 앱 이미지만 바꿔 다시 배포 | 파드·추론 서버·DB는 그대로 두고 앱 14개만 다시 만들어짐 |
| 비밀값 누출 | 비밀값 35개가 시드·재시드 출력에 없음(값 대조) |
| 시험 | `ops/backup` 21 통과(새 시험 2개 포함), PMS 1695 통과, 그룹웨어 1863 통과·1 xfail, 에이전트 ops_morning 15·helpdesk 56 통과 |
| Terraform | `fmt`·`validate` 통과, `plan`(임시 로컬 상태) 22개 추가, checkov(`plant/infra/terraform` 전체) **실패 0**(통과 203, 예외 16 — showcase 6개는 자원마다 사유) |
| IAM Access Analyzer | `infra-policy.json`·`showcase-deploy-policy.json`·인스턴스 역할 정책 지적 없음. 신뢰 정책은 GitHub OIDC 일반 경고 2개(`SPECIFIC_GITHUB_REPO_AND_BRANCH_RECOMMENDED`·`CONFIRM_AUDIENCE_CLAIM_TYPE`, 불변 식별자 형식 sub를 분석기가 읽지 못함, `aud`는 `sts.amazonaws.com`으로 맞춤) |

서버(t3.xlarge, 2코어 4스레드)는 이 PC보다 CPU 추론이 몇 배 느리다(이 PC 4스레드: 프롬프트 약 45토큰/초, 생성 약 7.5토큰/초).
그래서 허브 `[lg.local] timeout_sec=600`, 에이전트 `*_HUB_TIMEOUT_SEC=600`으로 늘렸다(에이전트 기본 60초로는 브리핑이 모델 없이 나간다, 처음 시드에서 확인).

## AWS 배포 기록 (2026-12-12)

| 차례 | 한 일 | 결과 |
|---|---|---|
| 1 | `bootstrap_ci.py --apply`: 권한 경계 정책 `plant-workload-boundary`, 배포 역할 `github-actions-plant-showcase`, GitHub 환경 `showcase`(main만)·변수 | 만듦. Access Analyzer 지적 없음 |
| 2 | Actions `infra` apply(데모 인프라) | 역할 셋(hub·backup·dev 없음)에 권한 경계가 붙음, `0 added, 3 changed` |
| 3 | Actions `showcase` up | 22개 중 인스턴스 세부 모니터링에서 `ec2:MonitorInstances` 거부 → CI 정책에 `MonitorInstances`·`UnmonitorInstances`(태그 `Project=plant-showcase` 조건) 추가 |
| 4 | `showcase` up 다시 | `2 added, 1 destroyed`(실패한 인스턴스 교체). t3.xlarge, IMDSv2 필수, SSM Online, EIP 붙음 |
| 5 | 모델 GGUF를 모델 버킷에(`aws s3 cp`, 관리자 PC) | 3,734,222,368바이트, `aws:kms` |
| 6 | `showcase` stop(배포 역할 경로 확인) | `stopped` |

| 7 | 가비아 DNS A 레코드 `plant`·`*.plant` → 3.39.67.33(사용자), 공용 DNS 두 곳에서 전파 확인 | — |
| 8 | `start` → `deploy`(첫 배포) | 빌드(llama 8분, 앱 2분)·ECR 푸시는 됨. 서버 시드에서 `운영 인스턴스에 백업 인증서가 없습니다` → 실패. **원인**: 운영 DB 초기화(`mssql-init`, 로그인·마스터 키·백업 인증서)가 앱의 depends_on으로만 돌게 되어 있었는데, 첫 배포는 앱보다 시드를 먼저 해서 한 번도 안 돌았다(로컬은 이전 볼륨에 이미 있어 드러나지 않음). 또 SSM은 출력 앞 24,000자만 돌려줘 실패 줄이 잘렸다 |
| 9 | `deploy.sh`·`reseed.sh`가 `mssql-init`을 직접 돌리게(다시 돌려도 안전), 서버 기록은 `/var/log/plant-showcase/`에 남기고 SSM에는 잡음 뺀 끝 150줄 | 배포 성공. 재시드 20분(시드 17.3분), 시드 대조 **통과 82 · 실패 0 · 견본과 다름 0 · 해당 없음 1**(메일 중계). 하위 도메인 여섯 HTTPS 200, **안내 페이지만 404** |
| 10 | 원인: 배포마다 앱 폴더를 통째로 바꾸는데 Caddy가 옛 폴더(안내 페이지)를 붙잡고 있었다 → 배포 때 Caddy를 다시 만들게, HSTS 추가 | 다시 배포: 일곱 주소 모두 HTTPS 200(Let's Encrypt), http → https 308, HSTS, `/if/*`·`/agent/*`·`/docs`·`/openapi.json` 바깥 404 |

주소: https://plant.ai-agent-develop.cloud/ (켜 둔 동안만). 켜기·끄기는 Actions `showcase`의 `start`·`stop`.

## 로컬 확인 기록(2026-12-15, 경보 조사 에이전트를 더한 뒤)

AWS에는 아직 배포하지 않았다. 아래는 개인 PC에서 `server/reseed.sh`를 로컬 설정으로 돌린 결과다.

- 재시드 11분(그중 시드 10분), 종료 코드 0. 검사 통과 99, 실패 0, 해당 없음 1(메일 중계 없음).
- 경보 조사: ERP를 내림 → 수집기 두 번째에 상 경보 → 조사 기록 완료 78초, 첫째 원인 "해당 서비스만 중단", IT-OPS 둘에게 메일 2통.
  에이전트가 먼저 부르는 단계별 조사는 이 서버에서 꺼 두어 허브가 보내기 전에 거절하고(`investigate_disabled`, 감사에 한 줄 남는다),
  모델에 실제로 보낸 호출은 `incident.compose` 한 건, 사내 경로다.
- 옮겨 실은 기록 4건(`plant/hub/demo/investigations/`): 실습망에서 벌인 사고 넷을 Gemini로 조사한 기록, 채점 4건 모두 맞음.
  두 건에는 실습 PC의 폴더 경로가 든 로그 한 줄이 있어 경로만 지우고 그 사실을 기록 설명에 적었다.
- 첫 번째 시도는 실패 2건이었다. 둘 다 시드의 검사가 틀린 것이었다(짝짓기 계정 수 15 → 17, 거절된 단계별 조사 호출을 사내 호출과 나눠 보지 않음).
- 확인하지 못한 것: t3.xlarge에서의 시간(CPU 추론이 더 느리다), HTTPS·도메인, 공개 저장소에 올린 뒤 Actions로 하는 배포.

## 로컬 확인 기록(2026-12-16, 용량 조치를 더한 뒤)

AWS에는 아직 배포하지 않았다. 개인 PC에서 `server/reseed.sh`를 돌렸다. 실습망 주소만 10.91로 바꿨다(이 PC의 `plant/netlab`과 겹친다).

- 재시드 18분(그중 시드 15분), 종료 코드 0. 결과 줄은 통과 93, 실패 0, 해당 없음 1(메일 중계 없음). 하위 스크립트까지 센 `[통과]` 줄은 99개로 2026-12-15와 같다.
- 옮겨 실은 기록 6건: 사고 넷과 용량 부족 둘(`dblog`, `disklog`). 용량 부족 둘은 채점표 없이 사람이 읽고 확인했다.
- Caddy 주소로 들어가 화면에서 누른 결과: 로그 백업 실행은 `erp_hist` 로그 사용률 86% → 10%, 오래된 파일 정리는 14개 2.0GB 삭제. 비운 자리는 10분 뒤 다시 채워졌다.
- 고친 것: 도구 `rec.space`의 설명이 SQL Server 칸(300자)을 넘어 `hub reset`이 멈추던 것. SQLite는 길이를 보지 않아 시험에 나오지 않았다(길이 시험을 더함). Windows에서 빌드하면 `lab.nft`의 줄바꿈 때문에 조치 서버가 뜨지 않던 것(`.gitattributes`).
- 주소 차단과 서버 분리는 이번에 다시 눌러 보지 않았다. 실습망 컨테이너끼리의 접속도 이번 구성에서는 껐다.
- 확인하지 못한 것: t3.xlarge에서의 시간과 메모리, 실제 배포.

## 로컬 확인 기록(2026-12-16 밤, 조사 체험까지 합친 뒤)

AWS에는 아직 배포하지 않았다. 같은 개인 PC에서 같은 방법으로 돌렸다(실습망 주소만 10.91).

- 재시드 12분(그중 시드 11분), 종료 코드 0. 결과 줄은 통과 93, 실패 0, 해당 없음 1. `[통과]` 줄은 99개. 비밀값은 시드 기록에 없다. 평상시 메모리 합계 약 9.0GB.
- 첫 화면의 "조사 시작"을 눌러 디스크 문제와 DB 로그 문제를 맡겼다. 외부 AI를 끈 상태라 규칙 판정과 사내 모델 요약이다. 두 건 모두 조치까지 이어서 눌렀다(파일 14개 2.0GB 삭제, 로그 사용률 86% → 10%).
- 나머지 다섯 문제도 API로 끝까지 조사시켰다(20~51초). 외부 AI를 끄면 나오는 조치가 적다: ERP 멈춤은 서비스 다시 시작(이 서버의 조치 서버는 못 한다), 낯선 프로그램은 서버 분리뿐이고, 훔친 계정·도면 메일·DNS는 바로 실행할 조치가 없다. 첫 화면 그림의 침입 경로와 차단 단추는 외부 AI로 조사했을 때의 모습이다.
- 고친 것: 외부 AI를 끄면 용량 기록을 조회하지 않아 조치 버튼이 나오지 않았다. 이제 용량 부족은 규칙 조사도 `rec.space`를 근거로 붙인다(`incident/run.py`의 `SPACE_BOOKS`).
- 확인하지 못한 것: 외부 AI를 켠 상태의 체험(이 구성), t3.xlarge에서의 시간, 실제 배포.

## 로컬 확인 기록(2026-12-17, 계정 잠금과 설정 되돌리기를 더한 뒤)

AWS에는 아직 배포하지 않았다. 개인 PC에서 실습망 주소만 10.91로 바꿔 `server/reseed.sh`를 돌리고, Caddy 주소로 들어가 화면에서 눌렀다. 외부 AI는 끈 채다.

- 재시드 12분, 종료 코드 0, 결과 줄은 통과 93, 실패 0, 해당 없음 1. 바로 앞에 23:53에 시작한 재시드는 실패했다(새 거래 흐름이 멈추고 비밀번호 설정 링크가 맞지 않음). 자정을 넘긴 때문으로 보이지만 원인을 따로 확인하지는 않았다. 자정에 걸치지 않게 돌린다.
- 새로 맡긴 조사: ERP(`erpconf`)와 DNS는 설정 되돌리기로 살아나 그림의 칸이 "복구 완료"로 바뀌었다.
- 옮겨 실은 기록: 훔친 계정은 계정 잠금, 주소 차단, 컴퓨터 분리 셋을 한 번에 실행해 세 칸이 모두 바뀌었다. 로그 백업은 86% → 10%, 파일 정리는 14개 2.0GB, 낯선 프로그램은 서버 분리로 바뀌었다. 도면 메일 실수는 조치할 것이 없다.
- 그 뒤 새 조사를 시작하면 잠금, 차단, 분리가 풀리고 화면도 조치 전으로 돌아갔다. 그래서 두 사람이 함께 보고 있으면 한 사람이 조사를 시작할 때 다른 사람이 한 조치도 풀린다.
- 고친 것: 외부 AI를 끄면 설정 변경 기록을 조회하지 않아 ERP 문제에서 "다시 시작"만 나오던 것.
- 확인하지 못한 것: 외부 AI를 켠 새 조사에서의 되돌리기, t3.xlarge에서의 메모리, 실제 배포.
