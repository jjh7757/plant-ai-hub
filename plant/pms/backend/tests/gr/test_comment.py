"""04 댓글 (6.5절 `dv_comment`, 9.2절 `comment_add`·`comment_list`)."""

import pytest
from sqlalchemy import select

from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from pms.modules.gr import comment as cm
from pms.modules.gr import issue as iss
from pms.modules.gr import services as gr
from pms.modules.gr.models import DvComment

from .grkit import join, mkproj, mktask


@pytest.fixture()
def world(db, make_user):
    pm, dev = make_user("gcpm", ["PM"]), make_user("gcdev", ["GENERAL"])
    with db() as s:
        p = mkproj(s, "GC-1", pm=pm)
        join(s, p, dev, "팀원")
        t = mktask(s, p, "작업", stage="제작", assignee=dev)
        i = iss.create(s, pjt_seq=p.pjt_seq, title="이슈", type_cd="일정 지연", raised_by=dev, action_user_seq=dev)
        return dict(pm=pm, dev=dev, pjt=p.pjt_seq, task=t.task_seq, issue=i["issue_seq"])


def test_9_2_comment_add_and_list_in_order_with_author(db, world):
    """# 04 9.2: 댓글 쓰기는 `comment_seq`를 돌려주고, 목록은 오래된 순으로 작성자 이름과 함께 나온다. 주인 종류는 대소문자 무관."""
    with db() as s:
        a = gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body=" 확인했습니다. ", user_seq=world["dev"])
        b = gr.comment_add(s, owner_kind="issue", owner_key=world["issue"], pjt_seq=None, body="다음 주 입고 예정", user_seq=world["pm"])
        assert a["comment_seq"] and b["comment_seq"] > a["comment_seq"]
        rows = gr.comment_list(s, owner_kind="ISSUE", owner_key=str(world["issue"]))
        assert [r["body"] for r in rows] == ["확인했습니다.", "다음 주 입고 예정"]
        assert [r["user_seq"] for r in rows] == [world["dev"], world["pm"]] and rows[0]["user_name"]
        assert s.get(DvComment, a["comment_seq"]).pjt_seq == world["pjt"]  # pjt_seq를 안 줘도 이슈의 프로젝트로 채운다


def test_9_2_comment_validation(db, world):
    """# 04 6.5·9.2: 본문은 비면 안 되고 4000자 안. 주인 종류는 DVDOC·ISSUE·TASK만. 없는 이슈·작업은 404, 취소된 이슈는 조회만(4.3절)."""
    with db() as s:
        for bad in ("", "   "):
            with pytest.raises(Invalid):
                gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body=bad)
        with pytest.raises(Invalid):
            gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body="가" * 4001)
        assert gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body="가" * 4000)["comment_seq"]
        with pytest.raises(Invalid):
            gr.comment_add(s, owner_kind="RISK", owner_key="1", pjt_seq=world["pjt"], body="x")
        with pytest.raises(NotFound):
            gr.comment_add(s, owner_kind="ISSUE", owner_key="99999", pjt_seq=world["pjt"], body="x")
        with pytest.raises(NotFound):
            gr.comment_add(s, owner_kind="TASK", owner_key="99999", pjt_seq=world["pjt"], body="x")
        with pytest.raises(NotFound):
            gr.comment_add(s, owner_kind="DVDOC", owner_key="99999", pjt_seq=world["pjt"], body="x")
        iss.act(s, issue_seq=world["issue"], action="cancel", user_seq=world["pm"], params={"reason": "이슈 아님"})
        with pytest.raises(Conflict):
            gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body="x")
        assert gr.comment_list(s, owner_kind="ISSUE", owner_key=str(world["issue"]))  # 취소된 이슈의 지난 댓글은 읽을 수 있다


def test_9_2_task_comments_for_02_and_03(db, world):
    """# 04 6.5·9.2: 02·03이 쓰는 작업 댓글(주인 종류 TASK, 주인 키 = task_seq). 건수는 목록의 길이, 주인별로 센다."""
    with db() as s:
        gr.comment_add(s, owner_kind="TASK", owner_key=str(world["task"]), pjt_seq=world["pjt"], body="작업 메모", user_seq=world["dev"])
        gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body="이슈 메모", user_seq=world["dev"])
        assert len(gr.comment_list(s, owner_kind="TASK", owner_key=str(world["task"]))) == 1
        assert cm.counts(s, "ISSUE", [world["issue"], 777]) == {str(world["issue"]): 1}


def test_5_8_remove_only_my_comment_and_deleted_ones_leave_list(db, world):
    """# 04 5.8 댓글: 내 댓글만 삭제(is_deleted만 켠다). 지운 댓글은 목록에서 빠진다. 이미 지운 것은 404."""
    with db() as s:
        a = gr.comment_add(s, owner_kind="ISSUE", owner_key=str(world["issue"]), pjt_seq=world["pjt"], body="내 글", user_seq=world["dev"])["comment_seq"]
        with pytest.raises(Forbidden):
            cm.remove(s, comment_seq=a, user_seq=world["pm"])
        assert cm.remove(s, comment_seq=a, user_seq=world["dev"]) == {"comment_seq": a, "removed": True}
        assert gr.comment_list(s, owner_kind="ISSUE", owner_key=str(world["issue"])) == []
        assert s.scalars(select(DvComment.is_deleted).where(DvComment.comment_seq == a)).one() is True
        with pytest.raises(NotFound):
            cm.remove(s, comment_seq=a, user_seq=world["dev"])
