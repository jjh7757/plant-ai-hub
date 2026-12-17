// 승인된 작업(AI 17) 등록 칸의 계산. 서버가 같은 규칙으로 다시 검사하고, 화면은 보내기 전에 알려 주기만 한다.

/** 쉼표·빈칸·줄바꿈으로 나눈 서버 이름. 소문자로 바꾸고 겹친 것은 한 번만. */
export function parseHosts(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[\s,]+/)) {
    const h = raw.trim().toLowerCase();
    if (h && !out.includes(h)) out.push(h);
  }
  return out;
}

const HOST = /^[a-z0-9][a-z0-9._-]{0,62}$/;
const WIDE = new Set(["all", "any", "every", "everything", "everywhere", "total", "whole", "default"]);

export interface WorkForm { kind: string; title: string; starts: string; ends: string; hosts: string }

/** 보내기 전에 막을 것. 문제가 없으면 빈 글. 시각은 `datetime-local` 칸의 글(한국 시각으로 적는다). */
export function formProblem(f: WorkForm, maxDays: number, maxHosts: number): string {
  if (!f.kind) return "종류를 고르십시오.";
  if (!f.title.trim()) return "제목을 입력하십시오.";
  if (!f.starts || !f.ends) return "시작과 끝 시각을 입력하십시오.";
  const s = Date.parse(f.starts), e = Date.parse(f.ends);
  if (Number.isNaN(s) || Number.isNaN(e)) return "시각을 읽지 못했습니다.";
  if (e <= s) return "끝 시각은 시작 시각보다 뒤여야 합니다.";
  if (e - s > maxDays * 86400_000) return `기간은 ${maxDays}일을 넘을 수 없습니다.`;
  const hosts = parseHosts(f.hosts);
  if (hosts.length === 0) return "서버를 하나 이상 입력하십시오.";
  if (hosts.length > maxHosts) return `서버는 ${maxHosts}개까지 입력할 수 있습니다.`;
  const bad = hosts.find((h) => WIDE.has(h) || !HOST.test(h));
  if (bad) return `${bad}은(는) 쓸 수 없는 서버 이름입니다. 전체를 뜻하는 이름 대신 서버를 하나씩 적으십시오.`;
  return "";
}
