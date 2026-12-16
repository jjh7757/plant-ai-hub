# plant/netlab — 망 분리·방화벽, 메일 인증, 원격 접속 실습 환경

설계와 한계는 `docs/설계/50-AI/05-망-메일-원격접속.md`. 업무 서버 구역에는 Windows Server 도메인 컨트롤러(`plant/adlab`)가, VDI 구역에는 데스크톱 풀(`plant/vdilab`)이 붙는다. 꺼져 있으면 검증이 건너뛰고 그렇다고 적는다. VLAN·스위치·회선 이중화는 `plant/corelab`에서 따로 다룬다. **실제 장비나 상용 VDI가 아니다.** 구역은 Docker 브리지, 방화벽은 nftables 컨테이너, 원격 접속은 Apache Guacamole + 리눅스 데스크톱이다.

## 구성

```
밖(outside)  attacker, partner(협력사 메일 서버) ─┐
DMZ          mx(수신·검사), remote(원격 접속 게이트웨이, TLS)
VDI          desktop, 풀(vdilab)│
사용자 pc · 공장 pop             ├─ 모든 구역 간 통신은 fw(nftables, 기본 차단)를 지난다
업무 서버    app, db, relay(메일 중계), dns
AI 허브 aihub · 백업 backupsrv · 관리 jump · 사내 추론 llm
                               ─┘
```

`app`·`db`·`aihub` 등은 포트만 여는 대역 서버다. 흐름 규칙을 확인하는 용도이며 ERP가 도는 것이 아니다.

| 파일 | 내용 |
|---|---|
| `lab.toml` | 구역·서버·허용 흐름의 **원본**(흐름마다 사유) |
| `tools/gen.py` | `compose.yaml`, `fw/nftables.conf`, DNS 레코드, 키·인증서·비밀값 생성 |
| `tools/verify.py` | 모든 서버 → 다른 구역 서버의 TCP 포트(`lab.toml`에 적은 것 + 실제로 열려 있는 것)를 시도해 `lab.toml`과 대조. 컨테이너 권한, 방화벽 우회, 출발지 위조, 차단 기록도 확인. 같은 구역 안은 보지 않는다 |
| `tools/verify_mail.py` | SPF·DKIM·DMARC 통과, 사칭·중계 남용 거절 |
| `tools/attack.py` | 공격 넷(포트 탐색·출발지 위조·사칭 메일·비밀번호 추측)과 설정 실수 둘(규칙 누락·SPF 오류)을 흉내 낸다. 이름을 적으면 `bad-dmarc`(SPF·DKIM을 함께 틀림), `breach`(비밀번호를 여러 번 틀린 뒤 로그인하고 데스크톱에서 안을 훑음)도 한다. 자료 유출 사고 넷도 이름으로 한다: `dlp-stolen`(계정 도용) `dlp-mistake`(주소 오타) `dlp-evade`(우회) `dlp-approved`(승인된 반출) |
| `tools/verify_dlp.py` | 자료 유출 방지(DLP): pc 에서 실제로 메일을 보내 판정 표의 모든 줄·사내끼리·이름을 바꾼 문서·일부만 붙인 문서·통제기술·검사 서버를 끈 경우·압축 폭탄·DKIM 서명·협력사에 정말 안 갔는지를 확인(약 1분 반) |
| `dlp/` | 메일 DLP 검사 서버(milter)·정책·등록 문서 지문·반출 승인·시험. 설명은 `dlp/README.md` |
| `tools/live_check.py` | 위의 일을 벌이고 운영 수집기 → 허브 → 상 경보 메일, 아침 점검 브리핑에 나오는지 확인(약 4분) |
| `tools/verify_remote.py` | TLS, 2단계 인증, 데스크톱 화면, 녹화 |
| `sysgraph.toml` | 시스템 그래프의 **보충 정의**(평소 프로세스 꼴·저장 위치·통제 낱말). 줄마다 근거 파일과 그 해시. 아래 "시스템 그래프" 절 |
| `sysgraph-forbidden.txt` | 그래프(판)에 있으면 안 되는 낱말(사고 이름·답이 되는 낱말). 수집기 시험이 대조한다 |

