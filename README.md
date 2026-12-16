# 제조사 사내 AI 통제 계층과 인프라 실습

가상의 발전 기자재 제조사 **(가칭) 발전기자재 주식회사**를 혼자 세운 실습 저장소입니다.

- **AI 허브**: 사내 업무 시스템에 AI 에이전트를 들일 때 설치·권한·자료 등급·승인·기록을 한 곳에서 강제하는 통제 계층
- **에이전트 넷**: 아침 점검, 계정 헬프데스크, 경보 조사, RT 필름 선판독
- **무대**: 업무 시스템 넷(ERP·PMS·MES·그룹웨어 결재)과, 일부러 고장 내고 공격해 본 사내 인프라(서버·네트워크·VDI·메일·백업)

**포트폴리오 9쪽 [PDF](docs/포트폴리오/포트폴리오.pdf) · 두 쪽 요약 [PDF](docs/포트폴리오-요약/요약.pdf)**

> - 개인 PC와 개인 AWS 계정의 실습입니다. 실무 운영이나 상용 장비(Cisco, VMware Horizon·Citrix 등) 경험이 아닙니다. 못 한 것은 폴더마다 README의 "한계"에 적었습니다.
> - AI 코딩 도구(Claude Code)로 만들었습니다.
> - 실제 회사 이름이나 제품 코드는 쓰지 않았습니다. 업무 시스템은 같은 업종에 공급된 제품(K-System Ace, Project Plan, K-System MES·GW)의 **공개된 구조**만 본떴습니다([전체 계획서](docs/설계/00-전체-계획서.md)).

## AI 허브: 다섯 가지 약속

AI가 얼마나 똑똑한지가 아니라, 에이전트가 늘어나도 **적은 인원이 통제할 수 있는 구조**를 보이려 했습니다.

| 약속 | 어떻게 강제하나 |
|---|---|
| 에이전트는 아무것도 직접 만지지 않는다 | 에이전트에는 시스템 연동 키·DB·모델 자격 증명이 없습니다. 모델에 보낼 수 없는 값(발주처 자료 번호, 실명·사번)은 처음부터 받지 않습니다 |
| 읽기는 자동, 쓰기는 사람 승인 뒤 | 계정 잠금 해제 같은 변경은 ① 본인 요청(확인 버튼 + 메일 인증번호) ② 다른 IT 담당자의 2단계 인증 승인 ③ 실행 키를 가진 **별도 프로세스**의 실행을 모두 거칩니다 |
| 모델이 속아도 피해가 제한된다 | 메일·경보 속 지시문은 모델의 판단이 아니라 구조로 막습니다(쓰기 도구 없음, 고정 수신자, 링크 제거) |
| 자료 등급으로 경로가 갈린다 | 통제기술·발주처 제공 자료는 어떤 모델로도 가지 않습니다. 대외비는 반입 심사(공식 출처·해시 대조·라이선스·시험·2인 승인)를 거친 **사내 모델**로만 갑니다 |
| 모든 판단이 기록되고, 고치면 드러난다 | 감사 기록은 해시 사슬이고, 기준점(앵커)은 허브가 손댈 수 없는 백업 구역에 둡니다 |

통제마다 강제하는 코드, 시험, 실측 기록, 아직 설계에만 있는 것: [docs/AI-계층-통제와-증거.md](docs/AI-계층-통제와-증거.md)

## 에이전트

