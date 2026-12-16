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
    expect(polite("보관 7일이 지난 로그도 지워지지 않았음. 왜 급증했는지는 기록이 없어 모름")).toBe("보관 7일이 지난 로그도 지워지지 않았습니다. 왜 급증했는지는 기록이 없어 모릅니다.");
    expect(polite("늘어난 0.8GB가 applog 증가분과 맞음")).toBe("늘어난 0.8GB가 applog 증가분과 맞습니다.");
    expect(polite("여유율이 11.5%로 떨어져 정상에서 중으로 바뀜(점검 2회)")).toBe("여유율이 11.5%로 떨어져 정상에서 중으로 바뀌었습니다(점검 2회)");
    expect(polite("마지막 로그 백업이 310분 전임을 기록")).toBe("마지막 로그 백업이 310분 전임을 기록했습니다.");
    expect(polite("erp-api가 운영 모드로 뜨지 못한 것으로 보임(재시작·종료 기록은 확인 못 함)")).toBe("erp-api가 운영 모드로 뜨지 못한 것으로 보입니다. 재시작·종료 기록은 확인하지 못했습니다.");
    expect(polite("설정 때문에 멈춘 것으로 보임(추정)")).toBe("설정 때문에 멈춘 것으로 보입니다(추정)");
    expect(polite("접속이 방화벽에서 막힘")).toBe("접속이 방화벽에서 막혔습니다.");
    expect(polite("여유율이 떨어짐")).toBe("여유율이 떨어졌습니다.");
    expect(["메일 알림", "이것이 처음", "대용량 파일 급증(백업·로그·덤프)"].map(polite)).toEqual(["메일 알림입니다.", "이것이 처음입니다.", "대용량 파일 급증(백업·로그·덤프)"]);
    expect(polite("판단할 근거 부족: erp 서비스가 응답을 중단했으나 로그가 없음")).toBe("판단할 근거가 부족합니다. erp 서비스가 응답을 중단했으나 로그가 없습니다.");
    expect(polite("로그 급증 원인은 판단할 근거 부족")).toBe("로그 급증 원인은 판단할 근거가 부족합니다.");
    expect(polite("백업 중단 이유는 기록 부재로 확인 불가")).toBe("백업 중단 이유는 기록 부재로 확인할 수 없습니다.");
    expect(polite("반출을 시도한 것으로 보임. 세션이 이어졌는지는 미확인")).toBe("반출을 시도한 것으로 보입니다. 세션이 이어졌는지는 확인하지 못했습니다.");
    expect(polite("폴더 증가와 지난 로그 2.0GB 미정리. 왜 커졌는지는 모름")).toBe("폴더 증가와 지난 로그 2.0GB 미정리가 원인입니다. 왜 커졌는지는 모릅니다.");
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
    expect(please("정리 작업의 설정과 실행 이력을 확인")).toBe("정리 작업의 설정과 실행 이력을 확인해 주세요.");
    expect(please("기간 지난 로그를 처리할지 담당자가 판단")).toBe("기간 지난 로그를 처리할지 담당자가 판단해 주세요.");
    expect([please("커진 폴더"), please("변경 기록")]).toEqual(["커진 폴더", "변경 기록"]);
    expect(please("이 에이전트는 계정을 잠그지 못합니다.")).toBe("이 에이전트는 계정을 잠그지 못합니다.");
    expect(please("보류된 메일")).toBe("보류된 메일");
    expect(please("전원은 끄지 마십시오.")).toBe("전원은 끄지 마세요.");
  });
});
