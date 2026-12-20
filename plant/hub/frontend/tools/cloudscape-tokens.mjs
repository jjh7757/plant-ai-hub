// Cloudscape 디자인 토큰에서 경보 조사 화면이 쓰는 값만 뽑아 `src/cloudscape-theme.css`를 만든다(설계 29번 4절).
//
// 쓰는 법:  node tools/cloudscape-tokens.mjs <index-visual-refresh.json 경로> [내보낼 CSS 경로]
// 입력은 npm 패키지 `@cloudscape-design/design-tokens` 3.0.121의 `index-visual-refresh.json`이다.
// 값 꼴: { light, dark }는 dark만, { comfortable, compact }는 comfortable만, 문자열은 그대로 쓴다.
// 변수 이름은 토큰 이름 앞에 `--cs-`를 붙인 것이다(`color-text-body-default` → `--cs-color-text-body-default`).
// 어느 토큰을 옮겼는지는 아래 `PICK`이 남긴다. 목록을 고치면 이 스크립트를 다시 돌려 CSS를 새로 만든다.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const PICK = [
  // 바탕
  "color-background-cell-shaded", "color-background-container-content", "color-background-container-header", "color-background-input-default",
  "color-background-input-disabled", "color-background-item-selected", "color-background-dropdown-item-hover",
  "color-background-button-normal-default", "color-background-button-normal-hover", "color-background-button-normal-active", "color-background-button-normal-disabled",
  "color-background-button-primary-default", "color-background-button-primary-hover", "color-background-button-primary-active", "color-background-button-primary-disabled",
  "color-background-status-error", "color-background-status-info", "color-background-status-success", "color-background-status-warning",
  "color-background-notification-grey", "color-background-notification-blue", "color-background-notification-red",
  // 글자
  "color-text-body-default", "color-text-form-default", "color-text-body-secondary", "color-text-heading-default", "color-text-heading-secondary", "color-text-label", "color-text-form-secondary",
  "color-text-interactive-default", "color-text-interactive-hover", "color-text-interactive-active", "color-text-interactive-disabled",
  "color-text-accent", "color-text-link-default", "color-text-link-hover", "color-text-counter",
  "color-text-button-normal-default", "color-text-button-normal-hover", "color-text-button-normal-disabled", "color-text-button-primary-default", "color-text-button-primary-disabled",
  "color-text-status-error", "color-text-status-info", "color-text-status-success", "color-text-status-warning", "color-text-status-inactive", "color-text-notification-default",
  // 선
  "color-border-divider-default", "color-border-divider-secondary", "color-border-control-default", "color-border-input-default", "color-border-input-focused",
  "color-border-item-focused", "color-border-item-selected", "color-border-button-normal-default", "color-border-button-normal-hover", "color-border-button-normal-disabled",
  "color-border-button-primary-default", "color-border-button-primary-hover", "color-border-button-primary-disabled",
  "color-border-status-error", "color-border-status-info", "color-border-status-success", "color-border-status-warning",
  // 글꼴·크기·줄 높이
  "font-family-base", "font-family-monospace", "font-weight-bold", "font-weight-normal", "font-weight-heading-xl", "font-weight-heading-s", "font-weight-button", "font-weight-tabs",
  "font-size-body-m", "font-size-body-s", "font-size-heading-xl", "font-size-heading-l", "font-size-heading-m", "font-size-heading-s", "font-size-heading-xs",
  "line-height-body-m", "line-height-body-s", "line-height-heading-xl", "line-height-heading-l", "line-height-heading-m", "line-height-heading-s", "line-height-heading-xs",
  // 모서리·그림자·간격(comfortable)
  "border-radius-container", "border-radius-button", "border-radius-alert", "border-radius-badge", "border-radius-input", "border-radius-item", "border-radius-dropdown",
  "shadow-container-active",
  "space-scaled-xxs", "space-scaled-xs", "space-scaled-s", "space-scaled-m", "space-scaled-l", "space-scaled-xl", "space-scaled-xxl",
  "space-static-xxs", "space-static-xs", "space-static-s", "space-static-m", "space-static-l", "space-static-xl", "space-static-xxl",
];

const src = process.argv[2];
if (!src) { console.error("사용법: node tools/cloudscape-tokens.mjs <index-visual-refresh.json> [out.css]"); process.exit(2); }
const out = process.argv[3] ?? resolve(dirname(fileURLToPath(import.meta.url)), "../src/cloudscape-theme.css");
const tokens = JSON.parse(readFileSync(src, "utf8")).tokens;
const pick = (v) => (typeof v === "string" ? v : "light" in v ? v.dark : "comfortable" in v ? v.comfortable : null);

const lines = [];
const missing = [];
for (const name of PICK) {
  const v = tokens[name] && pick(tokens[name].$value);
  if (v == null) { missing.push(name); continue; }
  lines.push(`  --cs-${name}: ${v};`);
}
if (missing.length) { console.error("없는 토큰:", missing.join(", ")); process.exit(1); }

const head = `/* 이 파일은 tools/cloudscape-tokens.mjs가 만든다. 손으로 고치지 않는다(고치려면 스크립트의 PICK을 고쳐 다시 만든다).
   출처: @cloudscape-design/design-tokens 3.0.121 index-visual-refresh.json (어두운 모드, 간격은 comfortable)
   라이선스: Apache-2.0, Copyright Amazon.com, Inc. or its affiliates (LICENSE-cloudscape.txt, THIRD_PARTY.md)
   변수 ${lines.length}개. 경보 조사 화면의 범위 클래스 \`.cs\`(조사 화면 본문) 안에서만 쓴다. */
`;
writeFileSync(out, `${head}.cs {\n${lines.join("\n")}\n}\n`, "utf8");
console.log(`${lines.length}개 토큰을 ${out}에 썼습니다.`);
