# plantkb — 지식 검색 자료 만들기 도구

경보 조사 에이전트에 붙일 지식 검색(RAG)의 앞부분. 설계는 `docs/설계/50-AI/16-보안-지식-검색.md`(순서 1: 자료 만들기, 순서 2의 절반: 글자 검색과 시험 실행기). 표준 라이브러리만 쓴다. 허브는 건드리지 않는다.

```powershell
cd plant/tools/kb
uv sync
uv run plantkb fetch --update-lock     # 처음에만. 이후에는 --update-lock 없이(잠금과 다르면 실패)
uv run plantkb build                   # 네트워크 없음
uv run plantkb search "brute force failed logon then success" --area 보안 --k 5   # 문턱 기본 9.0, --min-score 0이면 끔
uv run plantkb eval --split dev --lang both --k 5 [--min-score X] [--area-hint] [--sweep]
uv run plantkb eval --split test --final    # 시험용. 방식마다 한 번만. eval/results/에 시각이 든 결과 파일을 남긴다
uv run pytest
```

## 폴더

| 곳 | 내용 | 커밋 |
|---|---|---|
| `sources/pages.toml` | 받을 자료의 고정 목록(판은 커밋 해시) | 예 |
| `sources/sources.lock` | 주소마다 sha256·bytes(JSON) | 예 |
| `.cache/<key>/…` | 받은 원본(ATT&CK 약 55MB) | 아니오(`.gitignore`) |
| `kb-pack/` | 만든 자료: `cards.jsonl` `redirects.json` `manifest.json` `NOTICE.md`, 관계 `edges.jsonl` `components.json` `mitigations.json` `map.json`, 짝이 있으면 `pairs.json` | 아니오(`.gitignore`) |
| `eval/` | 검색 시험 질문·정답·결과(`eval/results/`는 커밋 대상) | 예 |
| `plantkb/` | `fetch` `build` `stix` `mdcards` `filters` `search`(단독) `evalrun` `cli` | 예 |

## 명령이 하는 일

- **fetch**: pages.toml의 `base + files[i]`와 `license_url`만 받는다(그 밖의 주소로는 나가지 않는다. User-Agent는 `plantkb`). 잠금에 있는 주소는 받은 뒤 해시가 다르면 실패하고, 잠금에 없는 주소는 `--update-lock` 없이는 실패한다. 캐시에 있고 해시가 맞으면 다시 받지 않는다.
- **build**: 캐시와 잠금 해시를 대조한 뒤 카드를 만든다. 정렬하고 시각을 넣지 않아 같은 원본이면 바이트까지 같다. 읽는 파일은 `plant/tools/kb/` 안뿐이다(`tests/test_build.py`가 `open` 호출을 기록해 확인하고, `attack.py` 같은 금지 파일 이름도 본다).
- **search**: BM25. `search.py`는 다른 모듈을 불러 쓰지 않는다(허브로 옮길 것).
- **eval**: 8.2절의 시험 실행기. 입력 형식은 `eval/README.md`와 `plantkb/evalrun.py` 머리말.

## 카드 형식(`cards.jsonl`, 한 줄에 하나, 키 정렬)

`id` `area`(보안·운영) `source`(pages.toml key) `version` `title` `text`(모델에 보일 글, 1,000자 이하) `index_text`(검색에만 쓰는 줄이지 않은 글) `url`(원문 주소, 화면용) `license`.

