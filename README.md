# 가람페이 사내 에이전트 프로젝트

부트캠프 최종 프로젝트입니다. 가상 회사 **가람페이**(핀테크, 60명)의 사내 그룹웨어 **온웍스**를 만들어 두고,
그 위에서 직원들의 업무를 돕는 **AI 에이전트**를 팀원들이 하나씩 맡아 개발합니다.

```
직원 ──(온웍스 메신저)──▶ 에이전트 ──(온웍스 API: 결재·휴가·경비·게시판·메일·일정)──▶ 온웍스
```

## 빠른 시작

```powershell
cd groupware/backend
uv sync
uv run onworks reset
uv run onworks serve
```

- 웹 화면 http://127.0.0.1:8000 — 로그인 화면에서 아무 직원이나 골라 들어가기 (비밀번호 `onworks1234`)
- API 문서 http://127.0.0.1:8000/docs
- 예제: `uv run agents/examples/quickstart.py`

## 문서

| 문서 | 내용 |
|---|---|
| [docs/온웍스-연동-가이드.md](docs/온웍스-연동-가이드.md) | 에이전트 개발자용: 앱 등록, 토큰, `X-User-Id`, 봇·웹훅, 업무별 주의점 |
| [docs/가람페이-회사-설정.md](docs/가람페이-회사-설정.md) | 조직도, 데모 인물, 데이터 구성, 결재선 규칙, 일부러 넣은 사례 |
| [groupware/README.md](groupware/README.md) | 그룹웨어 실행·구조·설정 |
| [agents/README.md](agents/README.md) | 에이전트 폴더 규칙과 예제 |
| [docs/openapi.json](docs/openapi.json) | API 명세 |

## 폴더

```
groupware/   온웍스 그룹웨어 (테스트베드)
agents/      팀원들의 에이전트
docs/        문서
```
