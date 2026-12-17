// 에이전트와 모델이 남긴 글의 끝맺음을 화면 말투(습니다/해 주세요)로 바꾼다. 저장된 글은 그대로 두고 보일 때만 바꾼다.
const DID = /(발생|실패|성공|중단|시도|실행|차단|종료|감지|확인|탈취|유출|접속|로그인|침해|반출|생성|변경|삭제|기록|의심|추정|유지|수행|전송|탐색|급감|급증|감소|증가|초과)함$/;
const END: [RegExp, string][] = [
  [/(근거|자료|정보|여유) ?부족$/, "$1가 부족합니다"], [/(기록|용량) ?부족$/, "$1이 부족합니다"], [/확인 ?불가$/, "확인할 수 없습니다"], [/미확인$/, "확인하지 못했습니다"], [/미정리$/, "미정리가 원인입니다"],
  [DID, "$1했습니다"], [/(확인|조회|파악|접속|수집|실행) ?못 ?함$/, "$1하지 못했습니다"], [/못 ?함$/, "못했습니다"], [/([을를]) (기록|확인|탐지|시도|실행|차단|전송|수행|삭제|변경|생성)$/, "$1 $2했습니다"], [/(발생|중단|실패|성공|유지)$/, "$1했습니다"], [/함$/, "합니다"], [/됨$/, "됐습니다"], [/없음$/, "없습니다"], [/있음$/, "있습니다"], [/않음$/, "않습니다"], [/아님$/, "아닙니다"], [/임$/, "입니다"],
  [/([했됐었았였겠])다$/, "$1습니다"], [/([있없않])다$/, "$1습니다"], [/한다$/, "합니다"], [/된다$/, "됩니다"], [/이다$/, "입니다"], [/하십시오$/, "해 주세요"], [/십시오$/, "세요"],
];
/** `ext01가` → `ext01이`. 숫자로 끝나는 이름 뒤의 조사를 읽는 소리에 맞춘다. */
const josa = (t: string) => t.replace(/([013678])(가|를)(?=\s)/g, (_, n: string, j: string) => n + (j === "가" ? "이" : "을"));
/** 글에 섞인 근거 번호(`R0587a28eab24b081`)를 뺀다. 사람에게는 뜻이 없고, 근거는 근거 자료에서 본다. */
const REF = "R[0-9a-f]{12,}", REFS = `${REF}(?:[,·/] ?${REF})*`;
const unref = (t: string) => t.replace(new RegExp(`\\s*[([](?:근거:? ?|기록 )?${REFS}[)\\]]`, "g"), "").replace(new RegExp(`기록 ${REFS}`, "g"), "기록").replace(new RegExp(REFS, "g"), "이 기록");
/** 앞에 붙은 이름표를 문장으로. */
const lead = (t: string) => unref(t).replace(/^판단할 근거 부족: /, "판단할 근거가 부족합니다. ");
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

/** `막힘`, `떨어짐`, `바뀜`처럼 일어난 일을 줄여 적은 말 → `막혔습니다`, `떨어졌습니다`, `바뀌었습니다`. `알림` 같은 이름씨는 건드리지 않게 앞 글자를 정해 둔다. */
const PAST: Record<string, string> = { 힘: "혔", 림: "렸", 짐: "졌", 남: "났", 뀜: "뀌었", 춤: "췄" };
const HAPPENED = /(?:(?<=[막닫잡찍뽑밝묻꽂])힘|(?<=[걸몰밀열풀잘])림|(?<=[어아러커워려거해빠많])짐|(?<=[어러타끝])남|(?<=바)뀜|(?<=멈)춤)$/;
const shortened = (s: string): string | null => {
  if (HAPPENED.test(s)) return `${s.slice(0, -1)}${PAST[s.slice(-1)]}습니다`;
  if (/[모다]름$/.test(s)) return `${s.slice(0, -1)}릅니다`;  // 모름, 다름
  return /.음$/.test(s) && closed(s.slice(-2, -1)) ? `${s.slice(0, -1)}습니다` : null;  // 않았음, 맞음, 같음. 처음, 다음은 받침이 없어 빠진다
};

/** 줄여 쓴 말로 끝났나: `보임`, `못 함`, `바뀜`, `않았음`. `발생`처럼 이름씨로 끝난 것은 아니다. */
const SHORT = { test: (s: string) => /(?:[함됨임]|없음|있음|않음)$/.test(s) && !/(책임|모임|포함)$/.test(s) || shortened(s) !== null };

/** 설명. 이름씨로 끝나면 `입니다`를 붙인다. */
export const polite = (t: string): string => ends(lead(t), (s) => {
  const [, body, tail] = /^(.*[가-힣])\(([^()]*)\)$/.exec(s) ?? [];  // `중으로 바뀜(점검 2회)`: 괄호 앞의 말끝을 바꾼다
  if (body && SHORT.test(body)) return SHORT.test(tail!) ? `${polite(body)} ${polite(tail!).replace(/\.$/, "")}` : `${polite(body).replace(/\.$/, "")}(${tail})`;  // 괄호 안도 문장이면 따로 뗀다
  const n = nouns(s) ?? shortened(s), hit = END.find(([re]) => re.test(s));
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

const ASK = /\S (?:다시 |직접 |함께 |재)?(확인|점검|판단|조회|검토|정리|삭제|차단|교체|문의|연락|요청|보완|대조|비교|복구|초기화|해제|분리|회수|격리|조사|파악|결정)$/;
/** 시키는 글(확인 순서). `점검한다`, `안내합니다`, `이력을 점검` → `점검해 주세요`. */
export const please = (t: string): string => ends(unref(t), (s) => (ASK.test(s) ? `${s}해 주세요` : /(?<!못)(한다|합니다|하십시오)$/.test(s) ? s.replace(/(한다|합니다|하십시오)$/, "해 주세요") : s.replace(/십시오$/, "세요")));
