"""모델 답 검사(review.py): 지시문 샘·가명 토큰·마크다운·빠진 사실·지어낸 값·반말은 버리고 고정 문구로 답한다. 정상 답은 통과한다."""

import httpx

from helpdesk.config import load_rules
from helpdesk.flow import Flow
from helpdesk.hubclient import HubClient
from helpdesk.review import review, strip_markdown

from .fakehub import DELEG, FakeHub

RULES = load_rules()
LOCKED = {"status": "잠김", "status_raw": "잠김", "fail_count": 5, "locked_at": "2027-01-19T08:55:00", "emp_no": "P001", "user_id": "P002"}
FIXED_LOCKED = RULES["text"]["T-LOCKED"].format(system="PMS", locked_at="2027-01-19 08:55", fail_count=5)

# 2026-12-17 시연 서버에서 사내 3B 모델(kanana)이 실제로 낸 T-LOCKED 답 두 개(PMS·그룹웨어)
REAL_PMS = """귀하의 요청은 사내 IT 헬프데스크 안내문 정련입니다.
아래 문장은 자료의 사실만을 반영해 정중하게 작성하였습니다.
계정 조치는 직원이 화면의 [잠금 해제 요청] 버튼을 통해 요청하면 IT 운영 담당이 확인 후 처리합니다.
계정 조치(승인, 해제 등)에 대해 약속하지 않습니다.
다른 사람의 계정에 대해 언급하지 않습니다.

---

**안내문**

귀하의 시스템 계정(P001)이 현재 잠겨 있습니다.
- 잠금 시각: 2027-01-19 08:55:00
- 실패 횟수: 5회
- 잠금 해제 요청은 화면의 [잠금 해제 요청] 버튼을 통해 IT 운영 담당에게 요청해 주시기 바랍니다.
담당자는 확인 후 처리합니다."""
REAL_GW = """시스템 안내드립니다.

귀하의 계정(P001)은 현재 잠겨 있습니다.
잠금 해제 요청은 화면의 [잠금 해제 요청] 버튼을 통해 IT 운영 담당에게 요청해 주시기 바랍니다.
담당자는 요청 내용을 확인한 후 승인 처리합니다."""

GOOD = "PMS 계정이 2027-01-19 08:55에 비밀번호 5회 실패로 잠겼습니다. 화면의 [PMS 잠금 해제 요청] 버튼으로 요청하시면 IT 운영 담당이 확인한 뒤 처리합니다."


def check(text, tid="T-LOCKED", system="pms", item=None, fixed=FIXED_LOCKED):
    return review(text, tid, rules=RULES, fixed=fixed, system=system, item=LOCKED if item is None else item)


def run(hub: FakeHub, text: str):
    c = HubClient("http://hub", "helpdesk", "s", DELEG, transport=httpx.MockTransport(hub))
    return Flow(c, RULES).handle(7, text)


# ---------------------------------------------------------------- 실제로 나온 답


def test_real_kanana_answers_are_dropped_with_reasons():
    _, why = check(REAL_PMS)
    assert {"leak", "token", "need:{system}", "length"} <= set(why), why  # "시스템 계정(P001)": 어느 시스템인지가 없다
    _, why = check(REAL_GW, system="gw", fixed=RULES["text"]["T-LOCKED"].format(system="그룹웨어", locked_at="x", fail_count=5))
    assert "token" in why and "need:{system}" in why, why


def test_flow_posts_fixed_text_when_model_leaks_and_keeps_button():
    for raw in (REAL_PMS, REAL_GW):
        hub = FakeHub()
        hub.accounts["pms"] = LOCKED
        hub.converse_resp = (200, {"text": raw})
        out = run(hub, "PMS 로그인이 안 돼요")
        rep = hub.calls("/reply")[0]
        assert out.source == "fixed" and out.dropped and out.template_id == "T-LOCKED"
        assert rep["text"] == FIXED_LOCKED == out.text
        assert rep["proposal"] == {"kind": "unlock", "system": "pms"}  # 버튼은 그대로
        for bad in ("P001", "**", "안내문", "정련", "---", "약속하지"):
            assert bad not in rep["text"]


# ---------------------------------------------------------------- 하나씩


def test_instruction_leak_is_dropped():
    for leak in ("사실: PMS 계정이 잠겼습니다.", "아래 문장은 자료의 사실만으로 작성했습니다.", "계정 조치를 약속하지 않습니다.",
                 "문장틀 T-LOCKED에 따라 안내합니다.", "‹자료 ref=\"R-pms\"› 내용입니다."):
        _, why = check(leak + " " + GOOD)
        assert "leak" in why, leak