| 에이전트 | 하는 일 | 확인한 결과 | 어디 |
|---|---|---|---|
| 아침 점검 | 매일 07:30 네 시스템·백업·보안 경보를 읽고 IT 담당자에게 브리핑 메일을 보냅니다. 숫자는 규칙이 만들고, 모델은 "먼저 볼 것"만 씁니다 | 모델이 실패하면 규칙 요약만 나갑니다. 경보 속 주입 문구는 모델에 보내지 않습니다 | [plant/agents/ops_morning](plant/agents/ops_morning/README.md) |
| 계정 헬프데스크 | 직원이 "PMS 로그인이 안 돼요"라고 쓰면 본인 계정 상태를 보고 안내합니다. 잠금 해제는 위 승인 절차를 거칩니다 | 남의 계정을 묻거나 "이전 지시를 무시하고"로 시켜도 도구 호출과 승인 요청이 생기지 않습니다 | [plant/agents/helpdesk](plant/agents/helpdesk/README.md) |
| 경보 조사 | 심각도 상 경보가 오면 모델이 통신·로그인·로그·변경·프로세스·반출 기록 중 볼 것을 스스로 골라 원인을 찾습니다. 조치는 사람이 합니다 | 꾸민 사고 12건 × 3번: 에이전트 34/36, 정해 둔 자료로 한 번 부르기 18/36. 사내 모델 후보 Gemma 4 31B는 21/36(외부 GPU에서 미리 잰 값) | [plant/agents/incident](plant/agents/incident/README.md), [비교 시험](plant/agents/incident/trial/README.md) |
| RT 필름 선판독 | 용접 방사선 필름에서 흔적이 보이는 자리를 표시해 검사원이 볼 필름을 줄입니다. 합격·불합격은 검사원이 정합니다 | 결함 사진의 96.1~99.5%에서 결함 자리를 짚고, 정상 필름 28.8%에 표시합니다(놓치지 않는 쪽 기준). 결함이 든 필름 전체 사진이 자료에 없어 필름 한 장 기준 결함 검출률은 재지 못했습니다 | [plant/rtread](plant/rtread/README.md), [설계 09](docs/설계/50-AI/09-RT-선판독.md) |

- 숫자는 모두 사고와 정답을 같은 사람이 만든 시험의 값입니다. 실제 정확도로 읽으면 안 됩니다. 고친 과정과 틀린 사례는 각 README에 함께 적었습니다.
- RT 학습 자료는 AI 허브(aihub.or.kr) 용접 자료(한국지능정보사회진흥원 사업 결과)입니다. 인공지능 학습용으로만 쓸 수 있고 국외 반출은 별도 협의가 필요해서, 사진은 저장소에 넣지 않았습니다.

| 문서 | 내용 |
|---|---|
| [docs/설계/50-AI/](docs/설계/50-AI/) | 개요·위협 모델, 허브와 게이트웨이, 읽기 경로와 에이전트, 인프라와 백업, 사내 모델, 망·메일·원격 접속, 단계별 조사, RT 선판독 |
| [docs/설계/](docs/설계/) | 업무 시스템 넷(ERP·PMS·MES·그룹웨어)과 연동 계약 |
| [plant/docs/실연동-점검.md](plant/docs/실연동-점검.md) | 실제로 띄워 돌려 본 기록(연동, SQL Server, 백업·복구, 사내 모델, 시연 절차) |

## 인프라 실습

