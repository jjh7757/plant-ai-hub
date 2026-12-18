"""가설 중심 조사(AI 19)에서 **모델에 보이는 글**. `[lg.investigate] hypotheses`가 `off`가 아닐 때만 쓴다.

- 지침 네 줄(`HYPO_RULES`, 설계서 5절)은 지금 있는 지침의 맨 뒤 번호 다음에 붙인다(`kb_guide.add_rules`와 같은 방식). 앞 지침의 번호는 바꾸지 않는다.
- 성격별 기본 목록(`DEFAULT_LISTS`, 4.3절), 되묻기 글(`REASK_*`, 4.5절), 목록 머리 글(`LIST_HEAD`, 4.6절)은 설계서 글 그대로다.
- 2026-12-18 어떤 모델로도 돌리기 전에 고정했다(설계서 8.2절). 글을 고치면 `GUIDE_SHA`가 바뀌고 `tests/test_hypotheses.py`가 깨진다.
  고치게 되면 12의 시험용 넷도 개발용으로 내려야 한다(설계서 8.2절, 12의 2.3절).

`guidance.py`(AI 12)·`kb_guide.py`(AI 16)·`work_guide.py`(AI 17)와 섞지 않으려고 따로 둔다. 사고·서버·포트의 이름을 적지 않는다.
"""

from __future__ import annotations

import hashlib
import json

# 5절 지침 문구. 설계서의 줄 바꿈(들여 쓴 이어지는 줄)은 한 줄로 이었다
HYPO_RULES = (
    "기록을 두 번 이상 조회한 뒤 hypothesize로 가설을 둘이나 셋 낸다. 가설마다 그것을 떠올린 기록의 ref를 basis에 적는다. "
    "보안 지식 카드를 찾았으면 그 ref를 card에 적는다. 경보 제목만 보고 가설을 내지 않는다.\n",
    "허브가 가설마다 [확인 목록]을 준다. 안 봄 항목을 조회하며 가설을 확인한다. 수집 안 함·모름 항목은 그 기록에 흔적이 없다는 것을 "
    "아무 일도 없었다는 뜻으로 읽지 않는다.\n",
    "가설이 다른 경보의 흔적에 기대면 목록에 잇는 기록 항목이 생긴다. 잇는 기록을 찾아보고, 있으면 conclude의 link에 그 ref를 적는다. "
    "없으면 그 가설을 원인으로 삼을 근거가 약하다.\n",
    "conclude의 hypotheses에 가설마다 채택·버림·판단 못함과 까닭을 적는다. 채택은 하나까지다.\n",
)

# 4.3절 성격별 기본 목록: 성격 → ((기록 종류, 봐야 하는 것), …). 사고·서버·포트의 이름이 없는 고정 표다.
# 오탐의 "통신 또는 로그"는 경보를 만든 기록 종류다(허브가 경보 출처로 정한다: 방화벽 경보면 통신, 아니면 로그). 점검 이력은 항목이 아니다
DEFAULT_LISTS = {
    "침해": (("로그인", "들어온 길"), ("프로세스", "무엇이 돌았나"), ("통신", "어디로 닿으려 했나"), ("변경", "무엇을 바꿨나")),
    "장애·실수": (("변경", "무엇이 바뀌었나"), ("로그", "어떤 오류가 났나"), ("프로세스", "무엇이 떠 있나")),
    "승인된 작업": (("변경", "[승인된 작업]과 견줄 흔적"), ("프로세스", "[승인된 작업]과 견줄 흔적")),
    "오탐": (("통신 또는 로그", "경보를 만든 원 기록을 직접 봤나"),),
}
ALERT_RECORD = "통신 또는 로그"

# 4.5절 되묻기 글(고정 문구, 가설 번호·항목 번호·기록 종류·서버만 끼운다)
REASK_HEAD = "결론을 아직 받지 않았다. 채택한 가설 {h}의 확인 목록에 아직 보지 않은 항목이 {n}개 있다.\n"
REASK_ITEM = "{item} · {host}의 {record} · {needs}\n"
REASK_TAIL = ("항목마다 그 기록을 조회하거나, 조회할 수 없는 까닭을 unknowns에 적는다. 보지 않고 결론을 내면 가능성은 높음이 될 수 없다.\n"
              "그런 다음 conclude를 다시 부른다.")
