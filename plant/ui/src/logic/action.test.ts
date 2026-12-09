import { describe, expect, it } from "vitest";
import type { ActionDef, ScreenDef } from "../api/types";
import { actionRows, buildActionBody, patchHeadData, patchSheets, sendsUnsaved } from "./action";
import { fromServer, newRow, patchRow } from "./rows";

const def: Pick<ScreenDef, "head" | "sheets"> = {
  head: { key: ["doc_seq"], fields: [{ name: "doc_seq", label: "문서", type: "int" }, { name: "cur", label: "통화", type: "text" }] },
  sheets: [{ id: "items", key: ["doc_seq", "serl"], columns: [{ name: "serl", label: "순번", type: "int" }, { name: "price", label: "단가", type: "price" }] }],
};
const act = (send?: ActionDef["send"], scope: ActionDef["scope"] = "doc"): ActionDef => ({ id: "x", label: "x", scope, send });

describe("처리 버튼의 send (규격 2.6절)", () => {
  const a = fromServer({ doc_seq: 1, serl: 1, price: "10" });
  const b = fromServer({ doc_seq: 1, serl: 2, price: "20" });
  const c = newRow({ doc_seq: 1, price: "30" });
  const input = {
    key: { doc_seq: 1 }, rows: [{ serl: 1 }], cond: { from: "2026-12-01" },
    head: { data: { doc_seq: 1, cur: "USD" }, state: "U" as const },
    sheets: { items: [patchRow(a, { price: "11" }), b, c] },
  };

  it("send가 없으면 예전 본문 그대로(key·rows·params만)", () => {
    expect(buildActionBody(act(), def, input).body).toEqual({ key: { doc_seq: 1 }, rows: [{ serl: 1 }] });
    expect(buildActionBody(act([], "none"), def, { ...input, params: { p: 1 } }).body).toEqual({ rows: [{ serl: 1 }], params: { p: 1 } });
  });
  it("cond·head·sheets: 조회조건, 머리 전체, 바뀐 행만(_state 포함)", () => {
    const r = buildActionBody(act(["cond", "head", "sheets"]), def, input);
    expect(r.body.cond).toEqual({ from: "2026-12-01" });
    expect(r.body.head).toEqual({ doc_seq: 1, cur: "USD", _state: "U" });
    const [ra, , rc] = input.sheets.items;
    expect(r.body.sheets).toEqual({ items: [
      { doc_seq: 1, serl: 1, price: "11", _state: "U", _rid: ra.rid }, { doc_seq: 1, price: "30", _state: "A", _rid: rc.rid }] });
    expect(r.refs.items).toEqual([ra.rid, rc.rid]);
  });
  it("머리가 그대로여도 전체 값을 싣는다, 고른 것만 싣는다", () => {
    const r = buildActionBody(act(["head"]), def, { ...input, head: { data: { doc_seq: 1, cur: "KRW" }, state: "" } });
    expect(r.body.head).toEqual({ doc_seq: 1, cur: "KRW" });
    expect(r.body.cond).toBeUndefined();
    expect(r.body.sheets).toBeUndefined();
  });
  it("send가 있는 버튼의 고른 행에는 _rid를 붙이고, 없는 버튼은 값 그대로", () => {
    expect(actionRows(act(["head"]), [a])).toEqual([{ ...a.data, _rid: a.rid }]);
    expect(actionRows(act(), [a])).toEqual([a.data]);
  });
    it("머리·시트를 보내는 버튼만 저장 안 된 변경을 허용한다", () => {
    expect(sendsUnsaved(act(["cond"]))).toBe(false);
    expect(sendsUnsaved(act(["sheets"]))).toBe(true);
    expect(sendsUnsaved(act())).toBe(false);
  });
});

describe("처리 응답의 patch (규격 2.6절)", () => {
  it("키가 같은 행을 바꾸고 U로, 새 행은 A 그대로, 키가 맞지 않으면 무시", () => {
    const a = fromServer({ doc_seq: 1, serl: 1, price: "10" });
    const b = fromServer({ doc_seq: 1, serl: 2, price: "20" });
    const c = newRow({ doc_seq: 1, serl: 3, price: null });
    const out = patchSheets(def.sheets!, { items: [a, b, c] }, {
      items: [{ doc_seq: 1, serl: 1, price: "15", price_nm: "x" }, { doc_seq: "1", serl: "3", price: "7" }, { doc_seq: 1, serl: 9, price: "1" }],
      nope: [{ serl: 1 }],
    });
    expect(out.items.map((r) => [r.state, r.data.price])).toEqual([["U", "15"], ["", "20"], ["A", "7"]]);
    expect(out.items[0].data.price_nm).toBe("x");
    expect(out.items[0].orig?.price).toBe("10");
    expect(out.nope).toBeUndefined();
  });
  it("값이 원본과 같아도 고친 행으로 표시한다, 삭제 표시된 행과 키 없는 patch 행은 건드리지 않는다", () => {
    const a = fromServer({ doc_seq: 1, serl: 1, price: "10" });
    const d = { ...fromServer({ doc_seq: 1, serl: 2, price: "20" }), state: "D" as const };
    const out = patchSheets(def.sheets!, { items: [a, d] }, { items: [{ doc_seq: 1, serl: 1, price: "10" }, { doc_seq: 1, serl: 2, price: "1" }, { price: "5" }] });
    expect(out.items.map((r) => [r.state, r.data.price])).toEqual([["U", "10"], ["D", "20"]]);
  });
  it("_rid가 있으면 그 행을 찾는다(키 없는 새 행), _rid·_state는 값으로 넣지 않는다", () => {
    const c = newRow({ doc_seq: null, price: null });
    const a = fromServer({ doc_seq: 1, serl: 1, price: "10" });
    const out = patchSheets(def.sheets!, { items: [a, c] }, { items: [{ _rid: c.rid, _state: "A", price: "9" }, { _rid: "없는표지", price: "1" }] });
    expect(out.items.map((r) => [r.state, r.data.price])).toEqual([["", "10"], ["A", "9"]]);
    expect("_rid" in out.items[1].data || "_state" in out.items[1].data).toBe(false);
  });
    it("머리 값을 덮는다", () => {
    expect(patchHeadData({ a: 1, b: 2 }, { b: 3, c_nm: "x" })).toEqual({ a: 1, b: 3, c_nm: "x" });
    expect(patchHeadData({ a: 1 }, undefined)).toEqual({ a: 1 });
  });
});