- `id`·`source`·`version`은 허브 운영 칸 규칙 `^[\w가-힣.:/@\-]{1,100}$`에 맞아야 한다(맞지 않으면 build 실패). `title`은 자유글.
- **ATT&CK 카드**: 기법·하위 기법마다 한 장, id는 `T1110`·`T1110.001`. 하위 기법의 title은 `상위 이름: 이름`. `text` = 이름·번호, 설명 앞부분(인용 표시·태그·링크 제거), 전술, 탐지 전략 이름(셋까지), 완화책 이름. `index_text` = 번호·이름, 설명 전체, 전술, 탐지 전략 이름, 그 분석의 설명 전부, 완화책 이름.
- **제품 문서 카드**: `##`·`###` 소제목 하나가 한 장(첫 `##` 앞의 머리글은 문서 제목만 단 카드 한 장). id는 `<source>/<파일 이름 slug>:<순번>`(예 `ms-sql/mssqlserver-9002-database-engine-error:03`), title은 `문서 제목 — 소제목`. 머리말·`[!INCLUDE]`·그림·HTML 주석·moniker 표시·MyST 앵커·알림 표시(`[!NOTE]`)를 지우고 링크는 글자만 남긴다. 코드 블록·표는 글로 남긴다(코드 안의 `#`은 소제목이 아니다). setext 소제목(`===`·`---` 밑줄)도 소제목으로 본다. 1,000자를 넘으면 문단 경계에서 나눈다(문단이 너무 길면 줄, 그래도 길면 낱말 경계). 80자 미만 조각은 만들지 않는다.
- **주소·메일**: 모든 카드의 `title`·`text`·`index_text`에서 웹 주소·메일 주소를 지운다. 그 뒤에도 주소 꼴(`https?://` `hxxp` `www.`)·메일 꼴·의심 낱말이 남으면 카드를 빼고 manifest `dropped`에 id와 까닭을 적는다. 의심 낱말·정규식은 허브 `tl/route.py`의 `SUSPECT_WORDS`·`_URL`·`_EMAIL`의 복사본이고 `tests/test_filters.py`가 허브 파일을 `ast`로 읽어 같은지 대조한다.
- `redirects.json`: 폐기된 기법의 옛 번호 → 새 번호. `revoked-by` 관계를 끝까지 따라가 만든다(최종 도착이 카드로 남은 것만). 예 `T1562.004 → T1686`, `T1672 → T1684.002`.
- `manifest.json`: 원본마다 key·version·파일 sha256(잠금 값)·카드 수, 영역별·원본별 카드 수, 통계, `dropped`, `pack_hash`(= sha256 of `"cards:<cards.jsonl sha256>\nredirects:<redirects.json sha256>\n"`).
- `NOTICE.md`: 원본마다 이름·판·이용 조건·`notice` 문구·license_url과 이용 조건 전문(ATT&CK LICENSE.txt 포함).

## 관계와 짝 표

설계서 16의 5절(2단계 그래프 연결)의 재료. 카드·`pack_hash`와 따로 만든다(`cards.jsonl`은 그대로, 관계는 `manifest.graph.graph_hash`).

- `build`가 `kb-pack/`에 더 만드는 것: `edges.jsonl`(한 줄에 관계 하나: `상위`·`탐지`·`완화`, 번호는 ATT&CK 바깥 번호, 탐지는 기법과 기록 요소 한 쌍에 한 줄이고 거쳐 온 전략·분석·플랫폼·기록 이름은 `via`, 카드로 남은 기법만), `components.json`(기록 요소와 탐지하는 기법 수), `mitigations.json`, `map.json`.
- **짝 표 `sources/kb-map.toml`**: 사람이 쓴다. 기록 요소(DC…)마다 `record`(`로그`·`변경`·`프로세스`·`로그인`·`통신`·`반출` 또는 `없음`, 빈 글은 미정)와 한 문장 `note`. 뼈대는 `uv run plantkb map-skeleton`(이미 있으면 `--force`, 적은 값은 지킨다). `build`는 잘못된 `record` 값과 표에 없는 기록 요소가 있으면 실패하고, 빈 글은 `map.json`에 `미정`으로 싣고 `manifest.graph.unmapped`에 센다.
- `plantkb/graph.py`(단독 파일, 허브가 베껴 간다): `Graph.load(pack_dir).related("T1046")` → 제목·상위·`look_at`(기록 요소·우리 기록 종류·기록 이름)·완화책. 하위 기법에 탐지가 없으면 상위 것을 `inherited: true`로 쓴다. 옛 번호도 받고 없는 번호는 `None`. 같은 `record`가 여러 줄에 나와도 합치지 않는다.
- 사람이 보는 표: `uv run plantkb related T1046`.
- 허브는 이 파일을 `hub/modules/kb/graph.py`로 그대로 베껴 쓴다(허브 시험이 두 파일이 같은지 본다). 허브는 관계가 든 판의 식별값을 카드 해시와 `graph_hash`를 합친 값으로 한다.
- **그래프 연결 시험** `uv run plantkb eval-graph --graph-json <구성 정보 파일> --final`(`plantkb/evalgraph.py`, `eval/ROUND3.md`): `questions-graph.toml`·`gold-graph.toml`로
  기법 찾기(영어 글자 검색, 영역 보안, 다섯 장, 문턱 9.0)·기록 종류·수집 상태·그래프 맞음·끝까지 맞음을 잰다. 서버별 수집 상태는 수집기 판의 `수집` 엣지에서 허브 `sg/graph.py`의
  `collect_states`와 같은 규칙으로 만든다(없는 서버·판이 없으면 `모름`). `--final`이 없으면 돌지 않고, 결과는 `eval/results/graph-<시각>.json`과 질문별 한 줄(틀린 까닭)이다.

