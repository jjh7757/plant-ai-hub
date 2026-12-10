"""③ 코드·환경설정·채번·로그인 정책·메뉴·전자결재문서설정 화면 묶음이 함께 쓰는 처리 (ERP 01 5.26~5.43절).

- `has_dev_access`: 개발자용 화면(코드관리(개발자)·환경설정(개발자))을 열 수 있는 사람인가(8.1절: 권한 없음 = Administrator만).
- 대분류 번호 대역(3.2절), 환경설정 값의 형식(5.29절, 6.5절 `value_type`), 코드별이니셜의 단위별 값 원천(5.30절).
- 모듈이 늘면 `register_initial_source()`로 이니셜을 붙일 단위(프로젝트유형 등)의 값 목록을 더한다.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ..da.models import DaAccUnit, DaBizReg, DaBizUnit, DaItemAsset, DaSlipUnit, DaUnit, DaWh
from .models import SyEnv
from .services import screen_auth

# 개발자용 화면의 문지기: 이 화면을 읽을 수 있으면 개발자다. 권한은 메뉴 권한(8.1절 [운영] 운영환경설정(개발자))이 정한다.
DEV_GATE_PROGRAM = "FrmWSYCodeMgrDev"


def has_dev_access(session: Session, user) -> bool:
    return screen_auth(session, user, DEV_GATE_PROGRAM).can_read


# ---------------------------------------------------------------- 3.2 대분류 번호 대역

# (시작, 끝, 모듈 이름, 모듈 선택값)
BANDS = [
    ("1000", "1099", "운영·권한·연동", "10"), ("1100", "1199", "기준정보", "11"), ("2000", "2999", "인사", "2"),
    ("3000", "3999", "회계", "3"), ("4000", "4999", "영업", "4"), ("5000", "5999", "구매·외주", "5"),
    ("6000", "6999", "생산·품질·물류", "6"), ("7000", "7999", "프로젝트", "7"), ("8000", "8999", "원가", "8"),
    ("9000", "9999", "예비", "9"),
]
MODULE_OPTIONS = [{"value": b[3], "label": f"{b[2]}({b[0]}~{b[1]})"} for b in BANDS]
VARIANTS = ["전체", "전사", "인사", "회계", "영업", "생산", "구매", "물류", "PMS"]  # 6.5절 reg_program_variant


def check_new_major_cd(cd: str | None) -> str | None:
    """새 대분류 번호의 오류 문구(없으면 None). 대역은 3.2절, 끝 세 자리 500~599는 MES 몫이라 ERP가 쓰지 않는다."""
    if not cd or len(cd) != 4 or not cd.isdigit():
        return "대분류코드는 숫자 4자리입니다."
    if "500" <= cd[1:] <= "599":
        return f"대분류코드 {cd}는 쓸 수 없습니다. 각 천 단위 대역의 끝 세 자리 500~599는 MES가 쓰는 번호입니다."
    if not any(b[0] <= cd <= b[1] for b in BANDS):
        return f"대분류코드 {cd}는 정해진 번호 대역(3.2절)에 들지 않습니다."
    return None


# ---------------------------------------------------------------- 5.29 환경설정

ENV_TOPS = ["운영공통", "인사급여", "재무회계", "영업", "생산", "구매/외주", "원가", "프로젝트", "그룹웨어", "연동"]
ENV_DEV_TOPS = {"그룹웨어", "연동"}  # 환경설정(개발자)에만 보이는 노드
# (노드 경로, 화면, 개발자 화면에만?) — 하위 화면 노드(5.29절)
ENV_CHILD_SCREENS = [
    ("운영공통/코드별이니셜등록", "FrmWSYCodeInitial", False),
    ("운영공통/확정기능사용여부", "FrmWSYConfirmUse", False),
    ("그룹웨어/전자결재문서설정", "FrmWSYApprDocCfg", True),
]
ENV_CHOICES = {"DA_ITEM_DUP_CHECK": ("품번만", "품번+품명+규격")}  # 3.6절 선택지


def register_env_choices(env_key: str, choices) -> None:
    """text 환경설정 항목의 선택지를 등록한다(그 항목이 선택 칸으로 그려지고, 저장 때 선택지 밖의 값을 거절한다).

    다른 모듈이 자기 환경설정 항목(예: 02의 활동센터명 생성 기준)에 쓴다. 같은 키를 같은 값으로 다시 등록해도 오류가 없고,
    다른 값으로 다시 등록하면 뒤의 값으로 바뀐다.
    """
    if isinstance(choices, str) or not choices:
        raise ValueError("선택지는 비어 있지 않은 목록이어야 합니다.")
    ENV_CHOICES[env_key] = tuple(str(c) for c in choices)
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def multi_options(e: SyEnv, s: Session | None = None) -> list[dict]:
    """multi 항목의 선택지. SY_GW_ORG_SYNC_BIZ_UNITS는 사업단위코드다(값은 사업단위코드를 쉼표로 이은 것, 비우면 전체)."""
    if e.env_key == "SY_GW_ORG_SYNC_BIZ_UNITS":
        from plant_common.db import current_session

        sess = s or current_session()
        return [{"value": b.biz_unit_cd, "label": f"{b.biz_unit_cd} {b.biz_unit_name}"}
                for b in sess.scalars(select(DaBizUnit).order_by(DaBizUnit.sort_order, DaBizUnit.biz_unit_cd))]
    return []


def env_cell(s: Session, e: SyEnv) -> tuple[str, list[dict] | None]:
    """환경설정값 칸의 입력 종류와 선택지(규격 2.6절 type_from·options_from)."""
    from plant_common.codes import codes_of

    t = e.value_type
    if t == "check":
        return "check", None
    if t == "multi":
        return "multi", multi_options(e, s)
    if t == "code":
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit():
            return "select", [{"value": c["code"], "label": c["name"]} for c in codes_of(cur[:4], session=s, only_used=True)]
        return "text", None
    choices = ENV_CHOICES.get(e.env_key)
    if t == "text" and choices:
        return "select", [{"value": c, "label": c} for c in choices]
    return "text", None  # number·time·text: 값의 검사는 저장 때 normalize_env_value가 한다


def env_top(node: str | None) -> str:
    return (node or "").split("/")[0]


def env_node_rows(s: Session, dev: bool) -> list[dict]:
    """왼쪽 트리의 노드(깊이 순서대로 펼친 목록). 일반 화면은 개발자 항목만 있는 노드와 개발자 노드를 숨긴다."""
    paths: set[str] = set()
    tops = list(ENV_TOPS)
    for node, is_dev in s.execute(select(SyEnv.env_node, SyEnv.is_developer)):
        if not node or (is_dev and not dev):
            continue
        parts = node.split("/")
        for i in range(1, len(parts) + 1):
            paths.add("/".join(parts[:i]))
        if parts[0] not in tops:
            tops.append(parts[0])
    child = {p: pid for p, pid, dev_only in ENV_CHILD_SCREENS if dev or not dev_only}
    for p in child:
        paths.add(p)
    rows = []
    for top in tops:
        if top in ENV_DEV_TOPS and not dev:
            continue
        for p in sorted(x for x in (paths | {top}) if env_top(x) == top):
            depth = p.count("/")
            rows.append({"node_path": p, "node_name": "　" * depth + p.split("/")[-1], "program_id": child.get(p)})
    return rows


def normalize_env_value(e: SyEnv, raw) -> str | None:
    """환경설정 값을 그 항목의 형식(`value_type`)에 맞춰 저장 문자열로 바꾼다. 맞지 않으면 ValueError(한국어 문장)."""
    t = e.value_type
    s = "" if raw is None else str(raw).strip()
    if t == "multi":
        items = list(dict.fromkeys(x.strip() for x in s.split(",") if x.strip()))
        allowed = {o["value"] for o in multi_options(e)}
        bad = [x for x in items if allowed and x not in allowed]
        if bad:
            raise ValueError("고를 수 없는 값입니다: " + ", ".join(bad))
        return ",".join(items)
    if t == "check":
        if isinstance(raw, bool):
            return "1" if raw else "0"
        low = s.lower()
        if low in ("1", "true", "y", "yes"):
            return "1"
        if low in ("0", "false", "n", "no", ""):
            return "0"
        raise ValueError("체크 항목은 선택·해제로 넣습니다.")
    if not s:
        raise ValueError("값을 넣으십시오.")
    if t == "number":
        try:
            d = Decimal(s.replace(",", ""))
        except InvalidOperation:
            raise ValueError("숫자를 넣으십시오.") from None
        if not d.is_finite() or d < 0:
            raise ValueError("0 이상의 숫자를 넣으십시오.")
        if e.env_key == "SY_FISCAL_START_MONTH" and (d != d.to_integral_value() or not 1 <= d <= 12):
            raise ValueError("회기시작월은 1~12의 정수입니다.")
        if e.env_key == "IF_MAX_BODY_BYTES" and (d != d.to_integral_value() or not 1024 <= d <= 52_428_800):
            raise ValueError("연동 수신 본문 상한은 1,024 ~ 52,428,800 바이트의 정수입니다.")
        return str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")
    if t == "code":
        if len(s) != 7 or not s.isdigit() or code_name(s) is None:
            raise ValueError("없는 코드값입니다.")
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit() and not s.startswith(cur[:4]):
            raise ValueError(f"이 항목은 대분류 {cur[:4]}의 코드만 넣을 수 있습니다.")
        return s
    if t == "time":
        if not _TIME.match(s):
            raise ValueError("시각은 HH:MM 형식입니다.")
        return s
    # text
    if len(s) > 500:
        raise ValueError("500자까지 넣을 수 있습니다.")
    choices = ENV_CHOICES.get(e.env_key)
    if choices and s not in choices:
        raise ValueError("선택지는 " + " / ".join(choices) + "입니다.")
    return s


# ---------------------------------------------------------------- 5.30 코드별이니셜

InitialRef = tuple[int, "str | None", str]  # (seq, 보이는 코드, 이름)
INITIAL_SOURCES: dict[str, Callable[[Session], list[InitialRef]]] = {}


def register_initial_source(kind_name: str, fn: Callable[[Session], list[InitialRef]]) -> None:
    """이니셜관리단위(1016 소분류 이름)의 코드값 목록을 내는 처리를 등록한다. 예: 02가 `프로젝트유형`."""
    INITIAL_SOURCES[kind_name] = fn


def initial_refs(s: Session, kind_cd: str) -> list[InitialRef]:
    fn = INITIAL_SOURCES.get(code_name(kind_cd) or "")
    return fn(s) if fn else []


def _simple(model, seq: str, cd: str | None, nm: str) -> Callable[[Session], list[InitialRef]]:
    def load(s: Session) -> list[InitialRef]:
        order = getattr(model, cd or nm)
        return [(getattr(o, seq), getattr(o, cd) if cd else None, getattr(o, nm))
                for o in s.scalars(select(model).order_by(order))]

    return load


def _slip_units(s: Session) -> list[InitialRef]:
    q = select(DaSlipUnit, DaAccUnit.acc_unit_cd).join(DaAccUnit, DaAccUnit.acc_unit_seq == DaSlipUnit.acc_unit_seq)
    return [(u.slip_unit_seq, cd, u.slip_unit_name) for u, cd in s.execute(q.order_by(DaAccUnit.acc_unit_cd))]


register_initial_source("회계단위", _simple(DaAccUnit, "acc_unit_seq", "acc_unit_cd", "acc_unit_name"))
register_initial_source("사업단위", _simple(DaBizUnit, "biz_unit_seq", "biz_unit_cd", "biz_unit_name"))
register_initial_source("사업자번호", _simple(DaBizReg, "biz_reg_seq", "biz_reg_no", "biz_reg_name"))
register_initial_source("전표관리단위", _slip_units)
register_initial_source("품목자산분류", _simple(DaItemAsset, "asset_seq", None, "asset_name"))
register_initial_source("단위", _simple(DaUnit, "unit_seq", "unit_cd", "unit_name"))
register_initial_source("창고", _simple(DaWh, "wh_seq", "wh_cd", "wh_name"))
# 프로젝트유형은 02 모듈의 테이블이라 02가 register_initial_source("프로젝트유형", …)로 등록한다.


# ---------------------------------------------------------------- 5.29·5.36 환경설정 화면의 공통 몸통

from typing import ClassVar  # noqa: E402

from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound  # noqa: E402
from plant_common.screen import (  # noqa: E402
    ChangeLog, F, Jump, Layout, Screen, ScreenContext, Sheet, check_updated_at,
)

NODE_COLS = [
    F("node_path", "노드경로", hidden=True),
    F("node_name", "노드", readonly=True, width=240),
    F("program_id", "하위 화면", readonly=True, width=140),
]
ENV_COLS = [
    F("env_seq", "환경설정", "int", hidden=True),
    F("env_name", "환경설정명", readonly=True, width=260),
    F("value_type", "형식", readonly=True, width=60),
    # 행마다 형식이 다른 값 칸(규격 2.6절): 종류는 cell_type, select·multi의 선택지는 cell_options
    F("env_value", "환경설정값", width=200, type_from="cell_type", options_from="cell_options"),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("description", "설명", readonly=True, width=300),
    F("env_key", "키", readonly=True, hidden=True),
    F("is_developer", "개발자항목", "check", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


class EnvScreenBase(Screen):
    """환경설정(5.29)과 환경설정(개발자)(5.36). 서브클래스는 `developer`, 이름, Jump만 정한다.

    왼쪽 트리(노드 목록) → 오른쪽 시트(그 노드의 항목). 값만 고치고 항목은 더하거나 지우지 않는다(코드가 읽는 키라서).
    """

    developer: ClassVar[bool] = False
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["node"], left_width=300)
    change_log = ChangeLog(tables=["sy_env"], key="env_seq")
    sheets = [
        Sheet(id="node", label="환경설정 트리", key=["node_path"], columns=NODE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="env", label="환경설정", key=["env_seq"], columns=ENV_COLS, row_add=False, row_delete=False),
    ]

    def _nodes(self, ctx: ScreenContext) -> list[dict]:
        return env_node_rows(ctx.session, self.developer)

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        nodes = self._nodes(ctx)
        if not key:
            return {"head": None, "sheets": {"node": {"rows": nodes}}}
        path = str(key.get("node_path") or "")
        found = next((n for n in nodes if n["node_path"] == path), None)
        if found is None:
            if env_top(path) in ENV_DEV_TOPS and not self.developer:
                raise Forbidden("이 노드는 환경설정(개발자)에서 봅니다.")
            raise NotFound("없는 노드입니다.")
        q = select(SyEnv).where(SyEnv.env_node == path).order_by(SyEnv.sort_order, SyEnv.env_seq)
        if not self.developer:
            q = q.where(SyEnv.is_developer == False)  # noqa: E712
        rows = []
        for e in s.scalars(q):
            row = {c.name: getattr(e, c.name, None) for c in ENV_COLS}
            row["cell_type"], row["cell_options"] = env_cell(s, e)
            rows.append(row)
        return {"head": None, "sheets": {"env": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changed = 0
        for i, r in enumerate(sheets.get("env", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("환경설정 항목은 화면에서 더하거나 지울 수 없습니다. 값만 고칩니다.")
            if st != "U":
                continue
            e = s.get(SyEnv, r.get("env_seq"))
            if e is None:
                errs.add("env", i, "env_seq", "없는 환경설정입니다. 다시 조회하십시오.")
                continue
            if not self.developer and (e.is_developer or env_top(e.env_node) in ENV_DEV_TOPS):
                raise Forbidden("개발자 항목은 환경설정(개발자)에서만 고칩니다.")
            check_updated_at(e, r.get("updated_at"))
            try:
                new = normalize_env_value(e, r.get("env_value"))
            except ValueError as ex:
                errs.add("env", i, "env_value", f"{e.env_name}: {ex}")
                continue
            if new != (e.env_value or ""):
                e.env_value = new
                changed += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({changed}건)." if changed else "바뀐 내용이 없습니다."}

    def _child(self, rows: list[dict], program_id: str) -> dict:
        if not rows or rows[0].get("program_id") != program_id:
            raise Invalid("왼쪽 트리에서 해당 하위 화면 노드를 고르십시오.")
        # 하위 화면은 머리 없는 설정 화면이라 Jump 응답 ③(조건으로 조회, 규격 2.6절)으로 연다
        return {"program_id": program_id, "cond": {}}

    def jump_to_code_initial(self, ctx, rows):
        return self._child(rows, "FrmWSYCodeInitial")

    def jump_to_confirm_use(self, ctx, rows):
        return self._child(rows, "FrmWSYConfirmUse")


def child_jump(jid: str, label: str, target: str, sheet: str = "node") -> Jump:
    return Jump(id=jid, label=label, target=target, from_=sheet)
