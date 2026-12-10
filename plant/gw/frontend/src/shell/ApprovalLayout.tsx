// 상단 탭 `전자결재`의 왼쪽 메뉴(개요 2.1절 그대로). 건수는 03 `ap_counts`가 주는 값이다.
import { NavLink, Outlet, useNavigate } from "react-router";
import { APPROVAL_SETTING_IDS, leavesOf, type BoxCode } from "../api";
import { useGwData } from "./GwData";
import { navItemClass, SideLayout } from "./SideLayout";

const boxPath = (box: BoxCode) => `/approval/box/${encodeURIComponent(box)}`;

export function ApprovalLayout() {
  const { menu, counts, folders } = useGwData();
  const navigate = useNavigate();
  // 양식관리·직인관리는 화면 권한(묶음 SY-ORGFORM)이 있는 사람에게만 보인다. 개인문서함은 모든 사원에게 보인다.
  const canSee = (id: string) => leavesOf(menu).some((n) => n.program_id === id && n.can_read !== false);

  const Line = ({ box, label, to, folder, count }: { box?: BoxCode; label: string; to?: string; folder?: number; count?: number }) => {
    const n = count ?? (box ? counts[box] : undefined); // 묶음 줄은 묶음의 건수(함 전체 건수가 아니다)
    const target = to ?? boxPath(box!) + (folder ? `?folder=${folder}` : "");
    return (
      <NavLink to={target} end className={({ isActive }) => navItemClass(isActive)} style={{ paddingLeft: folder ? 40 : 24 }}>
        <span className="truncate">{label}</span>
        {n !== undefined && <span className="text-ink-2">({n})</span>}
      </NavLink>
    );
  };
  const Group = ({ label }: { label: string }) => <div className="px-2 pt-2 pb-[2px] font-semibold text-ink-2">{label}</div>;
  const Folders = ({ box }: { box: "진행상신" | "완료상신" }) => (
    <>{folders.filter((f) => f.box === box).map((f) => <Line key={f.folder_seq} box={box} folder={f.folder_seq} label={f.name} count={f.count} />)}</>
  );

  const nav = (
    <>
      <div className="p-2">
        <button className="btn btn-primary w-full" style={{ height: 30 }} onClick={() => navigate("/approval/compose")}>새 결재 작성</button>
      </div>
      <Line box="결재할문서" label="결재할 문서" />
      <Line box="임시저장" label="임시저장" />
      <Line box="회수" label="회수" />
      <Group label="진행" />
      <Line box="진행상신" label="상신" /><Folders box="진행상신" />
      <Line box="진행승인" label="승인" />
      <Line box="진행참조열람" label="참조/열람" />
      <Group label="완료" />
      <Line box="완료상신" label="상신" /><Folders box="완료상신" />
      <Line box="완료승인" label="승인" />
      <Line box="완료수신" label="수신" />
      <Line box="완료반려" label="반려" />
      <Line box="완료참조열람" label="참조/열람" />
      <Group label="환경설정" />
      {canSee(APPROVAL_SETTING_IDS[0]) && <Line to="/approval/settings/forms" label="양식관리" />}
      <Line to="/approval/settings/folders" label="개인문서함" />
      {canSee(APPROVAL_SETTING_IDS[1]) && <Line to="/approval/settings/seals" label="직인관리" />}
    </>
  );
  return <SideLayout title="전자결재" nav={nav}><Outlet /></SideLayout>;
}
