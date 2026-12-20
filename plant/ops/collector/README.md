# plantcollect — 운영 수집기

점검·기록·시스템 그래프를 만들어 AI 허브로 보낸다. 점검 열한 가지와 설정은 `../README.md` 1절과 `plantcollect/config.py`, 기록(IF-AI-25)은 `plantcollect/records.py` 머리말에 있다.

```powershell
cd plant/ops/collector
uv run pytest
uv run --env-file ../../netlab/.generated/collector.env plantcollect once --dry-run
```

## 시스템 그래프 `graph`

정의 파일에서 구성 그래프 한 판을 만들어 허브(IF-AI-29)에 싣는다. 설계: `docs/설계/50-AI/10-시스템-그래프.md`, 코드: `plantcollect/graph.py`(표준 라이브러리만).

```powershell
uv run --env-file ../../netlab/.generated/collector.env plantcollect graph build --demo --out $env:TEMP\sysgraph.json
uv run --env-file ../../netlab/.generated/collector.env plantcollect graph check
uv run --env-file ../../netlab/.generated/collector.env plantcollect graph push $env:TEMP\sysgraph.json
```

| 명령 | 하는 일 |
|---|---|
| `graph build [--out 파일] [--demo]` | 원본 파일만 읽어 판을 만든다(허브·Docker·키 불필요). `--out`이 없으면 `PLANTCOLLECT_DATA_DIR`의 `sysgraph.json`. `--demo`는 "꾸민 망의 그래프"라는 표시(시연 전용 공급자에는 이 표시가 있는 판만 보인다). 노드·엣지 수와 해시 앞 12자를 보여 주고, 건너뛴 연동 계정은 알림으로 적는다 |
| `graph check` | 보충 정의(`sysgraph.toml`)의 근거 파일 해시를 지금 값과 견준다. 다르면 새 해시를 보여 준다(다시 확인한 뒤 `checked`를 고친다) |
| `graph push [파일]` | 판을 `POST /if/v1/hub/ops/graph`로 보낸다(계정 `ops-to-hub`, 서명 v2, `ifkey input`으로 넣은 키). 보내기 전에 해시가 내용과 맞는지 본다. 받은 판은 허브에서 `대기`이고 사람이 적용해야 조회에 쓰인다 |

원본의 자리는 환경 변수로 준다(실습망에서는 `netlab/tools/gen.py`가 `collector.env`에 적는다).

| 환경 변수 | 원본 |
|---|---|
| `PLANTCOLLECT_GRAPH_LAB` | `lab.toml` — 구역·서버·허용 흐름 |
| `PLANTCOLLECT_GRAPH_EXTRA` | `sysgraph.toml` — 보충 정의. 줄마다 근거 파일과 그 해시 |
| `PLANTCOLLECT_GRAPH_ACCOUNTS` | 연동 계정 목록 파이썬 파일들(쉼표). `ast`로 상수만 읽고 실행하지 않는다 |
| 수집 설정(`FW_CONTAINER`·`REMOTE_*`·`REC_*`·`DLP_CONTAINER`·`SERVICES`) | 수집 범위와 업무 시스템. 이름만 읽고 경로·컨테이너 이름은 버린다 |

- `graph_hash`는 `generated_at`을 뺀 정규 JSON(키 정렬, 구분자 공백 없음, `ensure_ascii=False`)의 SHA-256이다. 같은 원본이면 언제 만들어도 같다. 원본 해시는 줄 끝을 `\n`으로 맞춘 뒤 잰다.
- 판을 만들지 않는 경우: 보충의 근거 해시가 다름, 보충의 설정 이름이 수집 설정에 없음, 운영 칸 규칙(`^[\w가-힣.:/@\-]{1,100}$`) 위반, 자유글(`why`)에 의심 낱말·주소, 정의와 맞지 않는 이름·포트. 만들지 못하면 까닭을 모두 보여 준다.
- 의심 사전(`SUSPECT_WORDS`와 주소 정규식)은 허브 `tl/route.py`의 것을 복사했다(수집기는 허브를 불러 쓰지 않는다). `tests/test_graph.py`가 두 파일을 견준다.
- 시험(`tests/test_graph.py`)은 같은 원본의 같은 해시, 허용 흐름과 `fw/nftables.conf`의 accept 줄, 수집 범위와 `collector.env`, 수집하지 않는 서버 열 대, 생성 실패 조건, 생성 도구가 여는 파일 고정, `netlab/sysgraph-forbidden.txt`의 금지 낱말, push의 서명·경로·본문을 본다.

