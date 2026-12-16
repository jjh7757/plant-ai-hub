import { describe, expect, it, vi } from "vitest";
import type { ActionRow } from "../api";
import { KIND, actionState, capacity, left, runAction, startOff } from "./actions";

const row = (o: Partial<ActionRow>): ActionRow => ({ action_seq: 7, kind: "주소차단", op: "적용", target: "10.0.0.9", minutes: 60, state: "대기",
  by: "서동민", requested_at: "2027-01-18T10:00:00", done_at: null, message: null, ...o });
const now = () => Promise.resolve();

describe("조치", () => {
  it("끝날 때까지 묻고 끝난 결과를 돌려준다", async () => {
    const read = vi.fn().mockResolvedValueOnce(row({ state: "실행중" })).mockResolvedValueOnce(row({ state: "성공" }));
    const slow = vi.fn();
    expect((await runAction(async () => row({}), read, slow, now)).state).toBe("성공");
    expect(read).toHaveBeenCalledTimes(2);
    expect(slow).not.toHaveBeenCalled();
  });
  it("실행기가 답하지 않으면 끝났다고 하지 않는다", async () => {
    const slow = vi.fn();
    expect((await runAction(async () => row({}), async () => row({}), slow, now)).state).toBe("대기");
    expect(slow).toHaveBeenCalledTimes(1);
  });
  it("남은 시간과 결과를 적는다", () => {
    expect([left(3599), left(5400), left(20), left(86400)]).toEqual(["1시간", "1시간 30분", "1분", "24시간"]);
    expect(actionState(row({ state: "성공", op: "해제" }))).toBe("서동민 님이 1월 18일 10:00에 해제했습니다.");
    expect(actionState(row({ state: "실패", message: "보호 주소입니다." }))).toBe("1월 18일 10:00에 실행하지 못했습니다. 보호 주소입니다.");
  });
  it("오래 걸리는 조치는 더 기다린다", async () => {
    let n = 0;
    const read = async () => { n++; return row({}); };
    await runAction(async () => row({}), read, () => {}, now, KIND.로그백업.sec);
    expect(n).toBe(180);
    n = 0;
    await runAction(async () => row({}), read, () => {}, now);
    expect(n).toBe(60);
  });
  it("성공한 조치는 조치 서버의 문장을 잇는다", () => {
    expect(actionState(row({ kind: "로그백업", state: "성공", message: "로그 사용률이 92%에서 4%로 내려갔습니다." }))).toBe("서동민 님이 1월 18일 10:00에 실행했습니다. 로그 사용률이 92%에서 4%로 내려갔습니다.");
  });
  it("용량 조치는 장비 값으로 설명과 정상 여부를 정한다", () => {
    const d = { connected: true, label: "", can: [], active: [], sessions: [], services: [], errors: [],
      db_logs: [{ name: "erp", used_pct: 92, log_mb: 1024, wait: "LOG_BACKUP" }, { name: "mes", used_pct: 4, log_mb: 512, wait: "NOTHING" }],
      folders: [{ name: "applog", old_files: 80, old_mb: 9625.6, keep_days: 7 }, { name: "tmp", old_files: 0, old_mb: 0, keep_days: 3 }] };
    expect(capacity("로그백업", "erp", d)).toEqual({ missing: false, normal: "", now: "지금 로그 사용률은 92%입니다." });
    const held = (used_pct: number) => capacity("로그백업", "erp", { ...d, db_logs: [{ name: "erp", used_pct, log_mb: 1024, wait: "ACTIVE_TRANSACTION" }] })!;
    expect(held(92).wait).toContain("작업이 끝나면 여기에서 실행할 수 있습니다.");
    expect(held(40).wait).toBeUndefined();  // 부족하지 않으면 기다릴 것도 없다
    expect(capacity("로그백업", "mes", d)!.normal).toBe("로그 사용률이 4%로 정상입니다.");
    expect(capacity("로그백업", "pms", d)!.missing).toBe(true);
    expect(capacity("파일정리", "applog", d)!.effect).toBe("보관 기간 7일이 지난 파일 80개(9.4GB)를 지웁니다. 되돌릴 수 없습니다.");
    expect(capacity("파일정리", "tmp", d)!.normal).toBe("보관 기간 3일이 지난 파일이 없습니다.");
    expect(capacity("파일정리", "etc", d)!.missing).toBe(true);
    expect(capacity("파일정리", "applog", { ...d, folders: undefined })).toEqual({ missing: false, normal: "", now: "" });  // 예전 허브
    expect(capacity("주소차단", "10.0.0.9", d)).toBeNull();
  });
  it("되돌릴 수 없는 조치는 처음에 고르지 않고, 한 번 더 묻는 조치 하나뿐이면 골라 둔다", () => {
    const off = (...ks: (keyof typeof KIND)[]) => startOff(ks.map((kind) => ({ kind }))).map((a) => a.kind);
    expect(off("파일정리")).toEqual([]);
    expect(off("로그백업", "파일정리")).toEqual(["파일정리"]);
    expect(off("서버분리")).toEqual(["서버분리"]);  // 누르면 묻지 않고 업무가 멈춘다
  });
  it("종류별 성질: 용량 조치는 해제와 시간이 없고 파일 정리만 처음에 고르지 않고 다시 묻는다", () => {
    expect([KIND.로그백업, KIND.파일정리].map((k) => [k.undo, k.timed])).toEqual([[false, false], [false, false]]);
    expect(Object.entries(KIND).filter(([, k]) => k.startOff).map(([n]) => n)).toEqual(["서버분리", "파일정리"]);
    expect(Object.entries(KIND).filter(([, k]) => k.sure).map(([n]) => n)).toEqual(["파일정리"]);
  });
});
