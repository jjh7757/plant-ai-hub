# plant/netlab — 망 분리·방화벽, 메일 인증, 원격 접속 실습 환경

설계와 한계는 `docs/설계/50-AI/05-망-메일-원격접속.md`. **실제 장비나 상용 VDI가 아니다.** 구역은 Docker 브리지, 방화벽은 nftables 컨테이너, 원격 접속은 Apache Guacamole + 리눅스 데스크톱이다.

## 구성

```
밖(outside)  attacker          ─┐
DMZ          mx(수신·검사), remote(원격 접속 게이트웨이)
VDI          desktop            │
사용자 pc · 공장 pop             ├─ 모든 구역 간 통신은 fw(nftables, 기본 차단)를 지난다
업무 서버    app, db, relay(메일 중계), dns
AI 허브 aihub · 백업 backupsrv · 관리 jump · 사내 추론 llm
                               ─┘
```

`app`·`db`·`aihub` 등은 포트만 여는 대역 서버다. 흐름 규칙을 확인하는 용도이며 ERP가 도는 것이 아니다.

| 파일 | 내용 |
|---|---|
| `lab.toml` | 구역·서버·허용 흐름의 **원본**(흐름마다 사유) |
| `tools/gen.py` | `compose.yaml`, `fw/nftables.conf`, DNS 레코드, 키·비밀값 생성 |
| `tools/verify.py` | 모든 서버 → 다른 구역의 모든 포트를 시도해 `lab.toml`과 대조 |
| `tools/verify_mail.py` | SPF·DKIM·DMARC 통과, 사칭·중계 남용 거절 |
| `tools/verify_remote.py` | 2단계 인증, 데스크톱 화면, 녹화 |

## 실행

```powershell
cd plant/netlab
python tools/gen.py
docker compose --env-file .secrets/lab.env up -d --build
python tools/verify.py
python tools/verify_mail.py
python tools/verify_remote.py
docker compose --env-file .secrets/lab.env down -v   # 끝낼 때
```

- 원격 접속 화면: http://127.0.0.1:8088/ (계정 `ext01`, 비밀번호는 `.secrets/lab.env`의 `GUAC_USER_PASSWORD`)
- 수신 메일함: http://127.0.0.1:8026/
- `verify_remote.py`가 시험 계정의 TOTP를 등록해 비밀을 `.secrets/totp`에 둔다. **휴대전화 인증 앱으로 시연하려면** `down -v` 뒤에 `up` 하고, 스크립트보다 먼저 브라우저에서 로그인해 QR을 찍는다.
- 방화벽 차단 기록: `docker compose --env-file .secrets/lab.env exec fw tail /var/log/fw/drops.log`

## 직접 해 볼 것

1. `lab.toml`에서 F07(백업 → DB)을 지우고 `gen.py` → `up -d --force-recreate fw` → `verify.py`. 무엇이 실패하는지, 차단 기록에 어떻게 남는지 본다. 되돌린다.
2. `.generated/dnsmasq.conf`의 SPF에서 중계 주소를 바꾸고 `restart dns` → `verify_mail.py`. DKIM이 살아 있으면 DMARC는 왜 통과하는지 설명해 본다.
3. 수신 서버 로그(`logs rspamd`)에서 거절된 메일 한 통의 판정 항목을 읽는다.

## 만들면서 걸린 것

| 증상 | 원인 | 조치 |
|---|---|---|
| 방화벽을 거치는 통신이 전부 끊김 | Docker 브리지의 격리 규칙이 다른 대역으로 가는 패킷을 버림 | 브리지를 `gateway_mode_ipv4: nat-unprotected`, 마스커레이드 끔 |
| 수신 서버가 정상 메일까지 `Client host rejected` | Postfix 이미지 기본값이 `mynetworks` 밖을 모두 거절. 처음 시험은 사칭 거절이 "통과"로 나왔으나 사유가 틀렸다 | 수신 서버만 client·sender 제한 해제, 검증은 거절 **사유**까지 확인 |
| 사칭 메일이 그대로 도착 | rspamd가 10.x 대역을 내부 발신으로 보고 SPF·DMARC를 건너뜀(`LOCAL_OUTBOUND`). `local.d`의 목록은 기본값에 합쳐짐 | `override.d`에서 `local_addrs`를 루프백으로 덮어씀 |

## 실측

2026-12-13, 이 PC(Docker Desktop, WSL2). 볼륨·비밀값을 모두 지우고 처음부터 다시 만든 결과.

| 검증 | 결과 |
|---|---|
| `verify.py` | 허용 36건 열림, 차단 202건 막힘, 실패 0. 서버 컨테이너는 경로 변경 불가, 차단 기록 남음 |
| `verify_mail.py` | 7/7. 정상 발신 SPF·DKIM·DMARC pass, 사칭 2종은 `DMARC_POLICY_REJECT`로 거절, 중계 남용·직접 접속 거절 |
| `verify_remote.py` | 6/6. 기본 계정 거부, 2단계 인증, 데스크톱 화면 수신, 녹화 파일 |
