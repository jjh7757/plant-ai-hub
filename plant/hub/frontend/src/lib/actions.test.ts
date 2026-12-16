import { describe, expect, it, vi } from "vitest";
import type { ActionBoard, ActionRow, IncidentPath, TodoAct } from "../api";
import { KIND, actionState, capacity, left, personalHosts, runAction, settled, startOff, treated } from "./actions";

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

describe("조치한 칸은 초록으로", () => {
  const node = (id: string, hosts = [id]) => ({ id, name: id, hosts });
  const p: IncidentPath = { outside: [], hops: [], rows: [{ name: "회사 밖", nodes: [node("attacker")] }, { name: "외부 접점", nodes: [node("remote")] }, { name: "사용자", nodes: [node("desktop"), node("vdi", ["vdi01"])] },
    { name: "업무 시스템", nodes: [node("erp", [])] }, { name: "서버", nodes: [node("app"), node("db"), node("dns"), node("relay")] }, { name: "관리", nodes: [node("backupsrv")] }],
    marks: [{ id: "attacker", level: "이상", text: "10.9.9.9" }, { id: "relay", level: "이상", text: "메일 인증 실패" }, { id: "backupsrv", level: "주의", text: "로그 백업 중단" }, { id: "app", level: "이상", text: "디스크 여유 부족" }] };
  const act = (kind: TodoAct["kind"], target: string, name = ""): TodoAct => ({ kind, target, name });
  const board = (o: Partial<ActionBoard["device"]>, log: ActionRow[] = []): ActionBoard => ({ log, device: { connected: true, label: "", can: [], active: [], sessions: [], services: [], errors: [], ...o } });
  const on = (a: TodoAct) => ({ kind: a.kind, target: a.target, left_sec: 60, hits: 0 });

  it("막고 잠그고 분리하면 그 칸이 모두 바뀐다", () => {
    const acts = [act("주소차단", "10.9.9.9"), act("계정잠금", "ext01"), act("서버분리", "10.0.0.2", "desktop")];
    expect([...treated(p, acts, board({}))]).toEqual([]);
    expect([...treated(p, acts, board({ active: [on(acts[0]!)] })).keys()]).toEqual(["attacker"]);
    expect([...treated(p, acts, board({ active: acts.map(on) })).keys()].sort()).toEqual(["attacker", "desktop", "remote"]);
  });
  it("한 번 하고 끝나는 조치는 이 조사에서 성공했으면 바뀐 채로 남는다", () => {
    const a = act("로그백업", "erp"), full = { db_logs: [{ name: "erp", used_pct: 90, log_mb: 1, wait: "LOG_BACKUP" }] };
    expect(settled(a, board(full))).toBe("");
    expect([...treated(p, [a], board(full, [row({ kind: "로그백업", target: "erp", state: "성공" })])).keys()].sort()).toEqual(["backupsrv", "db"]);
    expect(settled(a, board(full, [row({ kind: "로그백업", target: "erp", state: "실패" })]))).toBe("");
  });
  it("설정을 되돌린 서비스는 답하고 설정도 정상본과 같아야 정상이다", () => {
    const a = act("설정복구", "dns"), up = [{ name: "dns", up: true }];
    expect(settled(a, board({ services: up, configs: [{ name: "dns", changed: true }] }))).toBe("");
    expect([...treated(p, [a], board({ services: up, configs: [{ name: "dns", changed: false }] })).keys()].sort()).toEqual(["dns", "relay"]);
  });
  it("한 사람이 쓰는 컴퓨터의 분리는 골라 두고 서버의 분리는 고르지 않는다", () => {
    const me = personalHosts(p);
    expect(startOff([act("서버분리", "1", "desktop"), act("서버분리", "2", "vdi01"), act("서버분리", "3", "app")], me).map((a) => a.target)).toEqual(["3"]);
  });
});
