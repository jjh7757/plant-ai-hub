import { describe, expect, it } from "vitest";
import type { Field } from "../api/types";
import { buildSaveRequest, helpFill, keyOf, mapErrors, resolveDefaults, uniqueMessages, helpContext } from "./save";
import { deleteRows, fromServer, newRow, patchRow } from "./rows";

const def = {
  head: { key: ["cust_seq"], fields: [] },
  sheets: [
    { id: "sheet1", columns: [] },
    { id: "sheet2", columns: [] },
  ],
};

describe("저장 요청", () => {
  it("바뀐 행만 _state를 달아 보낸다", () => {
    const keep = fromServer({ serl: 1, n: "a" });
    const upd = patchRow(fromServer({ serl: 2, n: "b" }), { n: "bb" });
    const add = newRow({ serl: 3, n: "c" });
    const del = fromServer({ serl: 4, n: "d" });
    const rows = deleteRows([keep, upd, add, del], new Set([del.rid]));
    const b = buildSaveRequest(def, { data: { cust_seq: 7 }, state: "" }, { sheet1: rows, sheet2: [] });
    expect(b.request.sheets.sheet1).toEqual([
      { serl: 2, n: "bb", _state: "U" },
      { serl: 3, n: "c", _state: "A" },
      { serl: 4, n: "d", _state: "D" },
    ]);
    expect(b.request.sheets.sheet2).toEqual([]);
    expect(b.request.head).toEqual({ cust_seq: 7 });
    expect(b.hasChanges).toBe(true);
  });
  it("머리 상태가 있으면 _state를 싣고, 머리가 없는 화면은 head가 null", () => {
    const b = buildSaveRequest(def, { data: { a: 1 }, state: "A" }, {});
    expect(b.request.head).toEqual({ a: 1, _state: "A" });
    const c = buildSaveRequest({ head: null, sheets: [] }, { data: {}, state: "" }, {});
    expect(c.request.head).toBeNull();
    expect(c.hasChanges).toBe(false);
  });
  it("422의 row는 요청의 행 순서이므로 실제 화면 행으로 되짚는다", () => {
    const keep = fromServer({ n: "a" });
    const add = newRow({ n: "" });
    const b = buildSaveRequest(def, { data: {}, state: "" }, { sheet1: [keep, add] });
    // 요청에는 add 하나만 실렸으므로 row 0 = add
    const m = mapErrors(
      [
        { block: "sheet1", row: 0, field: "n", message: "필수" },
        { block: "head", field: "biz_no", message: "사업자번호" },
        { block: "head", message: "종류가 하나 이상" },
      ],
      b.refs,
    );
    expect(m.sheets.sheet1[add.rid]).toEqual({ n: "필수" });
    expect(m.sheets.sheet1[keep.rid]).toBeUndefined();
    expect(m.head).toEqual({ biz_no: "사업자번호" });
    expect(m.general).toEqual(["종류가 하나 이상"]);
  });
});

