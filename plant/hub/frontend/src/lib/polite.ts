// 에이전트와 모델이 남긴 글의 끝맺음을 화면 말투(습니다/해 주세요)로 바꾼다. 저장된 글은 그대로 두고 보일 때만 바꾼다.
const DID = /(발생|실패|성공|중단|시도|실행|차단|종료|감지|확인|탈취|유출|접속|로그인|침해|반출|생성|변경|삭제|기록|의심|추정|유지|수행|전송|탐색)함$/;
const END: [RegExp, string][] = [
  [DID, "$1했습니다"], [/(발생|중단|실패|성공|유지)$/, "$1했습니다"], [/함$/, "합니다"], [/됨$/, "됐습니다"], [/없음$/, "없습니다"], [/있음$/, "있습니다"], [/않음$/, "않습니다"], [/아님$/, "아닙니다"], [/임$/, "입니다"],
  [/([했됐었았였겠])다$/, "$1습니다"], [/([있없않])다$/, "$1습니다"], [/한다$/, "합니다"], [/된다$/, "됩니다"], [/이다$/, "입니다"], [/하십시오$/, "해 주세요"], [/십시오$/, "세요"],
];
/** `ext01가` → `ext01이`. 숫자로 끝나는 이름 뒤의 조사를 읽는 소리에 맞춘다. */
const josa = (t: string) => t.replace(/([013678])(가|를)(?=\s)/g, (_, n: string, j: string) => n + (j === "가" ? "이" : "을"));
const ends = (t: string, f: (s: string) => string) => josa(t).split(/(?<=[가-힣)]\.)\s+/).map((s) => { const b = s.trim().replace(/\.$/, ""); return b ? `${f(b)}${/[다요]$/.test(f(b)) ? "." : ""}` : ""; }).join(" ");

const hangul = (c: string) => /[가-힣]/.test(c);
const closed = (c: string) => hangul(c) && (c.charCodeAt(0) - 0xac00) % 28 > 0;
/** 조사 없이 이름씨만 이은 글. `로그 백업 중단` → `로그 백업이 중단됐습니다`, `기록 수집 실패` → `기록 수집에 실패했습니다`. */
const nouns = (s: string): string | null => {
  const [, a, b] = /^(.*[가-힣]) (중단|실패)$/.exec(s) ?? [];
  if (!a || /[을를]$/.test(a)) return null;
  const marked = /[이가은는만도에]$/.test(a);
  return b === "중단" ? `${a}${marked ? "" : closed(a.slice(-1)) ? "이" : "가"} 중단됐습니다` : marked ? null : `${a}에 실패했습니다`;
};

/** 설명. 이름씨로 끝나면 `입니다`를 붙인다. */
export const polite = (t: string): string => ends(t, (s) => {
  const n = nouns(s), hit = END.find(([re]) => re.test(s));
  if (n) return n;
  return hit ? s.replace(hit[0], hit[1]) : /[가-힣]$/.test(s) && !/[다요까오]$/.test(s) ? `${s}입니다` : s;
});

/** 에이전트가 한 일. `통신 흐름 확인` → `통신 흐름을 확인했습니다`. */
export const did = (t: string): string => {
  const m = /^(.*?\S) ((?:상세 |추가 |재)?(?:확인|조회|점검|파악|검토|분석|조사))$/.exec(t.trim().replace(/\.$/, ""));
  if (!m) return polite(t);
  const last = m[1]!.slice(-1), has = closed(last);
  return `${m[1]}${hangul(last) && !/[을를]$/.test(m[1]!) ? (has ? "을" : "를") : ""} ${m[2]}했습니다.`;
};

/** 시키는 글(확인 순서). `점검한다`, `안내합니다` → `점검해 주세요`. */
export const please = (t: string): string => ends(t, (s) => (/(한다|합니다|하십시오)$/.test(s) ? s.replace(/(한다|합니다|하십시오)$/, "해 주세요") : s.replace(/십시오$/, "세요")));
