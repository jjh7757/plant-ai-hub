# rtread — RT 필름 선판독 서버

용접 방사선(RT) 필름 영상 한 장을 받아 **흔적이 보이는 자리**를 돌려주는 작은 HTTP 서버다(설계서 `docs/설계/50-AI/09-RT-선판독.md` 3·4절).
사내 추론 구역에서 돌고, AI 허브만 부른다. 이 서버는 **합격·불합격을 내지 않는다.** 판독·판정은 검사원이 한다.

## 실행

```powershell
cd plant/rtread
uv sync                       # 서버·시험(torch 없음)
uv sync --extra xpu           # 실제 판독에 필요한 torch(XPU). 용량이 크다
copy rtread.toml.example rtread.toml   # 경로·해시·키 파일을 채운다
uv run rtread hash C:\경로\r50_best.pt C:\경로\band_best.pt   # 승인 기록에 적을 해시
uv run rtread verify --config rtread.toml                    # 파일을 승인 해시와 대조(서버 없이)
uv run rtread serve --config rtread.toml                     # http://127.0.0.1:8610
uv run pytest
```

- 키는 파일(`api_key_file`)에 둔다. 명령 인자·환경 변수에 키 값을 쓰지 않는다. 가중치·키·`rtread.toml`은 저장소에 넣지 않는다(`.gitignore`).
- 서버는 인터넷으로 나가지 않는다. 영상은 메모리에서만 다루고 디스크에 쓰지 않는다.

## API

| 경로 | 인증 | 내용 |
|---|---|---|
| `POST /v1/rt/read` | `Authorization: Bearer <키>` | 본문 = 영상 바이트(`image/jpeg`·`image/png`·`image/tiff`). 헤더 `X-Request-Id`(40자 이하, `[A-Za-z0-9._-]`), `X-Image-Sha256`(소문자 hex 64자) 필수 |
| `GET /v1/rt/model` | 필요 | `model_cd`, `threshold_cd`, `threshold`, `files`(역할·**파일 이름만**·sha256), `verified_at`, `ok` |
| `GET /health` | 없음 | `{"ok": true\|false}` |

판독 응답(200): `request_id, sha256, status(흔적있음|흔적없음|확인불가), reason(null|띠없음), film_score, marks[{x,y,w,h,score,kind,kind_cd}], windows, image{w,h}, model_cd, threshold_cd, elapsed_ms`.
좌표는 보낸 영상의 화소 기준이다.

오류는 `{"error": 코드, "message": 한국어}`:

| 상태 | 코드 | 때 |
|---|---|---|
| 401 | `unauthorized` | 키 없음·틀림(`hmac.compare_digest`) |
| 400 | `bad_request` | 헤더 형식 |
| 409 | `hash_mismatch` | 받은 바이트의 SHA-256 ≠ `X-Image-Sha256` |
| 413 | `too_large` | 본문이 `max_body_mb` 초과(Content-Length로 먼저 거절, 없으면 받는 도중 끊음) |
| 415 | `unsupported_type` | 위 세 형식이 아님 |
| 422 | `bad_image` | 디코드 실패, 한 변이 `max_side_px` 초과, 한 변이 64화소 미만, 8·16비트가 아님 |
| 503 | `model_unverified` | 무결성 검사에 실패해 중지된 상태 |
| 500 | `server_error` | 추론 중 예외(메시지에 내부 정보 없음) |

검사 순서: 인증 → 모델 상태(503) → 헤더(400) → 본문 크기(413) → 형식(415) → 해시(409) → 디코드(422) → 판독.

## 설정(`rtread.toml`)

견본은 `rtread.toml.example`. `[server]`(host, port, api_key_file, max_body_mb, max_side_px, device `xpu`|`cpu`, reverify_minutes), `[model]`(model_cd, seg_file·seg_sha256, band_file·band_sha256), `[threshold]`(threshold_cd, value).

## 무결성 (04 5.3절 방식)

