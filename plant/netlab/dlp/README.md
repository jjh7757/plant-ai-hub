# plant/netlab/dlp — 메일 자료 유출 방지(DLP) 검사 서버

설계: `docs/설계/50-AI/07-자료-유출-방지.md` (이 문서가 계약이다. 판정 기록의 JSON 모양은 3절).

**실습이다. 상용 DLP(에이전트형·네트워크형 제품) 운영 경험이 아니고, 상용 DLP를 대신하지도 않는다.** 다루는 길은 메일 하나다. USB·인쇄·화면 촬영·웹 업로드는 보지 않는다.

## 어떻게 도는가

```
pc·desktop ─587─▶ relay(Postfix) ─milter(127.0.0.1:11331)─▶ dlp ─▶ 허용 → rspamd(DKIM 서명, 11332) → 안: mx / 밖: partner
                                                              └▶ 차단: 550 · 보류: hold 큐 · 검사 못 함: 451(다시 보내라)
                                                              └▶ 판정 기록(JSON 한 줄, dlp 컨테이너의 표준 출력)
```

- `dlp` 컨테이너는 relay 의 네트워크 이름공간을 빌려 쓴다(rspamd 가 mx 에 붙은 것과 같다). **127.0.0.1 에서만 듣는다.** 다른 구역에서는 닿지 않는다. 권한 없음(`cap_drop: ALL`), 읽기 전용 파일시스템, 일반 사용자(uid 10001).
- Postfix: `smtpd_milters = { inet:127.0.0.1:11331, default_action=tempfail, ... }, inet:localhost:11332`. **DLP 만** 검사 서버가 죽었거나 느릴 때 `tempfail`(내보내지 않고 보내는 쪽이 다시 보낸다)이다. 전역 `milter_default_action` 은 기존대로 `accept`(DKIM 서명용 rspamd).
- 메일 한 통은 **별도 프로세스**(`dlpgate.worker`)가 연다. 시간 25초, 메모리 1.5GB, CPU 상한을 걸고, 넘으면 죽인다. 그래서 파일 하나 때문에 milter 본체가 죽거나 멈추지 않는다.
- 처리 원칙: 검사하지 못했는데 그냥 내보내지 않는다.

| 상황 | 처리 |
|---|---|
| 설정 파일을 못 읽음, milter 의 뜻밖의 예외 | 451(tempfail) + `DLP 오류` 줄 |
| 검사 시간·메모리 초과, 검사 프로세스가 죽음, 열 수 없는 파일, 압축 폭탄, XML 외부 엔티티·DOCTYPE | 보류(`검사불가`) + 필요하면 `DLP 오류` 줄 |
| 검사 서버가 꺼져 있음 | Postfix 가 451/421 로 받지 않음 |

## 판정(설계 2절)

받는 사람이 모두 사내 도메인이면 검사하되 막지 않는다. 밖으로 나가면 위에서부터 먼저 맞는 것을 따른다: `통제기술` 차단 → `주민등록번호` 5건 이상 차단 → `검사불가` 보류 → `위장` 보류 → `대외비`(맞는 반출 승인이 있으면 허용, 없으면 차단) → 그 밖 허용.

