import { describe, expect, it } from "vitest";
import { argText, toolName, hubChecks, lastNature, modelCause, programNote, recordLine, referenceNote, hypothesisNote, relationNote, checkSummary, stepRows, whole } from "./investigate";

describe("단계별 조사", () => {
  it("조회 조건을 사람 말로 바꾼다", () => {
    expect(argText({ src: "app", action: "차단", port: 443, host: null })).toBe("출발지 app, 차단, 포트 443");
    expect(toolName("kb.search")).toBe("지식 검색");
    expect(argText({ query: "port scan", area: "보안" }, "kb.search")).toBe("검색어 port scan, 영역 보안");
    expect([toolName("kb.related"), argText({ id: "T1046", host: "pc" }, "kb.related")]).toEqual(["기록 확인 방법", "기법 T1046, 서버 pc"]);
    expect(argText({ contains: "spf", since: "2026-12-14T09:00:00", until: "2026-12-14T10:30:00" })).toBe('내용 "spf", 12-14 09:00 ~ 12-14 10:30');
    expect(argText({})).toBe("");
    expect(argText({ host: "erp", service: "db-log" }, "rec.space")).toBe("대상 erp, 종류 DB 로그");
    expect(argText({ service: "db-tran" }, "rec.space")).toBe("종류 끝나지 않은 작업");
    expect(argText({ service: "folder" }, "rec.space")).toBe("종류 폴더");
    expect(argText({ host: "app", service: "db" })).toBe("서버 app, 서비스 db");
  });

  it("거절·오류·미실행 조회도 남긴다", () => {
    const call = (status: string, error: string | null = null, count: number | null = null) =>
      ({ tool: "rec.logs", args: {}, why: "까닭", status, refs: [], error, count });
    const turn = { turn: 1, status: "완료", at: "", provider: "p", model: "m", error: null, usage: { input_tokens: 0, output_tokens: 0 }, conclusion: null,
      calls: [call("완료", null, 3), call("완료"), call("거절", "invalid_args"), call("오류", "boom"), call("미실행")] };
    expect(stepRows([turn]).map((r) => [r.result, r.bad])).toEqual([["3건", false], ["0건", false], ["잘못된 조건", true], ["조회 실패", true], ["미실행", false]]);
    expect(stepRows([turn])[0]!.tool).toBe("로그");
  });

  it("기록을 한 줄로 푼다", () => {
    const at = "2026-12-14T12:13:33";
    expect(recordLine("rec.flows", { at, src: "10.0.0.1", src_name: "desktop", dst: "10.0.0.2", dst_name: "dc01", port: 3389, action: "차단", values: '{"count": 1}' }))
      .toEqual({ at: "12:13:33", text: "desktop → dc01:3389 차단" });
    expect(recordLine("rec.logins", { at, host: "remote", src: "10.0.0.9", action: "실패", values: '{"count": 12}' })!.text).toBe("10.0.0.9 → remote 실패 12번");
    expect(recordLine("rec.transfers", { at, user: "kim", src_name: "pc", dst: "a.example", dst_name: "협력사", action: "허용", text: "첨부 a.pdf", values: "{잘림" })!.text)
      .toBe("kim pc → a.example 허용 첨부 a.pdf"); // 받는 곳은 도메인 그대로: 오타가 보여야 한다
    expect(recordLine("ops.history", { asset: "relay", check_id: "mail:auth", level_first: "정상", level_last: "상", last_at: at })!.text).toBe("relay mail:auth 정상 → 상");
    expect(recordLine("ops.backups", { target: "pms", kind: "로그", result: "실패", ended_at: at })!.text).toBe("pms 로그 실패"); // AI 22: 조사 도구 ops.backups
    expect(recordLine("rec.space", { at, host: "erp", service: "db-log", text: "로그 1024MB 중 92% 사용" })).toEqual({ at: at.slice(11, 19), text: "erp 로그 1024MB 중 92% 사용" });
    expect(recordLine("erp.x", { a: 1 })).toBeNull();
    expect(recordLine("rec.logs", "글")).toBeNull();
  });

  it("글자 수에서 잘린 글은 끊긴 문장을 빼고 보인다", () => {
    expect(whole("app-2026-12-16.log가 늘었고 2.0GB도 정리되지 않았다. 왜 늘었는지(어느 프로그램이 쓰는…")).toBe("app-2026-12-16.log가 늘었고 2.0GB도 정리되지 않았다.");
    expect(whole("정리되지 않았다. 왜 늘었는지(어느 프로그램이 쓰는...")).toBe("정리되지 않았다.");
    expect(whole("문장 하나뿐인데 잘린 글이라 그대로…")).toBe("문장 하나뿐인데 잘린 글이라 그대로…");
    expect(whole("운영 모드로 뜨지 못한 것으로 보임(재시작·종료 기록은 확인…")).toBe("운영 모드로 뜨지 못한 것으로 보임");
    expect(whole("원인이다. 이유는 모른다")).toBe("원인이다. 이유는 모른다");
  });

  it("모델의 결론을 나눈다", () => {
    const c = modelCause(["방화벽 규칙 F07 삭제 (가능성 높음)", "손댈 대상: fw", "규칙이 지워진 뒤 백업이 막혔다.", "· 근거: F07 줄이 삭제됨 [R12ab]",
      "· 근거: 10:02부터 차단 (포트 445) [R7]", "근거가 부족해 허브가 가능성을 낮췄습니다.", "(모델이 작성한 의견입니다. 원인 판정과 조치는 담당자가 합니다.)"])!;
    expect(c).toMatchObject({ name: "방화벽 규칙 F07 삭제", likelihood: "높음", target: "fw", text: ["규칙이 지워진 뒤 백업이 막혔다."], notes: ["근거가 부족해 허브가 가능성을 낮췄습니다."] });
    expect(c.proofs).toEqual([{ text: "F07 줄이 삭제됨", ref: "R12ab" }, { text: "10:02부터 차단 (포트 445)", ref: "R7" }]);
    expect(modelCause(["모델 요약을 생략했습니다(한도 소진)."])).toBeNull();
  });
});