# 가설 없이 낸 결론의 되묻기 글(2026-12-18 검토로 더함. 설계서 4.5절의 되묻기와 같은 한 번을 쓴다). 끼우는 값은 없다
REASK_NO_HYPO = ("결론을 아직 받지 않았다. 가설을 세우지 않고 결론을 냈다.\n"
                 "hypothesize로 가설을 둘이나 셋 내고, 허브가 준 [확인 목록]으로 가설을 확인한다. 가설 없이 낸 결론은 가능성이 높음이 될 수 없다.\n"
                 "그런 다음 conclude를 다시 부른다.")

# 4.6절 목록 머리 글
LIST_HEAD = "[확인 목록] 허브가 가설마다 만든 목록이다. 상태는 이 조사의 조회 기록으로 허브가 센 것이다."

# 4.4절 잇는 기록 항목과 허브의 글
LINK_RECORD = "잇는 기록"
LINK_NEEDS = "그 기록과 이번 경보를 잇는 기록(같은 세션, 같은 프로그램, 같은 대상)"
LINK_STEP = "이 원인과 이번 경보를 잇는 기록을 조사에서 찾지 못했다. 앞 사건과 이번 경보가 같은 행위자인지 먼저 확인한다."

# 4.5절 볼 수 없는 항목을 unknowns에 더하는 글. `모름`은 "모으지 않는다"가 아니므로 따로 쓴다(설계서와 다른 점, 구현 보고 참고)
UNKNOWN_NOT_COLLECTED = "{host}의 {record} 기록은 모으지 않아 {needs}를 확인할 수 없다."
UNKNOWN_BLIND = "{host}의 기록으로는 {needs}를 볼 수 없어 확인할 수 없다."
UNKNOWN_STATE = "{host}의 {record} 기록을 모으는지 구성 정보로 확인하지 못해 {needs}를 확인할 수 있는지 모른다."
BLOCKED_NOTE = "허용된 통신은 기록에 없다"
BLIND = "(볼 수 없음)"
NO_HOST = "(서버 모름)"

# 도구 `hypothesize`와 `conclude`의 `hypotheses` 칸 설명, 허브가 돌려주는 결과 글
HYPO_DESC = "기록을 조회한 뒤 가설을 둘이나 셋 낸다. 허브가 가설마다 [확인 목록]을 만든다. 조사 한 건에 두 번까지, 모두 다섯 개까지"
ITEMS_DESC = "가설(처음에는 2~3개, 두 번째는 1~3개)"
NAME_DESC = "가설 한 문장(100자 이내)"
NATURE_DESC = "가설의 성격 하나"
HOST_DESC = "확인할 서버 이름(선택)"
CARD_DESC = "이 조사에서 kb_search가 보여 준 카드의 ref(선택)"
BASIS_DESC = "이 가설을 떠올린 기록의 ref(R로 시작, 1~5개)"
CONCLUDE_DESC = "가설마다 판정 하나. 채택은 하나까지"
ID_DESC = "가설 번호(H1 꼴)"
VERDICT_DESC = "채택·버림·판단 못함"
WHY_DESC = "까닭(200자 이내)"
LINK_DESC = "잇는 기록 항목이 있을 때 그 기록의 ref(선택)"
TOO_EARLY = "기록을 먼저 조회한다."
TOO_MANY_ROUNDS = "이 조사의 hypothesize 횟수를 다 썼다. 지금 가설로 확인한다."
BAD_ITEMS = "items는 가설 {lo}~{hi}개의 목록이다."
NONE_TAKEN = "받은 가설이 없다. basis에는 이 조사에서 본 기록의 ref를 적는다."
TAKEN = "가설 {ids}를 받았다. 확인 목록은 마지막 글 끝의 [확인 목록]에 있다."
DROPPED = " 뺀 가설 {n}개(근거 ref가 이 조사에서 보여 준 것이 아니거나, 모양이 틀리거나, 모두 다섯 개를 넘었다)."

GUIDE_SHA = hashlib.sha256(json.dumps(
    [HYPO_RULES, DEFAULT_LISTS, ALERT_RECORD, REASK_HEAD, REASK_ITEM, REASK_TAIL, REASK_NO_HYPO, LIST_HEAD, LINK_RECORD, LINK_NEEDS, LINK_STEP,
     UNKNOWN_NOT_COLLECTED, UNKNOWN_BLIND, UNKNOWN_STATE, BLOCKED_NOTE, BLIND, NO_HOST, HYPO_DESC, ITEMS_DESC, NAME_DESC, NATURE_DESC, HOST_DESC,
     CARD_DESC, BASIS_DESC, CONCLUDE_DESC, ID_DESC, VERDICT_DESC, WHY_DESC, LINK_DESC, TOO_EARLY, TOO_MANY_ROUNDS, BAD_ITEMS, NONE_TAKEN, TAKEN, DROPPED],
    ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
