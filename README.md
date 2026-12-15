# 사내 인프라 구축·운영 실습: 서버 · 네트워크 · VDI · 메일 · 보안 · 백업

가상의 발전 기자재 제조사 **(가칭) 발전기자재 주식회사**의 사내 인프라를 혼자 세우고, **일부러 고장 내고 공격하며 동작을 확인한 기록**입니다.
그 위에서 업무 시스템 네 개(ERP·PMS·MES·그룹웨어 결재)가 돌고, AI 에이전트를 안전하게 들이는 통제 계층(AI 허브)이 있습니다.

**포트폴리오 9쪽: [PDF](docs/포트폴리오/포트폴리오.pdf) · 두 쪽 요약: [PDF](docs/포트폴리오-요약/요약.pdf)**

> 개인 PC와 개인 AWS 계정의 실습 환경입니다. 실무 운영이나 상용 장비(Cisco, VMware Horizon·Citrix 등) 경험이 아닙니다. 못 한 것은 각 README의 "한계"에 적었습니다.
> AI 코딩 도구(Claude Code)를 써서 만들었습니다.
> 실제 회사 이름이나 제품 코드는 쓰지 않았습니다. 업무 시스템은 같은 업종에 공급된 제품들(K-System Ace, Project Plan, K-System MES·GW)의 **공개된 구조**를 본떴습니다(`docs/설계/00-전체-계획서.md`).

## 인프라 운영

| 업무 | 한 일 | 확인한 결과(2026-12) | 어디 |
|---|---|---|---|
| 서버 | Windows Server 2022, Active Directory. 부서 OU, 비밀번호·잠금, 관리 계정 분리, 헬프데스크 위임, 그룹 정책, 계정 복구 | 21/21. 위임받은 계정이 스스로 관리자가 되려는 시도 거절, 지운 계정이 그룹·비밀번호까지 복구 | [plant/adlab](plant/adlab/README.md) |
| 서버 감시 | Prometheus·Grafana로 Windows·Linux 서버의 자원과 AD 서비스 감시, 경보 규칙 | AD 서버의 서비스를 실제로 멈추자 64초 뒤 경보, 되살리면 풀림 | [plant/ops/monitoring](plant/ops/monitoring/README.md) |
| 네트워크 | 구역 방화벽(기본 차단) | 허용 50건만 열리고 444건 막힘 | [plant/netlab](plant/netlab/README.md) |
| 네트워크 이중화 | VLAN·트렁크·LACP·RSTP, VRRP, OSPF·BFD, 회선 둘 | 22/22. 장애 열 가지의 끊긴 시간: 코어 전원 꺼짐 0.6~0.7초, 통신사 안쪽이 죽음 0.7초, 선이 붙은 채 먹통 3.4~4.9초 | [plant/corelab](plant/corelab/README.md) |
| VDI | 표준 이미지로 데스크톱 세 대. AD + 2단계 인증, 자동 배정, 로그아웃하면 초기화, 이미지 교체·되돌리기 | 29/29. 로그아웃 약 9초 뒤 새 데스크톱, 교체 중에도 쓰는 사람은 끊기지 않음 | [plant/vdilab](plant/vdilab/README.md) |
| 메일 | 사내 중계, SPF·DKIM·DMARC, 지연·반송 감시 | 7/7. 사내 도메인 사칭·중계 남용 거절 | [plant/netlab](plant/netlab/README.md), [plant/ops](plant/ops/README.md) |
| 보안·감시 | 서버·방화벽·메일·원격 접속을 주기로 점검해 경보, 모니터링 화면, 아침 점검 | 공격·설정 실수 여섯 가지가 모두 나옴. 가장 높은 경보는 수집 57초 뒤 메일 | [plant/ops](plant/ops/README.md) |
| 자료 유출 방지 | 회사 밖으로 나가는 메일의 첨부를 열어 대외비·개인정보를 찾고, 승인된 반출만 내보냄(직접 만든 메일 DLP 실습. 상용 제품 아님) | 48/48. 이름을 바꾸거나 일부만 붙인 문서도 막고, 검사 서버가 죽으면 메일을 내보내지 않음 | [plant/netlab/dlp](plant/netlab/dlp/README.md) |
| 백업 | SQL Server 다섯 DB의 전체·차등·로그 백업(AES-256), 별도 인스턴스 복구 시험 | 다섯 DB 모두 복구, 표 행 수 차이 0 | [plant/ops](plant/ops/README.md), [실연동 점검 4.7](plant/docs/실연동-점검.md) |
| 클라우드 | AWS를 Terraform과 GitHub Actions(장기 키 없음)로 배포 | 배포 뒤 점검 23/23 | [plant/infra](plant/infra/README.md), [plant/showcase](plant/showcase/README.md) |

폴더마다 있는 "만들면서 걸린 것"에 증상 → 원인 → 조치를 적었습니다. 예: 끊김 0초로 나온 장애 시험이 가짜였던 것, 고장보다 복구가 더 오래 끊긴 것(12.6초 → 약 1초), 로그인도 안 되는 데스크톱이 "준비됨"이라고 한 것.

## AI 통제 계층

보여 주려는 것은 AI가 얼마나 똑똑한지가 아닙니다. 에이전트가 늘어나도 설치·권한·자료 등급·승인·기록을 **한 곳에서 강제하는 구조**를, 적은 인원이 운영할 수 있는지입니다.