describe("결론의 성격", () => {
  it("마지막 결론의 성격을 고른다", () => {
    const t = (nature?: string) => ({ turn: 1, status: "완료", at: "", provider: "", model: "", error: null, usage: { input_tokens: 0, output_tokens: 0 }, calls: [],
      conclusion: { cause: "x", target: "-", likelihood: "낮음", summary: "", evidence_dropped: 0, likelihood_lowered: false, ...(nature ? { nature } : {}) } });
    expect(lastNature([t("침해")])).toBe("침해");
    expect(lastNature([t()])).toBe(null);
    expect(lastNature([])).toBe(null);
  });
});

describe("프로그램 대조", () => {
  const host = (state: "밖 있음" | "모두 구성에 있음" | "견줄 자료 없음") => ({ host: "app", state, outside: [], count: 0 });
  it("허브가 낮췄으면 까닭을 경고로, 경고에 이미 적은 서버의 문장은 되풀이하지 않는다", () => {
    const c = { hosts: [host("밖 있음"), host("견줄 자료 없음")], lowered: true, lines: ["app에서 시스템 구성에 없는 프로그램 1개를 보았습니다: sleep.", "dns는 견줄 자료가 없습니다."], message: "app에서 … 확인하십시오." };
    expect(programNote(c)).toEqual({ alert: "app에서 … 확인하십시오.", lines: ["dns는 견줄 자료가 없습니다."] });
  });
  it("낮추지 않았으면 경고 없이 결과만", () => {
    expect(programNote({ hosts: [host("모두 구성에 있음")], lowered: false, lines: ["x"], message: null })).toEqual({ alert: null, lines: ["x"] });
  });
  it("칸이 없거나 견준 서버가 없으면 그리지 않는다", () => {
    expect(programNote(null)).toBeNull();
    expect(programNote(undefined)).toBeNull();
    expect(programNote({ hosts: [], lowered: false, lines: [], message: null })).toBeNull();
  });
});