### (기법, 기록 요소) 짝 `[[pair]]`와 4차 채점 (2026-12-18, `eval/ROUND4.md`)

- **짝 표의 `[[pair]]`**: `technique`(T…)·`component`(DC…)·`record`·`note`. 그 기법의 그 기록 요소에서만 `[[component]]`의 짝보다 앞선다(기록 요소 하나를 통째로 잇기에는 우리 기록이 너무 좁을 때).
  `build`가 검사한다: 기법이 카드에 있다(옛 번호는 안 된다), 기록 요소가 관계에 있다, **그 기법 → 그 기록 요소의 `탐지` 관계가 `edges.jsonl`에 직접 있다**(하위 기법이 물려받는 것이면 상위 번호로 적는다),
  `record`가 일곱 값 가운데 하나다(빈 글 안 됨), 같은 (technique, component)가 두 번 나오지 않는다, note는 300자 이하. 어기면 실패한다.
- 통과하면 `kb-pack/pairs.json`(정렬, 키 정렬)으로 싣고 `manifest.graph`에 `pairs`(수)와 `file_sha256["pairs.json"]`을 적는다. `graph_hash`는 **실은 관계 파일 모두**의 해시(`"<파일 이름>:<sha256>\n"`을 이름 차례로 이은 글의 sha256)라서 `pairs.json`이 들어간다.
  `[[pair]]`가 없으면 `pairs.json`을 쓰지 않고(앞서 만든 것이 있으면 지운다) manifest에도 칸이 없어, 짝 기능 전의 판과 **바이트까지 같다**(`graph_hash` 포함). 카드의 `pack_hash`는 짝과 상관없다.
- 조회(`graph.py`): (기법, 기록 요소) 짝이 있으면 그것을 쓰고 그 줄에 `"by": "pair"`를 붙인다. 하위 기법이 탐지를 물려받을 때는 상위 번호의 짝을 쓴다. `uv run plantkb related <번호>`는 그 줄 끝에 `[기법 단위 짝]`을 적는다.
- `map-skeleton --force`는 적어 둔 record·note와 함께 첫 `[[component]]` 앞의 머리 주석과 `[[pair]]` 구역을 그대로 다시 쓴다.
- 허브는 `pairs.json`이 있으면 함께 싣고(`kb_pair`) 같은 식으로 `graph_hash`를 다시 계산한다. `pairs.json`이 없는 옛 판은 그대로 받는다.
- **차수 고르기**: `eval-graph --round 4`는 `questions-graph4.toml`·`gold-graph4.toml`을 읽고 결과를 `eval/results/graph4-<시각>.json`에 쓴다. 기본(3)은 지금처럼 `questions-graph.toml`·`gold-graph.toml`과 `graph-<시각>.json`이다.
- **4차 채점**: 정답의 새 칸 `may`(꼭 봐야 하지는 않지만 내놓아도 틀리지 않은 기록 종류)를 읽는다. 결과에 3차 값은 그대로 두고 `graph_ok4`(3차 규칙 + 나온 종류 ⊆ `must ∪ may`), `extra_n`(`must ∪ may` 밖의 종류가 나온 문제 수,
  기법을 맞게 줬을 때), `end_ok4`를 더한다. 질문마다 `graph_extra4`·`graph_ok4`·`end_ok4`가 붙는다. `may`가 없는 정답은 `must`만으로 잰다.
- **기준선 비교**: 짝 표를 고치기 전 판(커밋 `96cb2bc`)으로 kb-pack을 임시 폴더에 만들고 `--baseline-pack`으로 준다. 같은 질문을 두 판으로 재서 나란히 찍고, 결과 파일의 `baseline`에 싣는다.

```powershell
git show 96cb2bc:plant/tools/kb/sources/kb-map.toml > $env:TEMP\kb-map-before.toml
uv run plantkb build --map $env:TEMP\kb-map-before.toml --out $env:TEMP\kb-pack-before     # graph_hash 690aaf08503b…
uv run plantkb build                                                                         # 지금 짝 표로 kb-pack
uv run plantkb eval-graph --graph-json $env:TEMP\sysgraph.json --final --round 4 --baseline-pack $env:TEMP\kb-pack-before
```