| 무엇 | 어디 |
|---|---|
| 구성도, 통제마다 **강제하는 곳 · 시험 · 실측 기록**, 아직 설계상인 것 | [docs/AI-계층-통제와-증거.md](docs/AI-계층-통제와-증거.md) |
| 설계(개요·위협 모델 / 허브와 게이트웨이 / 읽기 경로와 에이전트 / 인프라와 백업 / 사내 모델 / 망·메일·원격 접속·서버·VDI) | [docs/설계/50-AI/](docs/설계/50-AI/) |
| 네 업무 시스템 설계(ERP·PMS·MES·그룹웨어, 연동 계약) | [docs/설계/](docs/설계/) |
| 실제로 띄워 돌려 본 기록(연동, SQL Server, 백업·복구, 사내 모델, 시연 절차 전체) | [plant/docs/실연동-점검.md](plant/docs/실연동-점검.md) |

### 통제 계층의 다섯 가지 약속

1. **에이전트는 아무것도 직접 만지지 않는다.** 시스템 연동 키·DB·모델 자격 증명이 없고, 모델에 보낼 수 없는 값(발주처 자료 번호, 실명·사번)은 애초에 받지 않는다.
2. **읽기는 자동, 쓰기는 사람 승인 뒤.** 계정 잠금 해제 같은 변경은 다음을 모두 거친 뒤에만 이뤄집니다.
   - 직원이 직접 요청한다(확인 버튼 + 메일 인증번호).
   - 다른 IT 담당자가 2단계 인증을 거쳐 승인한다.
   - 실행 키를 가진 **별도 프로세스**가 실행한다.
3. **모델이 속아도 피해가 제한된다.** 메일·경보 속 지시문은 모델의 판단이 아니라 구조로 막는다(쓰기 도구 없음, 고정 수신자, 링크 제거).
4. **자료 등급으로 경로가 갈린다.** 통제기술·발주처 제공 자료는 어떤 모델로도 가지 않는다. 대외비는 **사내 추론 서버의 모델**로만 간다. 그 모델은 반입 심사(공식 출처·해시 대조·사내 변환·라이선스·시험·2인 승인)를 거친 것만 쓴다.
5. **모든 판단이 기록되고, 고치면 드러난다.** 해시 사슬 감사 기록의 기준점(앵커)은 허브가 손댈 수 없는 백업 구역에 있다.

## 구성

```
plant/
  adlab/                 Windows Server 2022와 Active Directory (가상머신)
  netlab/                구역 방화벽, 메일 인증, 원격 접속 게이트웨이 (Docker)
  corelab/               스위치·게이트웨이·회선 이중화와 장애 시험 (Docker)
  vdilab/                가상 데스크톱 풀 (가상머신)
  ops/                   백업 서버(plantbackup), 운영 수집기(plantcollect), 사내 메일 중계, 서버 감시(monitoring: Prometheus·Grafana)
  infra/ showcase/       AWS Terraform·SCP, 시연 서버
  erp/ pms/ mes/ gw/     네 업무 시스템 (FastAPI + React, SQL Server 또는 SQLite) 8100·8200·8300·8400
  hub/                   AI 허브: 에이전트 등록·설치·토큰, LLM 게이트웨이, 승인 게이트·실행기, 감사, 모니터링 화면  8500
  agents/                아침 점검(매일 07:30, 읽기 전용) 9510, 계정 헬프데스크(본인 계정만, 변경은 승인 뒤) 9520, 경보 조사(모델이 볼 기록을 스스로 골라 원인을 찾음, 조치는 사람) 9530
  common/ ui/            네 시스템 공용 파이썬 패키지와 화면 부품
  tools/ docs/           짝짓기·실연동 점검·시연 스크립트와 기록
docs/                    설계서, 통제와 증거, 포트폴리오 요약
```

## 실행

인프라 실습은 폴더마다 README의 "실행"을 따릅니다(`netlab` → `adlab` → `vdilab` 순서. `corelab`은 따로 돕니다). 업무 시스템과 허브는 `uv`로 돕니다. 시스템별 명령은 각 README(`plant/hub/README.md` 등)와 `plant/docs/실연동-점검.md` 1절에 있습니다.

```powershell
# 다섯 시스템 시연 절차 전체(준비 → 다음 날 → 아침 점검 → 헬프데스크 잠금 해제)를 한 번에. 약 8분.
# 전제: Docker의 SQL Server 둘(운영·복구 시험)과 메일 중계·메일함, 사내 추론 서버(127.0.0.1:8600)가 떠 있을 것
python plant/tools/live_ai_demo.py
# 각 시스템 시험
cd plant/hub/backend; uv run pytest
```

- 사내 모델 시연에는 llama.cpp `llama-server`와 반입한 모델 파일이 필요합니다(저장소에 넣지 않습니다). 절차는 `plant/hub/README.md`의 "사내 모델 경로 (04)"를 따릅니다.
- SQL Server·메일 중계는 Docker 컨테이너로 띄웁니다(`plant/ops/README.md`).

---

## (이전) 온웍스 에이전트 허브 — 부트캠프 프로젝트

`groupware/`, `agents/`는 앞선 부트캠프 프로젝트입니다. 가상 핀테크 회사 **가람페이**의 사내 그룹웨어 **온웍스**와, 그 안의 에이전트 허브·업무 에이전트들입니다.
작업 규칙은 `CLAUDE.md`에 있습니다.

```powershell
cd groupware/backend
uv sync
uv run onworks reset
uv run onworks serve      # http://127.0.0.1:8000 (비밀번호 onworks1234), API 문서 /docs
```

| 문서 | 내용 |
|---|---|
| [docs/온웍스-연동-가이드.md](docs/온웍스-연동-가이드.md) | 에이전트 개발자용: 앱 등록, 토큰, `X-User-Id`, 봇·웹훅 |
| [docs/가람페이-회사-설정.md](docs/가람페이-회사-설정.md) | 조직도, 데모 인물, 결재선 규칙 |
| [groupware/README.md](groupware/README.md) | 그룹웨어 실행·구조·설정 |
| [agents/README.md](agents/README.md) | 에이전트 폴더 규칙 |