## 시연 서버의 수집 설정

저장소 기본값(`plantcollect/config.py`의 `DEFAULT_SERVICES` 등)은 개발 PC 기준이라 서버 점검과 에이전트 생존 확인이 꺼져 있다. 시연 서버(`plant/showcase/docker-compose.yml`의 `collector`)만 아래를 켠다(AI 23 1절).

| 환경 변수 | 시연 서버 값 | 까닭 |
|---|---|---|
| `PLANTCOLLECT_HOSTS` | `showcase=http://node-exporter:9100/metrics` | 같은 compose의 `node-exporter`(파드 망, 바깥 포트 없음). 수집기는 파드의 이름공간을 쓰므로 서비스 이름으로 닿는다 |
| `PLANTCOLLECT_SERVICES` | 기본 다섯에 `ops-morning`(9510)·`helpdesk`(9520)·`incident`(9530)의 `/health` | 셋은 시연 서버에서 늘 떠 있다. 이름표(`LABELS`)는 한국어 이름이다 |
| `PLANTCOLLECT_SERVICES`(DB 생존 확인) | 위 목록에 `erp-db`·`pms-db`·`mes-db`·`gw-db`·`hub-db`(각 `/health/db`, PMS는 `/api/v1/pms/health/db`) | DB까지 묻는 생존 확인(AI 25 2.3절). 코드 변경 없이 기존 서비스 점검이 본다(200이 아니면 상, 2회 연속) |
| `PLANTCOLLECT_MAIL_PROBE` | `smtp=127.0.0.1:1025,to=monitor-probe@garampower.example,api=http://127.0.0.1:8025` | 메일 왕복(AI 25 2.4절). 같은 파드의 mailpit에 시험 메일을 보내고 다음 주기들에서 찾아 지운다(보낸 지 60초가 지나도 없으면 못 닿음). mailpit 조회·삭제 API에는 인증이 없다. 시험 메일은 `PLANTCOLLECT_MAIL_PROBE_EVERY_SEC`(기본 900초)마다 한 통이고, 시연 서버의 10초 주기(`EVERY_SEC`)는 찾기에만 쓴다 |
| `PLANTCOLLECT_HOST_SERVICES` | (넣지 않음) | 시연 서버에는 AD(windows_exporter)가 없다. 쓰는 법은 `../README.md` 1절 |
| `PLANTCOLLECT_REC_FILES` | 기존 `erp/erp-api`에 `pms/pms-api`·`mes/mes-api`·`gw/gw-api`를 더함 | 로그 볼륨의 `pms.log`·`mes.log`·`gw.log`(`plant/showcase/lab/logrun.py`가 적는다) |
| `PLANTCOLLECT_CERTS` | 장비가 켜졌을 때만 `remote=/run/gear-certs/remote.crt,mx=…/mx.crt,partner=…/partner.crt` (AI 24 3.3절) | 볼륨 `gear-pubcerts`는 `gear-init`이 만든 **공개 인증서 사본**이다(열쇠 `.key`는 두지 않는다). 수집기에는 이 볼륨만 읽기 전용으로 붙는다. 수집기는 파드 망(internal)에서 장비 망에 닿지 못하므로 `tls://`가 아니라 파일로 본다. 장비가 꺼진 서버(`GEAR_ON` 없음)는 빈 값이라 점검하지 않는다. 바깥 HTTPS(Caddy)는 파드 망 이름 `caddy`로 닿으므로 `SHOWCASE_CERT_CADDY`(사이트 이름)를 정하면 `caddy=tls://caddy:443@<이름>`을 더한다(기본은 안 넣음: 로컬 `http://` 구성에는 인증서가 없어 거짓 경보가 난다) |