## 실행

```powershell
cd plant/netlab
python tools/gen.py
docker compose --env-file .secrets/lab.env up -d --build --wait   # 다 뜰 때까지 기다린다
python tools/verify.py
python tools/verify_mail.py
python tools/verify_remote.py
docker compose --env-file .secrets/lab.env down -v   # 끝낼 때
```

- 원격 접속 화면: https://127.0.0.1:8443/ (자체 서명 인증서라 브라우저가 경고한다. 계정 `ext01`, 비밀번호는 `.secrets/lab.env`의 `GUAC_USER_PASSWORD`)
- 수신 메일함: http://127.0.0.1:8026/
- 협력사(partner) 수신함: http://127.0.0.1:8027/ — 회사 밖으로 나간 메일이 도착하는 곳. DLP 가 막은 메일은 여기에 없다
- `verify_remote.py`가 시험 계정의 TOTP를 등록해 비밀을 `.secrets/totp`에 둔다. **휴대전화 인증 앱으로 시연하려면** `down -v` 뒤에 `up` 하고, 스크립트보다 먼저 브라우저에서 로그인해 QR을 찍는다. 이때는 스크립트가 비밀을 모르므로 `verify_remote.py`가 실패한다. 둘 다 하려면 스크립트를 먼저 돌리고 `.secrets/totp`의 값을 인증 앱에 손으로 넣는다.
- 방화벽 차단 기록: `docker compose --env-file .secrets/lab.env exec fw tail /var/log/fw/drops.log`(출발지 위조는 `spoof.log`)
- 감시까지 보기(허브·ERP를 시험용 SQLite로 잠깐 띄운다. 포트 8100·8500·9510이 비어 있어야 한다. `plant/docker-compose.yml`의 메일 중계가 떠 있으면 실제 메일 도착까지 본다):

```powershell
cd plant/agents/ops_morning
uv run python ../../netlab/tools/live_check.py
```

## 자료 유출 방지(DLP) — 메일 한 길

직원 PC(`user`)와 가상 데스크톱(`vdi`)이 `relay:587` 로 보낸 메일 중 회사 밖으로 나가는 것을 relay 의 milter(`dlp` 컨테이너)가 열어 보고 허용·차단·보류한다. 나가는 메일은 `partner:25`(밖의 협력사 메일 서버, TLS)로, 안쪽 도메인은 전처럼 `mx` 로 간다. 순서는 DLP → DKIM 서명이다. 검사 서버가 죽으면 메일은 나가지 않는다(`tempfail`). 설계는 `docs/설계/50-AI/07-자료-유출-방지.md`, 실행·한계는 `dlp/README.md`. **실습이며 상용 DLP가 아니다.**

```powershell
cd plant/netlab
python tools/gen.py ; docker compose --env-file .secrets/lab.env up -d --build --wait   # 흐름 F21·F22 를 더했으니 fw 도 다시 만든다: up -d --force-recreate --wait fw
python tools/verify_dlp.py                          # 실제로 메일을 보내 확인
python tools/attack.py dlp-mistake dlp-evade dlp-approved   # 사고 재현(dlp-stolen 은 breach 를 하므로 6분쯤)
docker compose --env-file .secrets/lab.env logs dlp         # 판정 기록(JSON 한 줄)
cd dlp ; uv run pytest -q                                   # Docker 없는 단위 시험
```

수집기 설정(`.generated/collector.env`)에는 `PLANTCOLLECT_DLP_CONTAINER=netlab-dlp-1` 이 더해진다. 판정 줄이 일반 로그로 이중으로 들어가지 않게 기록 컨테이너 목록(`PLANTCOLLECT_REC_CONTAINERS`)에는 `dlp` 를 넣지 않았다. 정책·승인 파일(`dlp/policy.toml`·`approvals.toml`)의 바뀐 줄은 설정 기록으로 보낸다.