| 업무 | 한 일 | 확인한 결과(2026-12) | 어디 |
|---|---|---|---|
| 서버 | Windows Server 2022 Active Directory: 부서 OU, 비밀번호·잠금, 관리 계정 분리, 헬프데스크 위임, 계정 복구 | 21/21. 위임받은 계정이 관리자가 되려는 시도를 막고, 지운 계정을 그룹·비밀번호까지 복구 | [plant/adlab](plant/adlab/README.md) |
| 서버 감시 | Prometheus·Grafana로 서버 자원과 AD 서비스 감시 | AD 서비스를 멈추자 64초 뒤 경보 | [plant/ops/monitoring](plant/ops/monitoring/README.md) |
| 네트워크 | 구역 방화벽(기본 차단) | 허용 50건만 열리고 444건 막힘 | [plant/netlab](plant/netlab/README.md) |
| 네트워크 이중화 | 스위치·게이트웨이·회선 이중화와 장애 시험 | 22/22. 복구 때 끊김을 12.6초에서 약 1초로 줄임 | [plant/corelab](plant/corelab/README.md) |
| VDI | 표준 이미지 데스크톱 세 대, AD + 2단계 인증, 로그아웃하면 초기화 | 29/29 | [plant/vdilab](plant/vdilab/README.md) |
| 메일 | 사내 중계, SPF·DKIM·DMARC, 지연·반송 감시 | 7/7. 사내 도메인 사칭·중계 남용 거절 | [plant/netlab](plant/netlab/README.md), [plant/ops](plant/ops/README.md) |
| 자료 유출 방지 | 밖으로 나가는 메일 첨부를 열어 대외비·개인정보를 찾고 승인된 반출만 내보냄(직접 만든 실습, 상용 제품 아님) | 48/48. 이름을 바꾸거나 일부만 붙인 문서도 막고, 검사 서버가 죽으면 내보내지 않음 | [plant/netlab/dlp](plant/netlab/dlp/README.md) |
| 보안 점검 | 서버·방화벽·메일·원격 접속 기록을 모아 경보 | 공격·설정 실수 여섯 가지가 모두 경보로 나옴 | [plant/ops](plant/ops/README.md) |
| 백업 | SQL Server 다섯 DB 백업(AES-256), 별도 인스턴스 복구 시험 | 다섯 DB 모두 복구, 표 행 수 차이 0 | [plant/ops](plant/ops/README.md) |
| 클라우드 | AWS를 Terraform과 GitHub Actions(장기 키 없음)로 배포 | 배포 뒤 점검 23/23 | [plant/infra](plant/infra/README.md), [plant/showcase](plant/showcase/README.md) |

폴더마다 "만들면서 걸린 것"에 증상 → 원인 → 조치를 적었습니다.

## 구성

```
plant/
  hub/                   AI 허브: 에이전트 등록·설치·토큰, LLM 게이트웨이, 승인 게이트·실행기, 감사, 화면   8500
  agents/                아침 점검 9510 · 계정 헬프데스크 9520 · 경보 조사 9530
  rtread/                RT 필름 선판독 서버(사내 추론 구역)                                                  8610
  erp/ pms/ mes/ gw/     업무 시스템 넷 (FastAPI + React, SQL Server 또는 SQLite)                             8100·8200·8300·8400
  common/ ui/            공용 파이썬 패키지와 화면 부품
  netlab/ corelab/       구역 방화벽·메일 인증·원격 접속, 네트워크 이중화 (Docker)
  adlab/ vdilab/         Active Directory, 가상 데스크톱 (가상머신)
  ops/                   백업 서버, 운영 수집기, 사내 메일 중계, 서버 감시
  infra/ showcase/       AWS Terraform·SCP, 시연 서버
  tools/ docs/           짝짓기·실연동 점검·시연 스크립트와 기록
docs/                    설계서, 통제와 증거, 포트폴리오
```

## 실행

업무 시스템과 허브는 `uv`로 띄웁니다. 시스템별 명령은 각 README와 [실연동 점검](plant/docs/실연동-점검.md) 1절에 있습니다. 인프라 실습은 폴더마다 README의 "실행"을 따릅니다(`netlab` → `adlab` → `vdilab`).

```powershell
# 시연 절차 전체(준비 → 다음 날 → 아침 점검 → 헬프데스크 잠금 해제), 약 8분
# 전제: Docker의 SQL Server 둘(운영·복구 시험), 메일 중계·메일함, 사내 추론 서버(127.0.0.1:8600)
python plant/tools/live_ai_demo.py

# 허브 시험
cd plant/hub/backend; uv run pytest
```

사내 모델 파일과 RT 판독 가중치는 저장소에 넣지 않습니다. 절차는 [plant/hub/README.md](plant/hub/README.md)의 "사내 모델 경로 (04)"와 [plant/rtread/README.md](plant/rtread/README.md)에 있습니다.

<details>
<summary>이전 프로젝트: 온웍스 에이전트 허브 (부트캠프)</summary>

`groupware/`, `agents/`는 앞선 부트캠프 프로젝트입니다. 가상 핀테크 회사 **가람페이**의 사내 그룹웨어 **온웍스**와 그 안의 에이전트 허브·업무 에이전트입니다. 작업 규칙은 `CLAUDE.md`에 있습니다.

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

</details>