- **표시 찾기**: 제목·본문·첨부(txt·csv·md·html·docx·xlsx·pptx·hwpx·pdf, zip 안 겹겹이)의 글. 머리글·바닥글, 엑셀 머리글까지. **줄이나 칸 전체가 표시일 때만**(`[대외비]`, `등급: 대외비`, `CONFIDENTIAL`, `[대외비] 제목` 머리 표시). 공백·보이지 않는 글자를 지우고 비교한다(`대 외 비`도 잡는다). `대외비가 아닌 자료` 는 걸리지 않는다.
- **문서 지문**: 등록 문서의 SHA-256(파일 이름을 바꿔도 잡힘)과 글 조각 해시(winnowing: 정규화한 글을 20글자씩 잘라 8칸마다 가장 작은 해시). 등록 조각의 30% 이상, 3개 이상이 메일 안 글에 있으면 같은 문서의 일부로 본다(일부만 붙이거나 다른 형식으로 다시 저장해도 잡힘).
- **주민등록번호**: 생년월일과 검증 숫자가 맞는 것만, 서로 다른 번호 5건 이상.
- **위장**: 내용으로 본 형식과 확장자가 다름(도면 PDF·DWG 를 `.jpg` 로).
- **검사불가**: 암호 압축·암호 PDF, 구형 OLE 문서(`.doc`·`.xls`·`.hwp`, 암호 문서 포함), 열지 않는 압축(7z·rar·gz…), 5단계 넘는 겹친 압축, 푼 크기·파일 수·글 분량·쪽수 상한 초과, 열 수 없는 파일.
- **반출 승인**(`approvals.toml`): 번호·문서 번호(또는 `*`)·받는 도메인·보내는 계정·시작·끝이 모두 맞아야 한다. 하나만 어긋나면 어긋난 까닭이 기록(`approval_near`)에 남는다: `기간 지남`, `기간 아님`(시작 전), `받는 곳 다름`, `문서 다름`, `보내는 사람 다름`. 통제기술은 승인이 있어도 막힌다.
- 직원 화면의 거절 문구(SMTP 응답)에는 규칙 코드와 문의처만 있다: `550 5.7.1 Message blocked by the data loss prevention policy (rule: CONFIDENTIAL). Contact security@garampower.example.` 응답은 ASCII 라 규칙마다 영문 코드가 있다(`policy.toml` 의 `reply.codes`).
- 한 통에 받는 도메인이 여럿이면 도메인마다 한 줄을 적는다. 한 통은 통째로 나가거나 막히므로(SMTP 는 DATA 뒤 수신자별 응답이 없다) 가장 센 처리(차단 > 보류 > 허용)를 따르고, **기록의 `action` 은 실제로 일어난 처리**를 적는다. `rules`·`approval` 은 그 도메인 몫이다.

## 파일

| 파일 | 내용 |
|---|---|
| `policy.toml` | 사내 도메인·계정 목록·협력사·상한·표시·주민번호·지문 값. 메일마다 수정 시각을 보고 다시 읽는다(다시 올릴 필요 없음) |
| `approvals.toml` | 반출 승인. 시연용 승인(EX-2026-021·022·023)은 2027-12-31까지 유효하다(재현마다 파일을 고치지 않으려고 길게 둠). 지나면 `attack.py`·`verify_dlp.py` 가 먼저 알려 준다 |
| `registry.toml` | 등록 문서의 지문(해시와 글 조각 해시뿐, 원문 없음). `register.py` 로만 고친다 |
| `register.py` | 문서 등록 도구 |
| `dlpgate/` | 검사 서버 코드: `milter.py`(Postfix 와 대화) `engine.py`(한 통의 처리) `scan.py`(첨부 열기) `rules.py`(판정, 순수 함수) `textscan.py`(표시·주민번호·지문) `logline.py`(기록 한 줄) `config.py` |
| `fixtures.py` | 시험·재현용 꾸민 문서(PDF·docx·xlsx·pptx·hwpx·DWG·암호 zip)와 메일을 코드로 만든다. 가공 회사만 쓴다(가람파워·한빛중공업) |
| `tests/` | Docker 없이 도는 단위 시험 |

### 문서 등록

```powershell
cd plant/netlab/dlp
$env:PYTHONUTF8="1"
uv run --with pypdf python register.py add 도면.pdf --id GP-HRSG-0412 --grade 대외비 --title "배치도 RevC"   # 같은 번호에 다시 올리면 판본이 늘어난다
uv run --with pypdf python register.py check 의심파일.docx     # 어느 등록 문서와 얼마나 겹치나
python register.py list
python register.py remove GP-HRSG-0412
uv run --with pypdf python register.py demo                    # 시험·재현용 데모 문서를 처음부터 다시 등록(fixtures.py 를 바꿨을 때)
```

PDF 의 글을 읽으려면 `pypdf` 가 필요하다(검사 서버 이미지에는 들어 있다). 읽지 못하면 해시로만 잡힌다고 알려 준다. DWG·그림은 글이 없어 해시로만 잡힌다.

## 시험

```powershell
cd plant/netlab/dlp
$env:PYTHONUTF8="1"
uv run pytest -q          # 개발 의존성(pytest, pypdf)은 pyproject.toml 의 dev 그룹. uv 가 알아서 받는다
```