## 시스템 그래프(AI 50-AI/10)

경보 조사 모델이 "어느 서버가 어디에 닿는가, 평소 무엇이 떠 있는가, 무엇을 어디에 저장하는가, 무엇을 모으지 않는가"를 조회로 확인하게, 이 폴더의 정의 파일에서 그래프 한 판을 만든다. 만드는 쪽은 운영 수집기(`plant/ops/collector`)다.

- 원본: `lab.toml`(구역·서버·허용 흐름), `sysgraph.toml`(보충), 수집 설정(`.generated/collector.env`), 연동 계정 목록(`plant/tools/pair_systems.py`, 허브 `s170_if_accounts.py`).
  `gen.py`가 `collector.env`에 원본 자리 세 줄(`PLANTCOLLECT_GRAPH_LAB`·`_EXTRA`·`_ACCOUNTS`)을 함께 적는다.
- `sysgraph.toml`의 줄마다 `source`(근거 파일, 저장소 뿌리 기준)와 `checked`(그 파일의 SHA-256, 줄 끝을 `\n`으로 맞춘 값)가 있다. 근거 파일이 바뀌면 판을 만들지 않는다.
  다시 확인한 뒤 `checked`를 고친다: `uv run --directory ../ops/collector --env-file .generated/collector.env plantcollect graph check`가 바뀐 파일의 새 해시를 보여 준다.
  `lab.toml`·`gen.py`·`serve.sh`(대역 서버의 `nc` 꼴)·`docs/설계/50-AI/05·07`이 근거다.
- 사고에 대한 말과 시험 답이 될 말은 쓰지 않는다. 운영 칸(이름·낱말)에는 공백과 특수문자를 쓰지 않는다(허브 규칙). 자유글은 흐름의 `why`뿐이고 의심 낱말·주소가 있으면 판이 만들어지지 않는다.
- 평소 프로세스는 대역 서버(`node`)만 넣었다. 다른 종류는 실습망에서 `docker top` 목록을 확인한 뒤에 넣는다(설계 12절).
- `sysgraph-forbidden.txt`는 사고 이름·재현 도구의 값·정답 낱말이다. `attacker`·`dns`는 `lab.toml`에 이미 있는 서버 이름이라 뺐고 그 까닭이 파일에 적혀 있다.

```powershell
cd plant/ops/collector
uv run --env-file ../../netlab/.generated/collector.env plantcollect graph build --demo --out $env:TEMP\sysgraph.json   # 파일만 읽는다. 허브·Docker 불필요
uv run --env-file ../../netlab/.generated/collector.env plantcollect graph push $env:TEMP\sysgraph.json                # 허브 IF-AI-29(`ops-to-hub` 키 필요)
```

## 직접 해 볼 것

아래 `up`·`restart`·`logs`는 모두 `docker compose --env-file .secrets/lab.env` 뒤에 붙인다.

1. 설정과 정의가 어긋난 경우: `fw/nftables.conf`에서만 F07(백업 → DB) 줄을 지우고 `up -d --force-recreate --wait fw` → `verify.py`. `db:445`·`db:1433` 두 건이 실패하고 차단 기록에 남는다. `gen.py`를 다시 돌리고 `fw`를 다시 만들어 되돌린다.
   이번에는 `lab.toml`에서 F07을 지우고 `gen.py`부터 똑같이 해 본다. 백업이 끊겼는데도 **실패 0**이다. 검증의 기대값이 `lab.toml`이기 때문이다. 정의의 검토가 왜 따로 필요한지 설명해 본다.
