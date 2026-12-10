"""알림 카드와 메일 본문 (그룹웨어 01 7.12절 "카드 틀"·"가림").

- 카드 = 규칙의 틀(`card_title_tpl`·`card_head_tpl`·`card_lines`·`button_label`·`link_tpl`)을 `params`로 채운 것.
  `{자리표시자}`는 `params`에 **없으면 오류**(부른 문서의 실수), 값이 `None`이면 빈칸이다. `company`·`base_url`은 엔진이 채워 준다.
- 메일은 가린다(등급 `통제기술` = 건수와 링크 하나, `대외비` = 라벨이 `의견`으로 끝나는 줄 뺌). 알림함 카드는 가리지 않는다.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from html import escape
from typing import Any

PLACEHOLDER = re.compile(r"\{(\w+)\}")
BUILTIN = ("company", "base_url")  # 엔진이 채우는 자리표시자
CARD_MAX = 2000  # nt_item.card_json
OPINION_SUFFIX = "의견"


def placeholders(*tpls: str | None) -> set[str]:
    out: set[str] = set()
    for t in tpls:
        if t:
            out.update(PLACEHOLDER.findall(t))
    return out


def fmt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def render(tpl: str | None, values: dict[str, Any], where: str = "") -> str:
    """틀을 채운다. `values`에 키가 없으면 `ValueError`, 값이 `None`이면 빈칸."""
    if not tpl:
        return ""

    def sub(m: re.Match) -> str:
        k = m.group(1)
        if k not in values:
            raise ValueError(f"알림 값 '{k}'이(가) 없습니다({where or '카드 틀'}). params에 넣어 주십시오.")
        return fmt(values[k])

    return PLACEHOLDER.sub(sub, tpl)


def param_names(param_desc: str | None) -> set[str]:
    """규칙의 자리표시자 목록(`param_desc`)에서 이름을 읽는다. `{이름}`이 있으면 그것, 없으면 영문 낱말을 이름으로 본다."""
    if not param_desc:
        return set()
    braces = set(PLACEHOLDER.findall(param_desc))
    return braces or set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", param_desc))


def lines_of(rule_card_lines: str | None) -> list[dict]:
    """`nt_rule.card_lines`(JSON 목록 `[{label, value_tpl}]`)."""
    if not rule_card_lines:
        return []
    try:
        data = json.loads(rule_card_lines)
    except ValueError:
        return []
    return [{"label": str(d.get("label", "")), "value_tpl": str(d.get("value_tpl", ""))} for d in data if isinstance(d, dict)]


def dump_lines(lines: list[dict]) -> str:
    return json.dumps([{"label": d["label"], "value_tpl": d["value_tpl"]} for d in lines], ensure_ascii=False)


def build_card(rule, values: dict[str, Any]) -> dict:
    """채운 카드 `{title, head, lines[{label, value}], button, subject}`. `subject`는 메일 제목(채운 것)."""
    where = rule.rule_cd
    card = {
        "title": render(rule.card_title_tpl, values, where),
        "head": render(rule.card_head_tpl, values, where),
        "lines": [{"label": ln["label"], "value": render(ln["value_tpl"], values, where)} for ln in lines_of(rule.card_lines)],
        "button": rule.button_label or "자세히 보기",
        "subject": render(rule.mail_subject_tpl, values, where),
    }
    return fit(card)


def fit(card: dict) -> dict:
    """`card_json` 한도(2000자)에 맞춘다. 넘으면 항목 줄 값을 줄여 간다."""
    limit = 200
    while len(json.dumps(card, ensure_ascii=False)) > CARD_MAX and limit >= 10:
        for ln in card["lines"]:
            if len(ln["value"]) > limit:
                ln["value"] = ln["value"][: limit - 1] + "…"
        limit //= 2
    if len(json.dumps(card, ensure_ascii=False)) > CARD_MAX:
        card["head"] = card["head"][:100]
        card["lines"] = card["lines"][:6]
    return card


def with_remind_line(card: dict, n: int, days_waiting: int | None) -> dict:
    """리마인더: 같은 카드에 "다시 알림 n회째 · 결재대기 d영업일" 줄을 붙인다(7.12절)."""
    out = json.loads(json.dumps(card, ensure_ascii=False))
    text = f"{n}회째" + (f" · 결재대기 {days_waiting}영업일" if days_waiting is not None else "")
    out["lines"] = [ln for ln in out["lines"] if ln.get("label") != "다시 알림"] + [{"label": "다시 알림", "value": text}]
    return fit(out)


def dumps(card: dict, *, screen: bool = True) -> str:
    d = dict(card)
    if not screen:
        d["screen"] = False  # 화면 알림은 끄고 메일만 쓰는 건(알림함에 보이지 않는다)
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def loads(card_json: str | None) -> dict:
    try:
        d = json.loads(card_json or "{}")
    except ValueError:
        d = {}
    d.setdefault("title", "")
    d.setdefault("head", "")
    d.setdefault("lines", [])
    d.setdefault("button", "자세히 보기")
    return d


# 알림함이 화면 알림이 아닌 건을 거르는 조건(SQL `LIKE`)
HIDDEN_MARK = '%"screen":false%'


# ---------------------------------------------------------------- 메일 가림 (7.12절 "가림")


def masked_lines(card: dict, grade_name: str | None) -> list[dict]:
    """대외비면 의견 줄을 뺀다."""
    lines = card.get("lines", [])
    if grade_name == "대외비":
        return [ln for ln in lines if not str(ln.get("label", "")).strip().endswith(OPINION_SUFFIX)]
    return lines


def absolute(base_url: str, link: str | None) -> str:
    base = (base_url or "").rstrip("/")
    return f"{base}{link}" if link and link.startswith("/") else (link or base)


def card_html(card: dict, url: str, *, lines: list[dict] | None = None) -> str:
    rows = "".join(f"<tr><td style=\"color:#666;padding-right:12px\">{escape(str(ln['label']))}</td>"
                   f"<td>{escape(str(ln['value']))}</td></tr>" for ln in (card.get("lines", []) if lines is None else lines))
    head = f"<div style=\"margin:4px 0\">{escape(card.get('head', ''))}</div>" if card.get("head") else ""
    return (f"<div style=\"border:1px solid #ccc;border-radius:6px;padding:10px;margin:8px 0\">"
            f"<div style=\"font-weight:bold\">{escape(card.get('title', ''))}</div>{head}"
            f"<table>{rows}</table><div style=\"margin-top:6px\"><a href=\"{escape(url, quote=True)}\">"
            f"{escape(card.get('button') or '자세히 보기')}</a></div></div>")


def restricted_html(n: int, url: str) -> str:
    return (f"<div style=\"border:1px solid #ccc;border-radius:6px;padding:10px;margin:8px 0\">"
            f"보안 등급 알림 {n}건 — 그룹웨어에서 확인하세요<div style=\"margin-top:6px\">"
            f"<a href=\"{escape(url, quote=True)}\">그룹웨어에서 보기</a></div></div>")


def page_html(company: str, heading: str, inner: str) -> str:
    return (f"<div style=\"font-family:sans-serif\"><h3>{escape(heading)}</h3>{inner}"
            f"<p style=\"color:#999;font-size:12px\">{escape(company)} 그룹웨어 알림 메일입니다.</p></div>")
