"""시험용 첨부 묶음의 임자 맞추기.

공용 `attach.claim`은 아직 어느 문서에도 붙지 않은 묶음을 **올린 사람**만 붙일 수 있게 한다(공용-변경-기록.md).
실제 화면에서는 저장하는 사람이 첨부 탭에서 먼저 올리므로 임자가 같다. 시험은 묶음을 서비스로 바로 만들기 때문에
임자가 비어 있어, 저장할 사람의 것으로 맞춰 준다.
"""

from __future__ import annotations

from mes.modules.sy.models import SyAttachGroup


def own_attach(client, group_seq: int | None) -> int | None:
    """아직 붙지 않은 묶음의 올린 사람을 이 클라이언트의 로그인 사용자로 맞춘다. 묶음 번호를 그대로 돌려준다."""
    if not group_seq:
        return group_seq
    me = client.get("/api/v1/mes/auth/me")
    if me.status_code != 200:
        return group_seq
    with client.app.state.system.database.session() as s:
        g = s.get(SyAttachGroup, group_seq)
        if g is not None and g.src_seq is None:
            g.created_by = me.json()["user"]["user_seq"]
    return group_seq