2. `.generated/dnsmasq.conf`의 SPF에서 중계 주소를 바꾸고 `restart dns` → `verify_mail.py`. SPF만 실패하고 DKIM·DMARC는 통과한다. DKIM이 살아 있으면 DMARC는 왜 통과하는지 설명해 본다. `gen.py` → `restart dns`로 되돌린다.
3. 수신 서버 로그(`logs rspamd`)에서 거절된 메일 한 통의 판정 항목을 읽는다.
4. `python tools/attack.py scan`을 돌리고 수집기를 `--dry-run`으로 돌린다(명령은 `plant/ops/README.md`). 왜 사내에서 나온 탐색이 밖에서 온 것보다 심각한지, `no-rule`은 공격이 아닌데 왜 알려야 하는지 설명해 본다.

## 만들면서 걸린 것

| 증상 | 원인 | 조치 |
|---|---|---|
| 방화벽을 거치는 통신이 전부 끊김 | Docker 브리지의 격리 규칙이 다른 대역으로 가는 패킷을 버림 | 브리지를 `gateway_mode_ipv4: nat-unprotected`, 마스커레이드 끔 |
| 수신 서버가 정상 메일까지 `Client host rejected` | Postfix 이미지 기본값이 `mynetworks` 밖을 모두 거절. 처음 시험은 사칭 거절이 "통과"로 나왔으나 사유가 틀렸다 | 수신 서버만 client·sender 제한 해제, 검증은 거절 **사유**까지 확인 |
| 사칭 메일이 그대로 도착 | rspamd가 10.x 대역을 내부 발신으로 보고 SPF·DMARC를 건너뜀(`LOCAL_OUTBOUND`). `local.d`의 목록은 기본값에 합쳐짐 | `override.d`에서 `local_addrs`를 루프백으로 덮어씀 |
| 막힌 구역에 패킷이 도착(검토에서 발견) | Docker 기본 권한 `NET_RAW`로 방화벽 대신 브리지 주소(.1)에 프레임을 직접 보낼 수 있음. 경로를 못 바꾸는 것만으로는 부족했다 | 서비스 컨테이너에 `cap_drop: [NET_RAW]`, `verify.py`가 권한과 우회를 시험 |
| 서비스가 덜 떴는데 "막힘"이 통과로 셈해짐 | 열려 있지 않은 포트는 방화벽이 없어도 연결되지 않음 | 적은 포트가 실제로 열려 있는지부터 확인, `up --wait` |
| 로그에 가짜 "로그인 성공" 줄을 쓸 수 있음 | Guacamole이 로그인 계정명의 줄바꿈을 그대로 로그에 적음 | 수집기는 성공을 DB의 접속 이력에서 읽는다 |

## 실측

2026-12-13에 도메인 컨트롤러와 흐름 F16~F18을 더한 뒤: `verify.py` 허용 45건 열림, 차단 397건 막힘, 실패 0. 아래 표는 더하기 전 처음부터 만든 결과다.

2026-12-13, 이 PC(Docker Desktop, WSL2). 볼륨·비밀값을 모두 지우고 처음부터 다시 만든 결과.

| 검증 | 결과 |
|---|---|
| `verify.py` | 허용 36건 열림, 차단 296건 막힘, 실패 0. 서비스 컨테이너의 경로 변경·방화벽 우회 불가, 출발지 위조 버림, 방화벽 자체 접속 불가, 차단 기록 남음. 위조 검사 규칙을 일부러 지우면 실패로 잡힌다 |
| `verify_mail.py` | 7/7. 정상 발신 SPF·DKIM·DMARC pass, 사칭 2종은 `DMARC_POLICY_REJECT`로 거절, 중계 남용·직접 접속 거절 |
| `verify_remote.py` | 7/7. 평문 HTTP 거부(인증서 검사를 켠 채 접속), 기본 계정 거부, 2단계 인증, 데스크톱 화면 수신, 녹화 파일 |
| `live_check.py` | 모두 통과. 상 경보(사내 탐색)는 수집 57초 뒤 메일함에 한 통, 다음 주기에 다시 보내지 않음. 여섯 가지가 브리핑에 나옴(상 1·중 4·하 1), 숫자 요약 세 줄, 조용해지면 복구. 모델은 stub |
