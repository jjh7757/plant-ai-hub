"""01-04 조업시간등록 (MES 01 5.4절, 7.9절, 6.7절 `md_shift`·`md_crew_shift`·`md_plant_calendar`).

탭 셋(머리 없음): [조업구분] `shift`, [작업반 조업 패턴] `pattern`, [공장 달력] `calendar`. 조회조건: 공장★, 기준일.

- **기준일**(설계서가 뜻을 적지 않았다, 12절): 조업구분은 기준일에 시행 중인 정의와 그 뒤의 정의(적용시작일 기준), 패턴은 기준일 이후에 끝나거나
  끝이 없는 것, 달력은 기준일 이후의 날짜만 보인다. 기본값은 오늘이다(지난 기록은 어차피 고칠 수 없다).
- **조업구분**: 같은 공장·조업구분의 정의는 적용시작일로 이력을 남기고 그날부터 새 정의를 쓴다. 그래서 이미 시행된(적용시작일 ≤ 오늘) 정의는 사용여부만
  바꿀 수 있고 지울 수 없다(409). 새 정의의 적용시작일은 오늘 이후여야 한다. 단 그 공장에 그 조업구분의 정의가 하나도 없으면 첫 정의라 지난 날짜도 된다.
  `자정 넘김`은 종료 ≤ 시작이면 서버가 켠다. 휴게는 시작·종료가 짝이다. 시각은 `HH:MM` 글자로 오간다(화면 틀에 시각 종류가 없다).
- **작업반 조업 패턴**: 한 작업반의 패턴 기간은 겹칠 수 없다(적용종료일 비면 끝없음). **지난 날짜의 패턴·달력은 고칠 수 없다**(그날 실적의 조업 판정이
  바뀐다): 새 행은 적용시작일 ≥ 오늘, 시행 중인 패턴은 적용시작일·조업패턴을 못 고치고 적용종료일은 오늘 이후의 날만 바뀌게 고칠 수 있으며 지울 수 없다.
  시작 전인 패턴은 자유롭게 고치고 지운다.
- **공장 달력**: 일자는 오늘 이후만 넣고 고치고 지운다. 대상 조업을 비우면 `모두`다.
- 데이터 권한(7.2절): 조회조건의 공장은 읽기 공장, 저장하는 행의 공장(패턴은 작업반의 공장)은 쓰기 공장이어야 한다(아니면 403).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...sy.admin_services import user_names
from ..models import MdCrew, MdCrewShift, MdPlantCalendar, MdShift
from ._common import audit_cols, fill_audit, need_read_plant, need_write_plant, parse_hhmm, plant_cond

PID = "01-04"
FAR = date(9999, 12, 31)
TIME_FIELDS = ("start_time", "end_time", "break1_from", "break1_to", "break2_from", "break2_to")

SHIFT_COLS = [
    F("shift_seq", "조업구분 정의", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("shift_kind", "조업구분", "code", major="1506", required=True, width=80),
    F("start_time", "시작시각", required=True, width=70),
    F("end_time", "종료시각", required=True, width=70),
    F("break1_from", "휴게1 시작", width=70),
    F("break1_to", "휴게1 종료", width=70),
    F("break2_from", "휴게2 시작", width=70),
    F("break2_to", "휴게2 종료", width=70),
    F("crosses_midnight", "자정 넘김", "check", readonly=True, width=70),
    F("valid_from", "적용시작일", "date", required=True, width=100),
    F("use_yn", "사용여부", "check", default=True, width=60),
    *audit_cols(),
]
PATTERN_COLS = [
    F("crew_shift_seq", "패턴", "int", hidden=True),
    F("crew_seq", "작업반", "help", help="crew", help_ctx=["plant_seq"], required=True, key_edit=True, width=120),
    F("from_date", "적용시작일", "date", required=True, width=100),
    F("to_date", "적용종료일", "date", width=100),
    F("pattern", "조업패턴", "code", major="1507", required=True, width=130),
    F("reason", "사유", required=True, width=200),
    F("ref_text", "근거", width=110),
    F("created_by_nm", "등록자", readonly=True, width=90),
    F("created_at", "등록일시", "datetime", readonly=True, width=140),
]
CAL_COLS = [
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("cal_date", "일자", "date", required=True, key_edit=True, width=100),
    F("cal_kind", "달력구분", "code", major="1508", required=True, width=80),
    F("target_shift", "대상 조업", "code", major="1506", width=80),
    F("remark", "비고", width=200),
    *audit_cols(),
]


def _hhmm(t) -> str | None:
    return t.strftime("%H:%M") if t is not None else None


def _overlap(a_from: date, a_to: date | None, b_from: date, b_to: date | None) -> bool:
    return a_from <= (b_to or FAR) and b_from <= (a_to or FAR)


@screen(PID)
class ShiftScreen(Screen):
    module = "md"
    name = "조업시간등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [plant_cond(), F("base_date", "기준일", "date", default="today")]
    tabs = [Tab(id="shift", label="조업구분", blocks=["shift"]),
            Tab(id="pattern", label="작업반 조업 패턴", blocks=["pattern"]),
            Tab(id="calendar", label="공장 달력", blocks=["calendar"])]
    sheets = [
        Sheet(id="shift", label="조업구분", key=["shift_seq"], columns=SHIFT_COLS),
        Sheet(id="pattern", label="작업반 조업 패턴", key=["crew_shift_seq"], columns=PATTERN_COLS),
        Sheet(id="calendar", label="공장 달력", key=["plant_seq", "cal_date"], columns=CAL_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        base = cond.get("base_date") or clock.today()

        shifts = list(s.scalars(select(MdShift).where(MdShift.plant_seq == plant).order_by(MdShift.shift_kind, MdShift.valid_from)))
        in_effect: dict[str, date] = {}  # 조업구분별로 기준일에 시행 중인 정의의 적용시작일
        for sh in shifts:
            if sh.valid_from <= base:
                in_effect[sh.shift_kind] = sh.valid_from
        shifts = [sh for sh in shifts if sh.valid_from >= in_effect.get(sh.shift_kind, sh.valid_from)]
        srows = [{"shift_seq": sh.shift_seq, "plant_seq": sh.plant_seq, "shift_kind": sh.shift_kind,
                  **{f: _hhmm(getattr(sh, f)) for f in TIME_FIELDS}, "crosses_midnight": sh.crosses_midnight,
                  "valid_from": sh.valid_from, "use_yn": sh.use_yn} for sh in shifts]
        fill_audit(s, srows, shifts)

        q = (select(MdCrewShift).join(MdCrew, MdCrew.crew_seq == MdCrewShift.crew_seq).where(MdCrew.plant_seq == plant)
             .where((MdCrewShift.to_date.is_(None)) | (MdCrewShift.to_date >= base))
             .order_by(MdCrew.crew_cd, MdCrewShift.from_date))
        pats = list(s.scalars(q))
        names = user_names(s, {p.created_by for p in pats})
        prows = [{"crew_shift_seq": p.crew_shift_seq, "crew_seq": p.crew_seq, "plant_seq": plant, "from_date": p.from_date,
                  "to_date": p.to_date, "pattern": p.pattern, "reason": p.reason, "ref_text": p.ref_text,
                  "created_by_nm": names.get(p.created_by), "created_at": p.created_at, "updated_at": p.updated_at}
                 for p in pats]
        fill_help(s, prows, "crew_seq", "crew")

        cals = list(s.scalars(select(MdPlantCalendar).where(MdPlantCalendar.plant_seq == plant,
                                                            MdPlantCalendar.cal_date >= base)
                              .order_by(MdPlantCalendar.cal_date)))
        crows = [{"plant_seq": c.plant_seq, "cal_date": c.cal_date, "cal_kind": c.cal_kind, "target_shift": c.target_shift,
                  "remark": c.remark} for c in cals]
        fill_audit(s, crows, cals)
        return {"head": None, "sheets": {"shift": {"rows": srows}, "pattern": {"rows": prows}, "calendar": {"rows": crows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        today = clock.today()
        n = 0
        n += self._save_shift(ctx, s, sheets.get("shift", []), today)
        n += self._save_pattern(ctx, s, sheets.get("pattern", []), today)
        n += self._save_calendar(ctx, s, sheets.get("calendar", []), today)
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건). 그 작업반 단말의 조업시간 패널은 다음 갱신(1분)에 바뀝니다."}

    # -- 조업구분 --
    def _save_shift(self, ctx, s, rows: list[dict], today: date) -> int:
        errs = Errors()
        ops: list[tuple[str, int, dict, MdShift | None]] = []
        parsed: dict[int, dict] = {}
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "A":
                need_write_plant(ctx, r.get("plant_seq"))
                obj = None
            else:
                obj = s.get(MdShift, r.get("shift_seq")) if r.get("shift_seq") else None
                if obj is None:
                    errs.add("shift", i, "shift_kind", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, obj.plant_seq)
            ops.append((st, i, r, obj))
            if st == "D":
                continue
            v = {}
            for f in TIME_FIELDS:
                try:
                    v[f] = parse_hhmm(r.get(f))
                except ValueError as e:
                    errs.add("shift", i, f, str(e))
                    v[f] = None
            parsed[i] = v
            if v.get("start_time") is None:
                errs.add("shift", i, "start_time", "시작시각은 필수 항목입니다.")
            if v.get("end_time") is None:
                errs.add("shift", i, "end_time", "종료시각은 필수 항목입니다.")
            for a, b, label in (("break1_from", "break1_to", "휴게1"), ("break2_from", "break2_to", "휴게2")):
                if (v.get(a) is None) != (v.get(b) is None):
                    errs.add("shift", i, b if v.get(a) is not None else a, f"{label}는 시작과 종료를 함께 넣습니다.")
        errs.raise_if_any()

        # 이미 시행된 정의는 사용여부만 바꾸고 지울 수 없다
        for st, i, r, obj in ops:
            if st == "D" and obj.valid_from <= today:
                raise Conflict(f"{code_name(obj.shift_kind)} {obj.valid_from.isoformat()} 정의는 이미 시행되어 지울 수 없습니다(그날 이후 실적의 조업 판정이 바뀝니다). 새 적용시작일로 새 정의를 추가하십시오.")
            if st == "U":
                check_updated_at(obj, r.get("updated_at"))
                if obj.valid_from <= today:
                    same = (r.get("shift_kind") == obj.shift_kind and r.get("valid_from") == obj.valid_from
                            and all(parsed[i][f] == getattr(obj, f) for f in TIME_FIELDS))
                    if not same:
                        raise Conflict(f"{code_name(obj.shift_kind)} {obj.valid_from.isoformat()} 정의는 이미 시행되어 사용여부만 바꿀 수 있습니다. 새 적용시작일로 새 정의를 추가하십시오.")

        # 새·고친 정의: 적용시작일 검사와 (공장, 조업구분, 적용시작일) 유일
        seen: dict[tuple, int] = {}
        for st, i, r, obj in ops:
            if st == "D" or (st == "U" and obj.valid_from <= today):
                continue
            plant = r.get("plant_seq") if st == "A" else obj.plant_seq
            kind, vf = r.get("shift_kind"), r.get("valid_from")
            if vf is None:
                errs.add("shift", i, "valid_from", "적용시작일은 필수 항목입니다.")
                continue
            others = list(s.scalars(select(MdShift).where(MdShift.plant_seq == plant, MdShift.shift_kind == kind)))
            if vf < today and any(o is not obj for o in others):
                errs.add("shift", i, "valid_from", "적용시작일은 오늘 이후여야 합니다(지난 날짜의 조업 판정이 바뀝니다).")
            if any(o is not obj and o.valid_from == vf for o in others) or (plant, kind, vf) in seen:
                errs.add("shift", i, "valid_from", f"{code_name(kind)}의 {vf.isoformat()} 정의가 이미 있습니다.")
            seen[(plant, kind, vf)] = i
        errs.raise_if_any()

        for st, i, r, obj in ops:
            if st == "D":
                s.delete(obj)
                continue
            v = parsed[i]
            cross = v["end_time"] <= v["start_time"]
            if st == "A":
                s.add(MdShift(plant_seq=r["plant_seq"], shift_kind=r["shift_kind"], **v, crosses_midnight=cross,
                              valid_from=r["valid_from"], use_yn=bool(r.get("use_yn", True))))
            else:
                if obj.valid_from > today:
                    obj.shift_kind, obj.valid_from = r["shift_kind"], r["valid_from"]
                    for f in TIME_FIELDS:
                        setattr(obj, f, v[f])
                    obj.crosses_midnight = cross
                obj.use_yn = bool(r.get("use_yn"))
        return len(ops)

    # -- 작업반 조업 패턴 --
    def _save_pattern(self, ctx, s, rows: list[dict], today: date) -> int:
        errs = Errors()
        ops: list[tuple[str, int, dict, MdCrewShift | None, MdCrew]] = []
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "A":
                crew = s.get(MdCrew, r.get("crew_seq")) if r.get("crew_seq") else None
                obj = None
                if crew is None:
                    errs.add("pattern", i, "crew_seq", "없는 작업반입니다.")
                    continue
            else:
                obj = s.get(MdCrewShift, r.get("crew_shift_seq")) if r.get("crew_shift_seq") else None
                if obj is None:
                    errs.add("pattern", i, "crew_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                crew = s.get(MdCrew, obj.crew_seq)
                if st == "U" and r.get("crew_seq") not in (None, obj.crew_seq):
                    errs.add("pattern", i, "crew_seq", "패턴의 작업반은 바꿀 수 없습니다. 지우고 새로 넣으십시오.")
            need_write_plant(ctx, crew.plant_seq)
            ops.append((st, i, r, obj, crew))
            if st != "D":
                if r.get("to_date") and r.get("from_date") and r["to_date"] < r["from_date"]:
                    errs.add("pattern", i, "to_date", "적용종료일은 적용시작일보다 빠를 수 없습니다.")
                if not (r.get("reason") or "").strip():
                    errs.add("pattern", i, "reason", "사유는 필수 항목입니다.")
        errs.raise_if_any()

        for st, i, r, obj, crew in ops:
            if st == "D":
                if obj.from_date < today:
                    raise Conflict(f"{crew.crew_cd}의 {obj.from_date.isoformat()} 시작 패턴은 지난 날짜가 있어 지울 수 없습니다(그날 실적의 조업 판정이 바뀝니다). 적용종료일을 정하십시오.")
            elif st == "A":
                if r["from_date"] < today:
                    errs.add("pattern", i, "from_date", "적용시작일은 오늘 이후여야 합니다(지난 날짜의 패턴은 고칠 수 없습니다).")
            else:
                check_updated_at(obj, r.get("updated_at"))
                if obj.from_date < today:  # 시행 중
                    if r["from_date"] != obj.from_date or r["pattern"] != obj.pattern:
                        raise Conflict("시행 중인 패턴의 적용시작일·조업패턴은 고칠 수 없습니다(지난 날짜의 조업 판정이 바뀝니다). 적용종료일을 정하고 새 패턴을 추가하십시오.")
                    a, b = obj.to_date or FAR, r.get("to_date") or FAR
                    if a != b and min(a, b) + timedelta(days=1) < today:
                        raise Conflict("적용종료일은 오늘 이후의 날만 바꿀 수 있습니다(지난 날짜의 조업 판정이 바뀝니다).")
                elif r["from_date"] < today:
                    errs.add("pattern", i, "from_date", "적용시작일은 오늘 이후여야 합니다.")
        errs.raise_if_any()

        # 이번 저장 뒤의 패턴 기간이 작업반마다 겹치지 않는지
        crews = {crew.crew_seq for _, _, _, _, crew in ops}
        final: dict = {}
        for p in s.scalars(select(MdCrewShift).where(MdCrewShift.crew_seq.in_(crews or [-1]))):
            final[("db", p.crew_shift_seq)] = (p.crew_seq, p.from_date, p.to_date, None)
        for st, i, r, obj, crew in ops:
            k = ("db", obj.crew_shift_seq) if obj is not None else ("new", i)
            if st == "D":
                final.pop(k, None)
            else:
                final[k] = (crew.crew_seq, r["from_date"], r.get("to_date"), i)
        by_crew: dict[int, list] = {}
        for cseq, f, t, i in final.values():
            by_crew.setdefault(cseq, []).append((f, t, i))
        for cseq, items in by_crew.items():
            for a in range(len(items)):
                for b in range(a + 1, len(items)):
                    if _overlap(items[a][0], items[a][1], items[b][0], items[b][1]):
                        i = items[a][2] if items[a][2] is not None else items[b][2]
                        if i is not None:
                            errs.add("pattern", i, "from_date", "한 작업반의 패턴 기간은 서로 겹칠 수 없습니다.")
        errs.raise_if_any()

        for st, i, r, obj, crew in ops:
            if st == "D":
                s.delete(obj)
            elif st == "A":
                s.add(MdCrewShift(crew_seq=crew.crew_seq, from_date=r["from_date"], to_date=r.get("to_date"),
                                  pattern=r["pattern"], reason=r["reason"].strip(), ref_text=(r.get("ref_text") or None)))
            else:
                obj.from_date, obj.to_date, obj.pattern = r["from_date"], r.get("to_date") or None, r["pattern"]
                obj.reason, obj.ref_text = r["reason"].strip(), (r.get("ref_text") or None)
        return len(ops)

    # -- 공장 달력 --
    def _save_calendar(self, ctx, s, rows: list[dict], today: date) -> int:
        errs = Errors()
        n = 0
        seen: set[tuple] = set()
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            n += 1
            if st == "A":
                need_write_plant(ctx, r.get("plant_seq"))
                key = (r["plant_seq"], r["cal_date"])
                if r["cal_date"] < today:
                    errs.add("calendar", i, "cal_date", "일자는 오늘 이후여야 합니다(지난 날짜의 달력은 고칠 수 없습니다).")
                elif s.get(MdPlantCalendar, key) is not None or key in seen:
                    errs.add("calendar", i, "cal_date", f"{r['cal_date'].isoformat()}은(는) 이미 달력에 있습니다.")
                seen.add(key)
                continue
            obj = s.get(MdPlantCalendar, (r.get("plant_seq"), r.get("cal_date")))
            if obj is None:
                errs.add("calendar", i, "cal_date", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            need_write_plant(ctx, obj.plant_seq)
            if obj.cal_date < today:
                raise Conflict(f"{obj.cal_date.isoformat()}은(는) 지난 날짜라 달력을 고칠 수 없습니다(그날 실적의 조업 판정이 바뀝니다).")
            if st == "U":
                check_updated_at(obj, r.get("updated_at"))
        errs.raise_if_any()
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                s.add(MdPlantCalendar(plant_seq=r["plant_seq"], cal_date=r["cal_date"], cal_kind=r["cal_kind"],
                                      target_shift=r.get("target_shift") or None, remark=r.get("remark")))
            elif st in ("U", "D"):
                obj = s.get(MdPlantCalendar, (r["plant_seq"], r["cal_date"]))
                if st == "D":
                    s.delete(obj)
                else:
                    obj.cal_kind, obj.target_shift, obj.remark = r["cal_kind"], r.get("target_shift") or None, r.get("remark")
        return n