describe("참고한 자료", () => {
  const ref = { id: "T1110", title: "Brute Force", source: "MITRE ATT&CK Enterprise", version: "20.1", url: "https://attack.mitre.org/techniques/T1110/", release: "0123456789ab", why: "실패가 이어진 뒤 성공한 로그인을 대입 공격의 흔적으로 보는 근거로 참고했습니다." };
  it("번호·제목, 출처와 판, 까닭, 원문 링크를 한 줄씩 준다", () => {
    expect(referenceNote([ref], 0)).toEqual({
      items: [{ key: "T1110-0", head: "T1110 Brute Force", from: "MITRE ATT&CK Enterprise 20.1", why: ref.why, url: ref.url }], removed: null,
    });
  });
  it("https가 아닌 주소는 링크로 쓰지 않고, 지운 번호가 있으면 한 문장으로 알린다", () => {
    const n = referenceNote([{ ...ref, url: "javascript:alert(1)", why: null, version: null }], 2)!;
    expect(n.items[0]).toMatchObject({ url: null, why: null, from: "MITRE ATT&CK Enterprise" });
    expect(n.removed).toBe("결론에 적은 기법 번호 2개는 조사에서 본 자료에 없어 허브가 지웠습니다.");
  });
  it("참고한 글이 없으면 칸을 그리지 않는다", () => {
    expect(referenceNote([], 0)).toBeNull();
    expect(referenceNote(undefined)).toBeNull();
    expect(referenceNote(null, 0)).toBeNull();
  });
  it("참고한 글이 없어도 지운 번호가 있으면 그 문장만 준다", () => {
    expect(referenceNote([], 3)).toEqual({ items: [], removed: "결론에 적은 기법 번호 3개는 조사에서 본 자료에 없어 허브가 지웠습니다." });
    expect(referenceNote(undefined, 1)?.items).toEqual([]);
  });
});

describe("가설과 확인", () => {
  const counts = { seen: 1, empty: 0, unseen: 1, unseeable: 2, blocked_only: 0 };
  const h1 = { id: "H1", name: "계정 대입 뒤 로그인", nature: "침해", host: "app", card: "T1110", verdict: "채택" as const, why: "실패 뒤 성공이 이어졌습니다.", link: null, counts };
  const item = (hypothesis: string, id: string, state: string) => ({ hypothesis, id, record: "로그인", tool: "rec_logins", host: "app", needs: ["계정 인증"], state, refs: [], note: null });
  it("가설마다 확인 요약과 항목을 묶고, 보지 않은 항목이 있으면 한 문장으로 알린다", () => {
    const n = hypothesisNote({ hypotheses: [h1, { ...h1, id: "H2", verdict: "버림", nature: null }], checklist: [item("H1", "H1-1", "봤음"), item("H2", "H2-1", "안 봄")], check_gaps: 1, rejected_unchecked: ["H2"] })!;
    expect(n.rows.map((r) => [r.id, r.nature, r.summary, r.items.length, r.unchecked])).toEqual([
      ["H1", "침해", "봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2", 1, false], ["H2", "-", "봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2", 1, true],
    ]);
    expect(n.gaps).toBe("채택한 가설의 확인 목록에 아직 보지 않은 항목이 1개 있습니다.");
  });
  it("카드가 있으면 `카드 번호`, 없으면 null이고 기록이 없는 줄은 뜻을 적는다", () => {
    const n = hypothesisNote({ hypotheses: [h1, { ...h1, id: "H2", card: null }], checklist: [item("H1", "H1-1", "봤음"), { ...item("H2", "H2-1", "안 봄"), record: null }], check_gaps: 0 })!;
    expect(n.rows.map((r) => r.cardText)).toEqual(["카드 T1110", null]);
    expect([n.rows[0].items[0].record, n.rows[1].items[0].record]).toEqual(["로그인", "우리 기록 없음"]);
  });
  it("차단만은 있을 때만 덧붙인다", () => {
    expect(checkSummary({ ...counts, blocked_only: 2 })).toBe("봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2 · 차단만 2");
  });
  it("가설이 없거나 칸이 없으면 그리지 않는다", () => {
    expect(hypothesisNote({})).toBeNull();
    expect(hypothesisNote({ hypotheses: [], checklist: [], check_gaps: 0 })).toBeNull();
    expect(hypothesisNote({ hypotheses: [h1], check_gaps: 0 })!.gaps).toBeNull();
  });
});

