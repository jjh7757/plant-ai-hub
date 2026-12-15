"""RT 영상 AI 선판독의 연동 수신(AI 09 4.1절). 본문은 `qi/nde_ai.py`에 있고, 이 파일은 `autodiscover`가 앱을 만들 때 그것을 불러와 등록되게 한다.

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-28 RT 영상 가져오기 | `GET /if/v1/mes/ai/nde-media/{attach_seq}` | `hub-to-mes` |
| IF-AI-27 RT 선판독 결과 | `POST /if/v1/mes/ai/rt-results` | `hubr-to-mes`(`qi_nde_ai` 말고는 아무 표도 바꾸지 못한다) |

보내는 쪽 IF-AI-26(`POST /if/v1/hub/rt/requests`, 계정 `mes-to-hub`)은 촬영 기록 저장 때 `nde_ai.enqueue_new_images`가 쌓는다.
"""

from ..nde_ai import nde_media, rt_results  # noqa: F401  (불러오면 @if_endpoint가 등록된다)