Docker 없이 도는 시험이다. 표시 찾기(찾는 것과 찾지 않는 것), 주민등록번호 검증, 지문, 문서 형식별 글 꺼내기, 압축 폭탄·겹친 압축·XML 외부 엔티티·암호 압축, 파일 이름 풀기, 2절 표의 모든 줄과 승인이 어긋난 까닭, 기록의 모양, 제목·본문·개인정보가 기록에 없음, `registry.toml` 이 `fixtures.py` 와 맞는지. 실제 메일로 전체 길을 시험하는 것은 `tools/verify_dlp.py`(상위 `README.md`).

## 이미지

`Dockerfile`: `debian:13.8-slim`, `python3`·`python3-milter`(pymilter)·`python3-pypdf` 를 버전을 고정해 설치한다(Debian 보관소에서 옛 버전이 내려가면 빌드가 멈춘다 — 그때 버전을 올리고 시험을 다시 돌린다).

## 로그

`dlp` 컨테이너의 표준 출력은 이 세 가지뿐이다(다른 프로그램의 로그가 섞이지 않는다).

```
DLP 시작 listen=inet:11331@127.0.0.1 정책 사내도메인=garampower.example 협력사=2 등록문서=27 반출승인=4 검사상한=25초
{"dlp": 1, "at": "2026-12-14T10:21:05+09:00", "id": "...", "action": "차단", ...}        ← 판정(메일 한 통·받는 도메인마다 한 줄, 설계 3절)
DLP 오류 id=445820dd833d 검사 프로세스가 비정상 종료(127)                                  ← 검사를 못 마친 메일(보류) 또는 `DLP 오류 ConfigError: ...`(451)
```

`DLP 오류` 줄이 곧 설계 4절의 "검사 오류 줄"이다. 줄의 모양은 설계 문서에 정해져 있지 않아 이렇게 정했다(`DLP 오류 `로 시작하는 한 줄).

## 보류한 메일을 푸는 법(담당자가 relay 에서)

```powershell
cd plant/netlab
docker compose --env-file .secrets/lab.env exec relay postqueue -j      # queue_name 이 hold 인 것
docker compose --env-file .secrets/lab.env exec relay postsuper -H <큐ID>   # 풀어서 내보냄. 주의: 보류된 메일에는 DKIM 서명이 없다(실측: Postfix 가 quarantine 뒤에는 뒤의 rspamd 를 거치지 않았다). 풀어 보내면 서명 없이 나가 DMARC 정책에 따라 받는 쪽이 거절할 수 있다
docker compose --env-file .secrets/lab.env exec relay postsuper -d <큐ID>   # 지움
```

## 한계(설계 6절에 더해)

- 보낸 사람은 보내는 쪽이 적는 값이다(SMTP AUTH 가 없다). 그래서 기록에 보낸 컴퓨터를 함께 남긴다. 반출 승인의 "보내는 계정"도 같은 한계가 있다.
- 그림 속 글자(스캔한 도면)는 읽지 않는다. 등록한 파일과 똑같으면 잡고, 다시 찍거나 저장하면 놓친다. DWG 는 해시로만. 옛 HWP·`.doc`·`.xls`는 `검사불가`로 보류한다. 글 조각 대조는 다시 쓴 문장을 놓친다. odt·ods 같은 다른 압축 문서 형식은 글을 꺼내지 않는다.
- 이 서버는 `smtpd`(사용자가 relay 에 접속한 메일)만 본다. relay 안에서 `sendmail` 로 만든 메일과 반송 메일(`non_smtpd_milters`)은 DKIM 서명만 거친다. 실습망의 relay 컨테이너에는 사용자가 들어올 수 없다.
- DKIM(rspamd)은 기존대로 실패해도 `accept` 다. rspamd 가 죽으면 서명 없는 메일이 나갈 수 있다(DLP 는 별개로 `tempfail`). 이번 범위 밖이다.
- 한 통의 검사 시간은 25초 상한이다. 큰 메일은 보류된다. 동시에 4통까지 검사하고 나머지는 줄을 선다.
- 암호 압축은 열쇠를 모르므로 보류만 한다. 파일 이름·확장자를 믿지 않고 내용으로 형식을 보지만, 형식 판별은 머리 몇 바이트만 본다.
- 협력사와의 TLS 는 `encrypt`(암호화는 요구하지만 인증서를 검증하지 않는다) 그대로다. 협력사에 인증서를 주어 평문으로 낮추지 않았다.
- 실제 회사의 자료·이름은 쓰지 않았다(가람파워, 한빛중공업, 대양엔지니어링은 가공).