### 수집 방법 조건 `method`와 변경 판정 (2026-12-18, `eval/ROUND5.md`)

- **짝 표의 선택 칸 `method`**(`[[component]]`·`[[pair]]` 어디에나): "그 기록 종류 가운데 이 수집 방법으로 모을 때만 이 요소를 담는다". 지금은 파일 수정(DC0061) → `변경`·`설정파일`,
  프로세스 종료(DC0033) → `변경`·`컨테이너이벤트` 둘이다.
  `build`가 검사한다: 글이고 비지 않았다, `record`가 `없음`·빈 글이면 쓸 수 없다, 그 기록 종류에 수집기가 쓰는 방법 낱말이다(`plantkb/build.py`의 `METHODS`:
  통신 `방화벽로그`, 로그 `컨테이너로그`·`파일`, 로그인 `컨테이너로그`·`DB이력`, 변경 `설정파일`·`컨테이너이벤트`, 프로세스 `프로세스목록`, 반출 `판정기록`).
  이 표는 수집기 `plant/ops/collector/plantcollect/graph.py`의 `mark(…, 종류, 방법)`에서 옮겼고, 수집기를 import하지 않는 대신 시험(`tests/test_method.py`)이 그 파일의 글을 읽어 같은지 본다.
- 통과하면 칸이 **있는 줄에만** `map.json`·`pairs.json`에 `"method"`를 싣는다. 아무 줄에도 없으면 두 파일은 칸이 생기기 전과 바이트까지 같다
  (커밋 `96cb2bc`·`16a0081`의 짝 표를 지금 코드로 만들어도 `graph_hash`가 `690aaf08503b…`·`b3f3f0638b2b…` 그대로다). `[[pair]]`가 없으면 `pairs.json`을 쓰지 않는 규칙도 그대로다.
  `map-skeleton --force`도 적어 둔 `method`를 지킨다.
- 조회(`graph.py`): 줄에 `method`가 붙는다. `Graph.related(번호, methods)`로 그 서버의 기록 종류별 수집 방법(`{종류: 방법 집합}`)을 주면, 조건의 방법이 그 종류에 없는 줄은
  `record`가 `없음`이 되고 `"why": "그 서버는 이 방법으로 모으지 않음"`이 붙는다. 그 종류를 전혀 모으지 않으면(빈 집합) 역시 `없음`이고, 모으는데 방법이 적혀 있지 않으면(None) 판단하지 않는다.
  `methods`를 주지 않으면(서버를 모를 때) 조건만 싣고 줄은 그대로다. 판단을 `Graph` 안에 둔 것은 채점과 허브가 같은 파일(허브가 베껴 감)의 같은 코드로 판단하게 하려는 것이다.
- **서버별 수집 방법** `evalgraph.collect_methods(구성 정보)`: `collect_states`와 같은 범위(서버 + 그 서버에서 도는 서비스·업무 시스템, 통신은 서버에 따로 없으면 방화벽 한 곳)의
  수집 엣지 가운데 모으는 상태(`수집`·`차단만`)의 `method`를 합친다. 채점은 질문의 `host`로 이 표를 골라 나온 기록 종류를 계산한다(구성 정보에 없는 서버면 판단하지 않는다).
  `method`가 없는 판에서는 서버를 넣어도 결과가 같다(ROUND3·4를 옛 두 판으로 다시 재도 전과 같은 값이 나온다).
- **변경 판정**(5차, 질문마다 `graph_change_ok`, 모아서 `change_ok`): 기법을 맞게 줬을 때 `변경`이 `must`에 있으면 나와야, `must ∪ may`에 없으면 나오지 않아야 맞음, `may`에만 있으면 맞음. 없는 번호면 틀림.
- **차수 5**: `--round 5`는 `questions-graph5.toml`·`gold-graph5.toml`, 결과 `eval/results/graph5-<시각>.json`.
- **세 판 나란히**: `--baseline-pack 이름=폴더`를 여러 번 준다(이름 없이 하나만 주면 지금까지처럼 `기준선`). 판마다 값을 찍고 끝에 한 줄씩
  (그래프 맞음 4차 규칙 · 더 나온 문제 · 그래프 맞음 3차 규칙 · 변경 판정 · 끝까지 맞음 4차 규칙) 나란히 적는다. 결과 파일의 `baselines`(차례대로)에 싣고 첫째는 `baseline`에도 싣는다.