describe("앞 경보와의 관계", () => {
  const c = { seen: 1, empty: 0, unseen: 1, unseeable: 2, blocked_only: 0 };
  const r = { alert: 123, verdict: "판단 못함" as const, refs: [], why: "잇는 기록을 찾지 못했습니다.", from: "fw", to: "app", counts: c };
  const p = { alert: 123, from: "fw", to: "app", paths: [["fw", "web", "app"]], items: [{ host: "web", record: "로그", tool: null, state: "안 봄", refs: [], note: null }] };
  it("경보마다 길과 항목을 묶고 요약은 가설과 같은 글이다", () => {
    const n = relationNote({ relations: [r, { ...r, alert: 118, verdict: "이어짐", refs: ["RL1", "RL2"] }], link_paths: [p], link_gaps: 1 })!;
    expect(n.rows.map((x) => [x.alert, x.verdict, x.refs, x.summary, x.route, x.routes, x.items.length])).toEqual([
      [123, "판단 못함", "", "봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2", "fw에서 app까지", ["fw → web → app"], 1],
      [118, "이어짐", "RL1, RL2", "봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2", "fw에서 app까지", [], 0],
    ]);
    expect(n.gaps).toBe("앞 경보와의 길에서 보지 않은 기록이 1개 있습니다.");
  });
  it("후보가 없거나 칸이 없으면 그리지 않고, 보지 않은 것이 없으면 문장도 없다", () => {
    expect(relationNote({})).toBeNull();
    expect(relationNote({ relations: [] })).toBeNull();
    expect(relationNote({ relations: [r], link_gaps: 0 })!.gaps).toBeNull();
  });
});

describe("허브 확인 결과 가르기", () => {
  const claim = (state: "확인" | "일부만" | "미등록") => ({ state, works: [], uncovered: [], message: `작업 ${state}` });
  const host = (state: "밖 있음" | "모두 구성에 있음", name = "app") => ({ host: name, state, outside: [], count: 0 });
  it("확인된 승인 작업은 정보, 일부만·미등록은 경고", () => {
    expect(hubChecks({ work_claim: claim("확인") })).toEqual({ warns: [], infos: ["작업 확인"] });
    expect(hubChecks({ work_claim: claim("일부만") })).toEqual({ warns: ["작업 일부만"], infos: [] });
    expect(hubChecks({ work_claim: claim("미등록") })).toEqual({ warns: ["작업 미등록"], infos: [] });
  });
  it("프로그램 대조는 낮췄으면 까닭이 경고, 서버별 결과는 정보", () => {
    const low = { hosts: [host("밖 있음"), host("모두 구성에 있음", "db")], lowered: true, lines: ["a", "b"], message: "낮춤" };
    expect(hubChecks({ program_check: low })).toEqual({ warns: ["낮춤"], infos: ["허브가 시스템 구성과 견준 결과입니다. b"] });
    expect(hubChecks({ program_check: { hosts: [host("모두 구성에 있음")], lowered: false, lines: ["x"], message: null } })).toEqual({ warns: [], infos: ["허브가 시스템 구성과 견준 결과입니다. x"] });
  });
  it("자료가 없으면 둘 다 비어 있다", () => {
    expect(hubChecks({})).toEqual({ warns: [], infos: [] });
  });
});
