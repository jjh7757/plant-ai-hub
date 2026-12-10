// 조직도 트리(`org/tree`의 평평한 목록)를 다루는 순수 함수.
export interface OrgNode {
  dept_cd: string;
  dept_name: string;
  up_dept_cd: string | null;
  level: number;
  sort_order?: number;
  member_count: number | null;
  biz_unit_cd?: string | null;
  head_emp_no?: string | null;
  head_label?: string | null;
}

export interface OrgTreeNode extends OrgNode { children: OrgTreeNode[] }

/** 평평한 목록(트리 순서)을 나무로 만든다. 부모가 목록에 없으면(사업단위 거르기) 맨 위로 올린다. */
export function buildOrgTree(nodes: OrgNode[]): OrgTreeNode[] {
  const map = new Map<string, OrgTreeNode>();
  for (const n of nodes) map.set(n.dept_cd, { ...n, children: [] });
  const roots: OrgTreeNode[] = [];
  for (const n of nodes) {
    const t = map.get(n.dept_cd)!;
    const p = n.up_dept_cd ? map.get(n.up_dept_cd) : undefined;
    if (p) p.children.push(t); else roots.push(t);
  }
  return roots;
}

/** 접힌 부서 아래는 빼고, 그려야 할 줄(깊이와 함께)만 순서대로 돌려준다. */
export function visibleRows(roots: OrgTreeNode[], collapsed: ReadonlySet<string>): { node: OrgTreeNode; depth: number }[] {
  const out: { node: OrgTreeNode; depth: number }[] = [];
  const walk = (n: OrgTreeNode, depth: number) => {
    out.push({ node: n, depth });
    if (!collapsed.has(n.dept_cd)) for (const c of n.children) walk(c, depth + 1);
  };
  for (const r of roots) walk(r, 0);
  return out;
}

/** 그 부서와 아래 부서의 코드. */
export function descendantCodes(root: OrgTreeNode): string[] {
  const out: string[] = [];
  const walk = (n: OrgTreeNode) => { out.push(n.dept_cd); n.children.forEach(walk); };
  walk(root);
  return out;
}

export function findNode(roots: OrgTreeNode[], dept: string | null): OrgTreeNode | null {
  if (!dept) return null;
  const stack = [...roots];
  while (stack.length) {
    const n = stack.pop()!;
    if (n.dept_cd === dept) return n;
    stack.push(...n.children);
  }
  return null;
}