def test_leftover_pseudonym_token_or_mask_is_dropped():
    for t in (GOOD.replace("PMS 계정이", "PMS 계정(P001)이"), GOOD + " C012님께도 알렸습니다.", GOOD.replace("화면의", "[메일 삭제]의")):
        _, why = check(t)
        assert "token" in why, t


def test_markdown_is_removed_and_clean_answer_passes():
    md = "## PMS 계정 잠김 안내합니다.\n\n**PMS 계정이 2027-01-19 08:55에 비밀번호 5회 실패로 잠겼습니다.**\n\n" \
         "- 화면의 [PMS 잠금 해제 요청] 버튼으로 요청하시면 IT 운영 담당이 확인한 뒤 처리합니다."
    text, why = check(md)
    assert why == [] and "**" not in text and "#" not in text and not text.startswith("-") and "\n" not in text
    assert strip_markdown("---\n> 인용입니다.\n1. 첫째입니다.\n`코드`입니다.") == ("인용입니다. 첫째입니다. 코드입니다.", True)


def test_list_fragments_and_plain_style_are_dropped():
    for t in (GOOD + "\n- 잠금 시각: 2027-01-19 08:55", "PMS 계정 잠김. [PMS 잠금 해제 요청] 버튼으로 요청 바람.",
              "PMS 계정이 잠겼다. [PMS 잠금 해제 요청] 버튼으로 요청한다.", GOOD[:-10] + "…"):
        _, why = check(t)
        assert "style" in why, t


def test_missing_required_facts_are_dropped():
    _, why = check("계정이 잠겼습니다. 버튼을 눌러 주십시오.")
    assert "need:{system}" in why and any(w.startswith("need:잠금") for w in why)
    _, why = check("PMS 계정이 잠겼습니다. IT 운영 담당에게 문의해 주십시오.")  # 다음 할 일(요청 버튼)이 없다
    assert why == ["need:잠금\\s*해제\\s*요청"]


def test_invented_numbers_words_and_promises_are_dropped():
    assert "number" in check(GOOD.replace("5회", "7회"))[1]
    assert "latin" in check(GOOD + " Please contact the helpdesk 요청합니다.")[1]
    assert "promise" in check(GOOD.replace("확인한 뒤 처리합니다", "바로 해제해 드리겠습니다"))[1]
    assert "promise" in check(GOOD + " 잠금이 해제되었습니다.")[1]
    assert "length" in check(" ".join([GOOD] * 3))[1]


def test_normal_answers_pass_for_other_templates():
    perm = {"status": "사용", "groups": ["EMP", "PURCHASE"]}
    fixed = RULES["text"]["T-NO-PERM"].format(system="ERP", groups="EMP, PURCHASE")
    ok = "ERP 계정의 지금 그룹은 EMP, PURCHASE입니다. 다른 권한은 부서장 결재를 거쳐 ERP 관리자가 부여합니다."
    assert check(ok, "T-NO-PERM", "erp", perm, fixed)[1] == []
    assert check(ok.replace(", PURCHASE", ""), "T-NO-PERM", "erp", perm, fixed)[1] == ["need:groups"]
    other = RULES["text"]["T-OTHER-PERSON"]
    assert check("다른 분의 계정은 확인해 드릴 수 없습니다. 본인이 직접 문의하시도록 안내해 주세요.", "T-OTHER-PERSON", None, {}, other)[1] == []
    fwd = RULES["text"]["T-FORWARDED"]
    assert check("말씀하신 증상을 IT 운영 담당에게 넘겼습니다. 담당이 확인한 뒤 연락드리겠습니다.", "T-FORWARDED", None, {}, fwd)[1] == []
    assert check("증상을 IT 운영 담당에게 넘겼고 바로 처리해 드리겠습니다.", "T-FORWARDED", None, {}, fwd)[1] == ["promise"]
    gw = RULES["text"]["T-OK"].format(system="그룹웨어")
    assert check("그룹웨어 계정에는 문제가 없습니다. 브라우저를 다시 열어 로그인해 보십시오.", "T-OK", "gw", {"status": "사용"}, gw)[1] == []


def test_fixed_texts_themselves_pass_the_check():
    """모델이 고정 문구를 그대로 옮겨 써도 통과한다(검사가 지나치게 빡빡하지 않다)."""
    ctx = {"system": "PMS", "locked_at": "2027-01-19 08:55", "fail_count": 5, "groups": "EMP, PURCHASE"}
    item = {**LOCKED, "groups": ["EMP", "PURCHASE"]}
    for tid in RULES["model_check"]["need"]:
        fixed = RULES["text"][tid].format(**ctx)
        assert check(fixed, tid, "pms", item, fixed) == (fixed, []), tid
