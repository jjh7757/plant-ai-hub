// 이 서버에서 실제로 일으키는 문제(drill.py의 LIVE_ALERT)마다 화면에 쓰는 글. 없는 문제는 저장된 기록으로 다시 하는 것이다.
export interface LiveText {
  button: string; // 시작 단추
  harm: string; // 그동안 무엇이 안 되는지
  did: string; // 기다리는 화면: 무엇을 했는지(날짜 뒤에 붙는다)
  origin: string; // 기록의 출처
  back: string; // 경보가 오지 않아 실패했을 때: 어떻게 되돌아오는지
  open?: string; // 기다리는 동안 눌러 볼 곳(`erp`면 ERP 주소)
}

const WHEN = "조치하거나 8분이 지나 되돌아올 때까지";

export const LIVE: Record<string, LiveText> = {
  erpconf: { button: "ERP 멈추기", harm: `${WHEN} 누구도 ERP를 쓸 수 없습니다.`, did: "업무 ERP를 멈췄습니다", origin: "이 서버의 업무 ERP를 실제로 멈춘 장애입니다.", back: "ERP는 저절로 되돌아옵니다.", open: "erp" },
  dblog: { button: "DB 로그 채우기", harm: `${WHEN} 업무 DB의 로그가 86%쯤 찬 채로 있습니다. ERP는 계속 쓸 수 있습니다.`, did: "업무 DB의 로그를 채웠습니다", origin: "이 서버의 업무 DB(erp)에 자료를 실제로 넣어 로그를 채운 장애입니다.", back: "DB 로그는 저절로 비워집니다." },
  disklog: { button: "디스크 채우기", harm: `${WHEN} 업무 서버의 로그 볼륨 여유가 20% 밑으로 줄어 있습니다. ERP는 계속 쓸 수 있습니다.`, did: "업무 서버의 로그 볼륨을 채웠습니다", origin: "이 서버의 로그 볼륨에 실제로 글을 써서 여유를 줄인 장애입니다.", back: "로그 볼륨은 저절로 평소 상태로 돌아옵니다." },
};

export const liveText = (c?: string | null): LiveText | undefined => (c ? LIVE[c] : undefined);