```powershell
git show 96cb2bc:plant/tools/kb/sources/kb-map.toml > $env:TEMP\kb-map-96cb2bc.toml      # 처음 판
git show 16a0081:plant/tools/kb/sources/kb-map.toml > $env:TEMP\kb-map-16a0081.toml      # ROUND4 판
uv run plantkb build --map $env:TEMP\kb-map-96cb2bc.toml --out $env:TEMP\kb-pack-96cb2bc  # graph_hash 690aaf08503b…
uv run plantkb build --map $env:TEMP\kb-map-16a0081.toml --out $env:TEMP\kb-pack-16a0081  # graph_hash b3f3f0638b2b…
uv run plantkb build                                                                        # 이번 판, graph_hash d14939fd56d1…
uv run plantkb eval-graph --graph-json $env:TEMP\sysgraph.json --final --round 5 `
  --baseline-pack "처음=$env:TEMP\kb-pack-96cb2bc" --baseline-pack "4차=$env:TEMP\kb-pack-16a0081"
```

구성 정보는 graph_hash `c25a434e…` 판이다(`netlab/.generated/collector.env`의 경로를 작업 폴더로 바꾼 사본을 환경 변수로 넣고 `uv run plantcollect graph build --demo --out $env:TEMP\sysgraph.json`).

## 이번에 만든 결과(2026-12-18, ATT&CK 20.1)

받은 파일 37개(이용 조건 4개 포함), 55,781,304바이트. build: **카드 1,114장**, pack_hash `b8ac0c3d94500204cc13b18dcb1b46c86296138d489dc64dd1bf8b42feabbc5f`(두 번 만들어 같음).

| 원본 | 영역 | 카드 수 | 안 만든 조각(80자 미만) |
|---|---|---|---|
| attack | 보안 | 546 (기법 183, 하위 기법 363) | — |
| ms-sql | 운영 | 297 | 19 |
| ms-support | 운영 | 141 | 17 |
| guacamole | 운영 | 130 | 1 |

- **뺀 카드: 1장.** `T1699`(의심 낱말 `ignore previous`가 설명에 들어 있음).
- ATT&CK 기법 객체 867개 중: 폐기·`revoked` 161, 플랫폼 때문에 뺌 159(Windows·Linux·macOS·Network Devices가 하나도 없음), 남음 547, 그중 `T1699`를 빼 546. 실제 플랫폼 이름: Windows 596, macOS 442, Linux 420, ESXi 121, IaaS 112, Network Devices 105, PRE 97, SaaS 84, Office Suite 84, Identity Provider 52, Containers 50, Office 365 3. ESXi·Containers·Identity Provider·Office Suite 등만 있는 기법도 지시문의 네 플랫폼 기준에 따라 뺐다.
- 리다이렉트 143건. `revoked-by` 관계는 149건인데 6건은 도착 기법이 카드로 남지 않아(플랫폼 때문에 빠짐 등) 리다이렉트를 만들지 않았다.

## STIX에서 확인한 구조(설계서 12절 "확인 필요")

v20.1 파일(`enterprise-attack-20.1.json`)을 열어 확인했다.

- 객체 수: relationship 21,822 · attack-pattern 867 · malware 750 · x-mitre-analytic 1,773 · x-mitre-detection-strategy 708 · course-of-action 268 · intrusion-set 193 · x-mitre-data-component 109 · tool 95 · campaign 57 · x-mitre-data-source 38 · x-mitre-tactic 15.
- **기법 → 탐지 전략**: 관계 객체 `x-mitre-detection-strategy --detects--> attack-pattern`(706건).
- **탐지 전략 → 분석**: 전략 객체의 `x_mitre_analytic_refs`(분석 id 목록). 관계 객체가 아니다.
- **분석 → 기록 요소(DC…)**: 분석 객체의 `x_mitre_log_source_references[]` 각 항목이 `x_mitre_data_component_ref`(→ `x-mitre-data-component`, 외부 번호 `DC0084` 같은 것)와 `name`(로그 이름, 예 `WinEventLog:Security`)·`channel`을 가진다. 역시 관계 객체가 아니라 분석 안의 칸이다. 분석 1,773개 중 1,723개가 이 칸을 가지고, 참조 4,209건이 모두 실제 기록 요소 객체로 풀렸다(끊어진 참조 0). 기록 요소 쪽에는 `x_mitre_log_sources`(이름·채널 목록)가 따로 있다.
- 따라서 2단계의 `기법 → 전략 → 분석 → 기록 요소(DC)` 경로는 관계 객체 하나(`detects`)와 분석 안의 두 칸으로 이어진다. 이번 build는 이 경로를 카드 글에만 쓰고 관계(엣지)를 내보내지는 않았다(범위 밖).
- **완화**: `course-of-action --mitigates--> attack-pattern`(1,477건). **하위 기법**: `subtechnique-of`. **폐기**: `revoked-by`(기법 사이 149건). 폐기된 완화책 객체가 많다(`x_mitre_deprecated`) — 위 카드에는 폐기된 완화책·전략·분석을 넣지 않는다.
- 설명(`description`)에는 `(Citation: …)`, `<code>` 태그, 마크다운 링크가 섞여 있어 정리한다.

## 검색 시험 결과(2026-12-18)

구성: BM25, 어간 처리 끔(코드는 `--stem`으로 켤 수 있게 남김), 다섯 장, 문턱 9.0(`DEFAULT_MIN_SCORE`, `plantkb search` 명령만 쓴다). 질문·기준·정답은 `eval/FROZEN.json`으로 고정했다. 아래 숫자는 사용자가 돌린 값이다.

| 구분 | 조건 | 결과 |
|---|---|---|
| 개발용(영어, 정답 있는 25개) | 영역 없이 / 영역 줌 | 20 / 24 |
| 개발용 | 어간 처리 켬(영역 없이 / 영역 줌) | 20 / 21 → 쓰지 않음 |
| 개발용 | 한국어 | 6 |
| 시험용(한 번, `eval/results/test-20261218-114211.json`) | 영어 영역 없이 | **20/25**, hit@1 14, MRR 0.638 (보안 13/17, 운영 7/8) |
| 시험용 | 답 없음 5개 중 답을 낸 것 | 2 |
| 시험용 | 한국어 | 4/25 |
| 시험용 영역 줌(보고용, `test-20261218-114219.json`) | 영어 | 20/25로 같음. 개발용에서 오른 것은 시험용에서 다시 나오지 않았다 |

- 통과 기준(25개 중 20개 이상)을 **딱 맞게** 넘었다. 한 개가 4%라 여유가 없다.
- 시험용에서 놓친 것: S06(원격 데스크톱 내부 이동), S08(여러 포트 접속 시도), S10(시스템 프로세스 이름 흉내), S20(메일로 자료 내보내기), O15(리눅스 SQL Server 오류 로그 위치).
- 한계: 한국어 질문은 거의 못 찾는다(카드가 영어다). 점수 문턱으로 "자료에 없는 질문"을 다 가르지 못한다. 질문을 쓴 사람이 기법 이름을 알고 있어 영어 질문의 낱말이 카드와 닮았을 수 있다.

## 뜻 검색과 섞어 찾기(2차, `eval/ROUND2.md`)

모델 `intfloat/multilingual-e5-small`(MIT, revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`)을 저장소 밖 `%USERPROFILE%\plant-llm\e5-small\`에 받고 gguf(f16)로 바꿔 llama.cpp 서버(`/v1/embeddings`)로 쓴다. 모듈은 `vector.py`(벡터·코사인·서버 호출, 루프백·사설 IP 숫자 주소만)·`hybrid.py`(RRF)·`embed.py`이고 `search.py`는 그대로 글자 검색만 한다.

```powershell
# 서버(8620). 질의·카드 임베딩에 필요하다
%USERPROFILE%\plant-llm\llama-b13171-vulkan\llama-server.exe -m %USERPROFILE%\plant-llm\models\multilingual-e5-small-f16.gguf --embedding --pooling mean --host 127.0.0.1 --port 8620 --alias multilingual-e5-small -c 512 -ub 512 -b 512
uv run plantkb embed [--url http://127.0.0.1:8620/v1] [--gguf 경로]   # kb-pack/vectors.bin·vectors.json (build를 다시 하면 pack_hash가 달라져 다시 만들어야 함)
uv run plantkb search "질문" --mode text|vector|hybrid [--w-vec 0.5] [--min-sim 0.80]
uv run plantkb eval --split dev --mode hybrid
```

- 변환: `convert-venv\Scripts\python.exe src\llama.cpp\convert_hf_to_gguf.py <e5-small-conv> --outtype f16 --outfile models\multilingual-e5-small-f16.gguf`. 이 모델의 `config.json`은 `architectures`가 `BertModel`이라 변환기가 BPE 사전 토크나이저를 못 알아본다. 그래서 받은 폴더를 복사해 `architectures`만 `XLMRobertaModel`로 바꾼 사본으로 변환했다(가중치·토크나이저 파일은 그대로). 또 convert-venv의 protobuf(4.25.9)가 sentencepiece 0.2.3과 맞지 않아 다른 venv의 protobuf 7.x `google/protobuf` 폴더를 임시로 `PYTHONPATH` 앞에 두고 `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python`으로 돌렸다(convert-venv에는 아무것도 설치하지 않았다). 결과 gguf: 242,360,128바이트, sha256 `17df79826a38354b9632e412a9ad9840ee5581cf3637ea13a88162c5a4a310c8`.
- 변환 확인: 모델 카드(README)의 사용 예 입력(영어·중국어 질의 둘, 문단 둘)을 같은 입력으로 transformers 원본과 gguf 서버에 넣어 점수(×100)를 견줬다. 원본 `[[92.73, 75.96], [74.38, 90.61]]`, gguf `[[92.65, 75.70], [74.95, 90.79]]`로 차이는 0.6 이내다(f16). 카드에는 점수 값이 적혀 있지 않았다.
- 카드 임베딩: `passage: <title>\n<text>`, 1,114장, 차원 384, 약 6초, 줄인 카드 0장. 질의 하나: text 0.4ms, vector 약 14ms, hybrid 약 15ms(질의 임베딩이 대부분).
- 정한 값(dev만으로, 미리 정한 격자): `rrf_k` 60, `candidates` 50, `w_vec` **0.5**(0.5·1·2 중 영어 hit@5 21·20·19), `min_sim` **0.80**(vector에서 정답 있는 질문의 맞음을 잃지 않는 가장 높은 값. 영어는 0.80, 한국어는 0.81까지). 답 없음은 못 가른다: 답 없음 최고 유사도 0.81~0.86, 정답 있는 질문의 최고 유사도 0.84~0.93으로 겹쳐서 0.80에서는 다섯 개 모두 답을 낸다.

개발용 결과(정답 있는 25개, 다섯 장, 영역 없이):

| 방식 | 언어 | hit@5 | hit@1 | MRR | 답 없음에 답을 냄 |
|---|---|---|---|---|---|
| text(9.0) | 영어 | 20 | 13 | 0.635 | 3/5 |
| text(9.0) | 한국어 | 2 | 2 | 0.080 | 2/5 |
| vector(0.80) | 영어 | 17 | 16 | 0.650 | 5/5 |
| vector(0.80) | 한국어 | 10 | 8 | 0.360 | 3/5 |
| hybrid w 0.5 | 영어 | 21 | 14 | 0.680 | 5/5 |
| hybrid w 0.5 | 한국어 | 10 | 8 | 0.360 | 3/5 |
| hybrid w 1 | 영어 / 한국어 | 20 / 10 | 14 / 8 | 0.657 / 0.360 | 5/5 / 3/5 |
| hybrid w 2 | 영어 / 한국어 | 19 / 10 | 15 / 8 | 0.661 / 0.360 | 5/5 / 3/5 |

영역을 주면(`--area-hint`) 영어 hit@5: text 22, vector 22, hybrid(w 0.5) 24. 놓친 질문(hybrid w 1, 영어): S01, S09, S11, S29, S35. 시험용(test2)은 아직 돌리지 않았다.

## 알게 된 한계

- 기법 설명 앞부분만 `text`에 들어가므로 모델에 보이는 글에는 분석(탐지 요령)이 거의 없다. 검색에는 쓰이지만 보이지는 않는다(설계서 2.3절대로 `text`는 1,000자).
- 한국어 질문은 카드가 영어라 한글 낱말이 거의 걸리지 않는다(시험이 재는 것). 조사 처리는 하지 않았다.
- 질문에 카드 번호(`T1110`, 리다이렉트로 풀린 옛 번호 포함)가 그대로 들어 있으면 그 카드를 맨 앞에 두고 `min_score`와 상관없이 결과에 남긴다(점수는 최고점 + 0.001). 상위 번호 토큰으로 딸려 온 하위 기법은 문턱을 따른다.
- 제품 문서 `url`은 `site + 파일 경로(.md 뺌)`로 만든 것이라 **대략 맞는 주소**다. 실제 페이지가 있는지는 확인하지 못했다. Microsoft 문서는 `docs/` 이하 경로가 사이트 경로와 같다고 가정했다(예 `…/sql/relational-databases/errors-events/mssqlserver-9002-database-engine-error`). Guacamole는 `…/doc/gug/<파일 이름>`으로 만들었고 원본이 `.md`(MyST)라 실제 사이트의 경로와 다를 수 있다.
- 제품 문서의 `[!INCLUDE]`로 끼워 넣어지는 공용 문단은 원본 저장소의 다른 파일이라 들어오지 않는다. 표 안의 `|` 줄은 글 그대로 남아 읽기 불편한 카드가 있다.
- 제품 문서 `ms-sql`의 오류 18456 문서에서 소제목 이름의 `\`, `\\\\` 같은 이스케이프가 제목에 남는다(마크다운 이스케이프를 풀지 않았다).
- 폐기된 기법을 설명하는 카드는 없다. 옛 번호로 찾으면 리다이렉트로 새 번호 카드를 준다(도착 기법이 카드로 남은 경우만).

## 검색 시험 2차 결과(2026-12-18): 글자 검색과 뜻 검색

새 시험용 질문 52개(정답 있는 것 44, 답 없음 8)로 세 방식을 한 번씩 돌렸다. 기준과 규칙은 돌리기 전에 `eval/ROUND2.md`에 고정했다. 질문은 카드와 1차 질문을 보지 않은 다른 에이전트가 썼고, 정답은 어느 방식도 돌려 보기 전에 정했다. 뺀 질문은 없다.

| | 글자 검색(`text`) | 뜻 검색(`vector`) | 섞어 찾기(`hybrid`) |
|---|---|---|---|
| 영어 질문, 다섯 장 안에 정답 | **38** | 38 | 37 |
| 영어 질문, 첫 장이 정답 | 32 | 26 | 32 |
| 한국어 질문, 다섯 장 안에 정답 | 6 | 22 | **23** |
| 한국어 질문, 첫 장이 정답 | 6 | 16 | 19 |
| 답 없음 8개에 답을 낸 수(영어 / 한국어) | 7 / 2 | 8 / 6 | 8 / 6 |
| 질의 하나의 시간 | 0.4ms | 33ms | 33ms |

- **미리 정한 규칙으로는 기본 방식을 바꾸지 않는다.** 글자 검색을 기본으로 두고, 뜻 검색과 섞어 찾기는 코드를 남기고 꺼 둔다.
  - (가) 영어에서 3개 이상 더 맞힘: 섞어 찾기가 한 개 적다(37 대 38).
  - (나) 영어에서 적지 않고 한국어에서 10개 이상 더 맞힘: 한국어는 17개 더 맞혔지만 영어가 한 개 적어 맞지 않는다.
- 영어 질문에서는 세 방식이 사실상 같다(한 개 차이는 효과라고 말하지 않기로 했다). 섞어 찾기는 글자 검색이 맞힌 셋을 놓치고 놓친 둘을 맞혔다.
- **한국어 질문은 뜻 검색이 있어야 찾는다**(6 → 23). 다만 한국어 보안 질문은 30개 가운데 12개뿐이다. 한국어 질문으로 영어 카드를 찾는 일을 이 작은 모델이 잘하지 못한다.
- **자료에 없는 질문은 어느 방식도 가르지 못한다.** 영어로 물으면 여덟 개 가운데 일곱이나 여덟에 답을 낸다. 문턱이 아니라 모델이 "이 글은 내 질문과 상관없다"고 판단해야 한다.
- 세 방식이 모두 놓친 영어 질문은 둘이다: 백신 서비스를 멈추고 실시간 보호를 끈 것, 같은 바깥 주소로 일정한 간격의 통신을 보내는 것.
- 1차에서 턱걸이였던 글자 검색이 새 질문에서는 86%(38/44)다. 1차 질문이 더 어려웠거나 수가 적어 흔들린 것이다. 두 번을 합치면 69개 가운데 58개다.
- 임베딩 모델: `intfloat/multilingual-e5-small`(MIT, revision `614241f6…`). 원본을 받아 해시를 대조하고 이 PC의 llama.cpp(b13171)로 직접 변환했다(gguf sha256 `17df7982…10c8`, 242MB). 모델은 하나만 쟀다. 다른 임베딩 모델과 견준 것이 아니다.
- 결과 파일: `eval/results/test2-20261218-120553.json`(text), `…120557.json`(vector), `…120601.json`(hybrid).