describe("기본값과 코드도움", () => {
  const user = { user_id: "u", name: "홍", dept_seq: 3, dept_cd: "D3", dept_nm: "영업", biz_unit_seq: 1 };
  it("default 낱말을 푼다", () => {
    const fields: Field[] = [
      { name: "d", label: "일자", type: "date", default: "today" },
      { name: "biz_unit_seq", label: "사업단위", type: "select", default: "my_biz_unit" },
      { name: "dept_seq", label: "부서", type: "help", default: "my_dept" },
      { name: "flag", label: "f", type: "check", default: false },
    ];
    const r = resolveDefaults(fields, user, new Date(2026, 11, 9));
    expect(r).toEqual({ d: "2026-12-09", biz_unit_seq: 1, dept_seq: 3, dept_cd: "D3", dept_nm: "영업", flag: false });
  });
  it("서버가 알려 준 오늘(user.today)이 있으면 today·this_month가 그 날짜를 쓴다", () => {
    const fields: Field[] = [
      { name: "d", label: "일자", type: "date", default: "today" },
      { name: "ym", label: "연월", type: "yyyymm", default: "this_month" },
    ];
    expect(resolveDefaults(fields, { ...user, today: "2027-01-18" }, new Date(2026, 11, 9))).toEqual({ d: "2027-01-18", ym: "202701" });
    expect(resolveDefaults(fields, { ...user, today: "엉뚱한 값" }, new Date(2026, 11, 9))).toEqual({ d: "2026-12-09", ym: "202612" });
  });
  it("my_acc_unit은 사용자의 회계단위를 코드도움 칸에 채운다", () => {
    const f: Field[] = [{ name: "acc_unit_seq", label: "회계단위", type: "help", help: "acc_unit", default: "my_acc_unit" }];
    expect(resolveDefaults(f, { ...user, acc_unit_seq: 7, acc_unit_cd: "A1", acc_unit_nm: "본사" })).toEqual({ acc_unit_seq: 7, acc_unit_cd: "A1", acc_unit_nm: "본사" });
    expect(resolveDefaults(f, user)).toEqual({});
  });
  it("help_map이 없으면 코드도움 종류 이름 기준으로 채운다", () => {
    const picked = { dept_seq: 5, dept_cd: "D5", dept_nm: "구매팀", cust_nm: "무관" };
    const f: Field = { name: "charge_dept_seq", label: "c", type: "help", help: "dept" };
    expect(helpFill(f, picked)).toEqual({ charge_dept_seq: 5, charge_dept_cd: "D5", charge_dept_nm: "구매팀" });
    expect(helpFill({ ...f, name: "emp_seq", help: "emp" }, { emp_seq: 1, emp_no: "E1", emp_nm: "김" })).toEqual({ emp_seq: 1, emp_no: "E1", emp_nm: "김" });
  });
  it("help_map은 기본 채움에 더해진다", () => {
    const picked = { dept_seq: 5, dept_cd: "D5", dept_nm: "구매팀", biz_unit_seq: 2 };
    const f: Field = { name: "dept_seq", label: "c", type: "help", help: "dept", help_map: { biz_unit_seq: "biz_unit_seq" } };
    expect(helpFill(f, picked)).toEqual({ dept_seq: 5, dept_cd: "D5", dept_nm: "구매팀", biz_unit_seq: 2 });
  });
  it("422의 cond·params 오류는 그 칸으로", () => {
    const m = mapErrors([{ block: "cond", field: "d", message: "a" }, { block: "params", field: "r", message: "b" }], {});
    expect(m.cond).toEqual({ d: "a" });
    expect(m.params).toEqual({ r: "b" });
  });
  it("문서 키", () => {
    expect(keyOf(["a", "b"], { a: 1, b: 2 })).toEqual({ a: 1, b: 2 });
    expect(keyOf(["a"], { a: "" })).toBeNull();
  });
});

describe("@cond·@head 기본값", () => {
  it("조회조건·머리의 값을 가져오고 help 칸이면 표시 칸도 가져온다", () => {
    const cond = { item_seq: 7, item_no: "I7", item_nm: "볼트", unit: "EA" };
    const fs: Field[] = [
      { name: "item_seq", label: "품목", type: "help", help: "item", default: "@cond.item_seq" },
      { name: "u", label: "단위", type: "text", default: "@cond.unit" },
      { name: "h", label: "머리", type: "text", default: "@head.nm" },
      { name: "m", label: "없음", type: "text", default: "@cond.none" },
    ];
    expect(resolveDefaults(fs, null, new Date(), { cond, head: { nm: "H" } })).toEqual({ item_seq: 7, item_no: "I7", item_nm: "볼트", u: "EA", h: "H" });
  });
});

describe("오류 문구", () => {
  it("message와 같은 문구는 한 번만 보인다", () => {
    expect(uniqueMessages("거래처종류가 하나 이상 있어야 합니다.", "거래처종류가 하나 이상 있어야 합니다.", "다른 오류")).toEqual(["거래처종류가 하나 이상 있어야 합니다.", "다른 오류"]);
    expect(uniqueMessages("", "a")).toEqual(["a"]);
  });
});

describe("코드도움 ctx", () => {
  it("help_ctx 값(행 → 머리 → 조건)과 고정 인자 help_params", () => {
    const f = { name: "wh_seq", label: "창고", type: "help" as const, help: "wh", help_ctx: ["biz_unit_seq"], help_params: { wh_type: "현장창고" } };
    expect(helpContext(f, { biz_unit_seq: 3 }, { biz_unit_seq: 2 }, {})).toEqual({ wh_type: "현장창고", biz_unit_seq: 3 });
    expect(helpContext(f, null, {}, { biz_unit_seq: 1 })).toEqual({ wh_type: "현장창고", biz_unit_seq: 1 });
    expect(helpContext({ ...f, help_params: undefined }, null, {}, {})).toEqual({ biz_unit_seq: undefined });
    expect(helpContext({ ...f, help_ctx: ["wh_type"] }, { wh_type: "" }, {}, {})).toEqual({ wh_type: "현장창고" });
  });
});
