# 가져다 쓴 것

| 무엇 | 어디서 | 라이선스 | 어디에 썼나 |
|---|---|---|---|
| 어두운 테마의 색·글꼴 크기·모서리·간격 값, 그래프 색의 일부, 패널·축·상태 타임라인의 치수, 단추·입력 칸·표·탭·대화 상자의 치수와 색 | Grafana `packages/grafana-data/src/themes/`, `packages/grafana-ui/src/components/`(2026-12-13에 본 `main`) | Apache-2.0([전문](LICENSE-grafana-ui.txt), Copyright 2015 Grafana Labs) | `src/grafana-theme.css`, `src/index.css`, `src/parts/Graf.tsx`, `src/lib/monitor.ts` |
| 어두운 모드의 색·글꼴·글자 크기·줄 높이·모서리·간격·그림자 값 109개(`@cloudscape-design/design-tokens` 3.0.121 `index-visual-refresh.json`) | Cloudscape Design System | Apache-2.0([전문과 NOTICE](LICENSE-cloudscape.txt), Copyright Amazon.com, Inc. or its affiliates) | `tools/cloudscape-tokens.mjs`가 뽑은 `src/cloudscape-theme.css`, 이를 쓰는 `src/cloudscape.css`(경보 조사 화면의 `.cs` 범위) |

- 값만 옮겨 적고 우리 화면에 맞게 고쳤다. Grafana의 로고·이름·아이콘은 쓰지 않는다. Grafana Labs와 관계없다.
- `packages/grafana-data`·`packages/grafana-ui`는 저장소 전체(AGPL-3.0)와 달리 Apache-2.0이다(원본 저장소의 `LICENSING.md`).
- Cloudscape는 값(토큰)만 옮겨 적었다. Cloudscape 부품(React)·CSS·아이콘과 AWS·Amazon의 이름·로고는 쓰지 않는다. Amazon Web Services와 관계없다.