- 기동 때 두 파일의 SHA-256을 승인 해시와 비교한다. 하나라도 다르거나 없으면 **기동을 거부**한다(`serve`는 종료 코드 3). 모델은 검사에 쓴 그 바이트에서 만든다.
- 실행 중 `reverify_minutes`마다 다시 잰다(0이면 끔). 다르면 상태가 `중지`로 바뀌어 read·model은 503, `/health`는 `ok:false`다. 다시 맞아도 자동으로 풀리지 않는다. 재기동해야 한다.

## 구조

`windows.py`(순수 함수: 칸 좌표·상자·영상 변환, torch 없음), `reader.py`(검증된 판독 코드, torch는 여기서만), `model.py`(ResNet+FPN), `integrity.py`, `app.py`, `config.py`, `cli.py`.
판독 로직은 `plant-rt/code/rtread.py`·`model.py`(저장소 밖)를 그대로 옮겼다. `tests/test_windows.py`는 원래 코드가 낸 칸 좌표를 기대값으로 대조한다.
시험은 가짜 Reader로 torch 없이 돈다. 실제 가중치 시험은 `RTREAD_SEG`·`RTREAD_BAND`(와 `RTREAD_DEVICE`)를 주면 돌고, 없으면 건너뛴다.

## 한계

- **16비트 변환은 가정이다.** 학습 자료가 8비트 JPEG였다. 16비트(PNG·TIFF)는 0.5·99.5 백분위수로 잘라 0~255로 늘린다. 실제 디지털 RT 장비의 계조와 맞는지는 확인하지 않았다.
- **DICOM은 지원하지 않는다.** JPEG·PNG·TIFF(8·16비트)만 받는다. 3·4채널은 흑백으로 바꾼다.
- 영상 크기는 디코드한 뒤에 검사한다. 본문 한도(`max_body_mb`) 안에서 압축률이 아주 큰 영상은 디코드 때 메모리를 많이 쓸 수 있다.
- 한 번에 한 장만 추론한다(GPU 하나). 요청이 몰리면 줄을 선다.
- **띄운 직후 첫 요청들은 느리다.** 시연 PC(Intel Arc 내장 GPU)에서 새 영상 크기의 첫 요청은 1~3초, 그 뒤로는 요청당 0.14초(중앙값, 전송 포함)였다(2026-12-15).
- 키가 틀린 요청에는 본문을 읽지 않고 401을 돌려주고 연결을 닫는다. 큰 영상을 보내던 쪽은 응답 대신 연결 끊김을 볼 수 있다(인증 안 된 쪽의 본문을 읽지 않으려는 것이다).
- 밝기 폭이 거의 없는 영상(노출 과다·부족, 빈 영상)은 띠를 찾기 전에 `확인불가`(사유 `띠없음`)로 낸다(`windows.too_flat`, 축소 영상의 1~99% 폭 < 10). 띠 찾기 모델이 거의 검은 영상에도 띠를 그려 `흔적없음`을 낸 것을 꾸민 필름에서 찾았다. 실제 필름 사진 21,606장(모두 정상) 중 가장 좁은 폭은 11이라 실제 필름은 걸리지 않는다(`demo/README.md`).
- 직접 그린 필름에서는 모델이 잘 읽지 못한다(정상 80~90%를 흔적있음으로). 그런 그림으로 성능을 말하지 않는다.

## 확인한 것 (2026-12-15)

- `uv run pytest`: 56개 통과, 1개 건너뜀(실제 가중치 시험). 실제 가중치를 주고 `tests/test_reader_torch.py`도 통과.
- 실제 서버를 띄워 시험 필름 40장을 HTTP로 보냈다. 같은 필름을 판독 함수로 직접 판독한 결과와 분류·필름 점수가 40장 모두 같았다. 해시 틀림 409, 틀린 키 401, 깨진 영상 422. 로그에 키가 나오지 않는다.
- 공개 자료(AI 허브)로 학습한 모델이라 다른 장비·필름에서 성능이 같다는 보장이 없다(설계서 9절). 결함 크기(mm)는 재지 않는다.
