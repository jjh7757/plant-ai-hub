import { describe, expect, it } from "vitest";
import { did, please, polite } from "./polite";

describe("말투", () => {
  it("설명은 습니다로 끝낸다", () => {
    expect(polite("반출 시도가 발생함")).toBe("반출 시도가 발생했습니다.");
    expect(polite("계정 ext01가 탈취됨")).toBe("계정 ext01이 탈취됐습니다.");
    expect(polite("로그 백업 중단")).toBe("로그 백업이 중단됐습니다.");
    expect(polite("DB 서버 중단")).toBe("DB 서버가 중단됐습니다.");
    expect(polite("해당 서비스만 중단")).toBe("해당 서비스만 중단됐습니다.");
    expect(polite("응답을 중단")).toBe("응답을 중단했습니다.");
    expect(polite("검사 서버 중단 또는 기록 수집 실패")).toBe("검사 서버 중단 또는 기록 수집에 실패했습니다.");
    expect(polite("기록이 없음")).toBe("기록이 없습니다.");
    expect(polite("실행으로 인한 사내 포트 탐색")).toBe("실행으로 인한 사내 포트 탐색입니다.");
    expect(polite("접속이 차단되었습니다.")).toBe("접속이 차단되었습니다.");
    expect(polite("/tmp/.cache/a.b 파일")).toBe("/tmp/.cache/a.b 파일입니다.");
  });
  it("한 일은 했습니다로 끝낸다", () => {
    expect(did("최근 통신 흐름 확인")).toBe("최근 통신 흐름을 확인했습니다.");
    expect(did("반출 시도 내역 상세 확인")).toBe("반출 시도 내역을 상세 확인했습니다.");
    expect(did("차단 여부 조회")).toBe("차단 여부를 조회했습니다.");
    expect(did("로그가 남지 않음")).toBe("로그가 남지 않습니다.");
  });
  it("시키는 글은 해 주세요로 끝낸다", () => {
    expect(please("설정을 보완한다")).toBe("설정을 보완해 주세요.");
    expect(please("삭제하도록 안내합니다")).toBe("삭제하도록 안내해 주세요.");
    expect(please("보류된 메일")).toBe("보류된 메일");
    expect(please("전원은 끄지 마십시오.")).toBe("전원은 끄지 마세요.");
  });
});
