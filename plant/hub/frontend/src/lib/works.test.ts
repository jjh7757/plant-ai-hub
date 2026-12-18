import { describe, expect, it } from "vitest";
import { formProblem, parseHosts } from "./works";

const ok = { kind: "점검", title: "분기 자산 조사", starts: "2027-01-18T09:00", ends: "2027-01-18T18:00", hosts: "app, db" };

describe("승인된 작업 등록 칸", () => {
  it("서버 이름은 쉼표·빈칸으로 나누고 소문자로 한 번씩 남긴다", () => {
    expect(parseHosts(" App,db\napp  web ")).toEqual(["app", "db", "web"]);
    expect(parseHosts("")).toEqual([]);
  });
  it("문제가 없으면 빈 글이다", () => {
    expect(formProblem(ok, 7, 20)).toBe("");
  });
  it("전체를 뜻하는 이름과 와일드카드는 받지 않는다", () => {
    expect(formProblem({ ...ok, hosts: "all" }, 7, 20)).toMatch(/쓸 수 없는/);
    expect(formProblem({ ...ok, hosts: "전체" }, 7, 20)).toMatch(/쓸 수 없는/);
    expect(formProblem({ ...ok, hosts: "app*" }, 7, 20)).toMatch(/쓸 수 없는/);
  });
  it("기간과 개수를 지킨다", () => {
    expect(formProblem({ ...ok, ends: "2027-01-18T08:00" }, 7, 20)).toMatch(/뒤여야/);
    expect(formProblem({ ...ok, ends: "2027-01-25T09:01" }, 7, 20)).toMatch(/7일/);
    expect(formProblem({ ...ok, hosts: Array.from({ length: 21 }, (_, i) => `h${i}`).join(",") }, 7, 20)).toMatch(/20개/);
    expect(formProblem({ ...ok, title: " " }, 7, 20)).toMatch(/제목/);
  });
});
