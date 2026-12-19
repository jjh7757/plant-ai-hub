"""잇는 길 확인(AI 20)에서 **모델에 보이는 글**. `[lg.investigate] link_check`가 `off`가 아닐 때만 쓴다.

- 지침 한 줄(`LINK_RULE`, 설계서 5절)은 지금 있는 지침의 맨 뒤 번호 다음에 붙인다(가설 지침이 켜져 있으면 그 뒤). 앞 지침과 12의 지침 9는 바꾸지 않는다.
- 첫 글의 `[앞 경보]` 구역(`SECTION_*`, 4.1절)의 첫 줄은 고정 문구다.
- 되묻기 글(`REASK_*`, 4.5절)은 고정 문구이고, 끼우는 값은 경보 번호·서버 이름(구성 정보의 이름)·기록 종류·상태·ref뿐이다.
- 글을 고치면 `GUIDE_SHA`가 바뀌고 `tests/test_link_check.py`가 깨진다(실측 전에 고정한다, 설계서 5절).

`hypo_guide.py`(AI 19)와 섞지 않으려고 따로 둔다. 사고·서버·포트·계정의 이름을 적지 않는다. "무엇을 찾으라"(예: 기록 안의 어느 값)를 적지 않는다(10절).
"""

from __future__ import annotations

import hashlib
import json

# 5절 지침 문구. 설계서의 줄 바꿈(들여 쓴 이어지는 줄)은 한 줄로 이었다
LINK_RULE = ("[앞 경보]가 있으면 conclude의 relations에 후보마다 이어짐·별개·판단 못함을 적는다. 이어짐이면 잇는 기록의 ref를 refs에 든다. "
             "시각이 가깝거나 서버가 가깝다는 것만으로 잇지 않는다. 잇는 기록을 찾지 못하면 판단 못함이 맞는 답이다.\n")

# 4.1절 [앞 경보] 구역. 첫 줄은 고정 문구, 후보 줄은 경보 번호·시각·서버·등급·정리한 제목(·앞 조사가 끝났으면 그 상태, D3와 같은 값)
SECTION_HEAD = "[앞 경보] 시각과 길로 고른 후보다. 관계가 있다는 뜻이 아니다. 기록으로 이어지는지 확인하고 정한다."
SECTION_ITEM = "경보 {alert} · {at} · {host} · {severity} · {title}"
SECTION_CASE = " · 앞 조사 {status}"
SECTION_LIKELIHOOD = " · 가능성 {likelihood}"
SECTION_VERDICT = " · 사람 판정 {verdict}"

# 4.5절 되묻기 글. "{번호}와의"는 숫자에 따라 조사가 틀리므로 "{번호}번과의"로 썼다(설계서와 다른 점)
REASK_HEAD = "결론을 아직 받지 않았다.\n"
REASK_ALERT = "앞 경보 {alert}번과의 관계를 판단 못함으로 적었다.\n"
REASK_PATH = "시스템 그래프에서 두 서버 사이의 길: {path}\n"
REASK_ITEMS = "이 길에서 모으는 기록은 이렇다.\n"
REASK_ITEM = "{host} · {record} · {state}\n"
REASK_ITEM_REFS = "{host} · {record} · {state} {refs}\n"
REASK_TAIL = ("서버 사이를 넘어간 흔적은 도착한 서버가 아니라 출발한 서버나 중간 서버에 남을 수 있다.\n"
              "안 봄 기록은 앞 경보 시각부터 이번 경보 시각까지 조회하고, 봤음 기록은 위의 ref를 다시 읽는다. 그런 다음 이어짐·별개·판단 못함을 다시 정한다.\n"
              "보고도 잇는 기록이 없으면 판단 못함이 맞는 답이다. 그런 다음 conclude를 다시 부른다.")
PATH_SEP = " → "
HOP_SEP = "·"

# 4.4절 셋째 줄: 볼 수 없는 항목을 unknowns에 더할 때 19의 4.5절 글(`hypo_guide.UNKNOWN_*`)의 {needs} 자리에 넣는 말
UNKNOWN_NEEDS = "앞 경보 {alert}번과 이어졌는지"

# conclude의 relations 칸 설명
RELATIONS_DESC = "[앞 경보]의 후보마다 판정 하나"
ALERT_DESC = "[앞 경보]의 경보 번호"
VERDICT_DESC = "이어짐·별개·판단 못함"
REFS_DESC = "잇는 기록(또는 별개라는 근거)의 ref(R로 시작, 1~5개). 판단 못함이면 비워도 된다"
WHY_DESC = "까닭(200자 이내)"

GUIDE_SHA = hashlib.sha256(json.dumps(
    [LINK_RULE, SECTION_HEAD, SECTION_ITEM, SECTION_CASE, SECTION_LIKELIHOOD, SECTION_VERDICT, REASK_HEAD, REASK_ALERT, REASK_PATH, REASK_ITEMS,
     REASK_ITEM, REASK_ITEM_REFS, REASK_TAIL, PATH_SEP, HOP_SEP, UNKNOWN_NEEDS, RELATIONS_DESC, ALERT_DESC, VERDICT_DESC, REFS_DESC, WHY_DESC],
    ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
