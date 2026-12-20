// 조치 계획 탭 이름 옆 숫자(설계 29번 5.3절): 바로 실행할 조치 수와 남은 직접 할 일 수의 합. 0이면 숫자를 보이지 않는다.
export const planCount = (acts: number, left: number): number => Math.max(0, acts) + Math.max(0, left);
