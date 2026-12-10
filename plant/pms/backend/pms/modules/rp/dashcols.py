"""대시보드·리포트 화면(06-01·02·03·12·13)이 같이 쓰는 시트·머리 칸 정의 도우미. 칸 정의는 `(이름, 이름표, 형식)` 한 줄이다."""

from __future__ import annotations

from plant_common.screen import F, Sheet


def cols(*specs):
    """`("name", "라벨")` 또는 `("name", "라벨", "type")` → 읽기 전용 칸. 라벨이 `.`로 시작하면 숨김 칸."""
    out = []
    for sp in specs:
        name, label = sp[0], sp[1]
        typ = sp[2] if len(sp) > 2 else "text"
        hidden = label.startswith(".")
        out.append(F(name, label[1:] if hidden else label, typ, readonly=True, hidden=hidden))
    return out


def sheet(sid: str, label: str, key: list[str], *specs, dblclick: str | None = None) -> Sheet:
    return Sheet(id=sid, label=label, key=key, columns=cols(*specs), editable=False, row_add=False, row_delete=False, dblclick_jump=dblclick)


def respond(res: dict, head_extra: dict | None = None) -> dict:
    """`{head, sheets: {id: [행]}}` → 공용 응답 `{head, sheets: {id: {rows}}}`."""
    head = {**(res.get("head") or {}), **(head_extra or {})}
    return {"head": head, "sheets": {k: {"rows": v} for k, v in res["sheets"].items()}}
