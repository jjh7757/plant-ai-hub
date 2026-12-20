// 조사 화면 조치 계획의 참고·위험 문장(설계 29번 3.3절). 조치 종류마다 고정 문장이고 모델이 쓴 글은 들어오지 않는다.
// 문장은 허브가 조치를 실제로 실행하는 곳, 곧 조치 서버(`plant/ops/responder/plantrespond`)의 `devices.py`·`app.py`가 하는 일만 적었다.
// 코드에서 확인하지 못한 효과(열려 있는 접속이 끊기는지, 다른 서버에 번지는지 등)는 적지 않는다. 근거 줄은 각 항목 위 주석에 있다.
import type { ActionKind } from "../api";

export interface ActionNote { ref: string; risk: string }

export const ACTION_NOTES: Record<ActionKind, ActionNote> = {
  // devices.py RemoteAccounts.set_locked: 원격 접속 서버 DB의 `guacamole_user.disabled`를 바꾸고 `locked()`로 다시 읽어 확인한다. 열려 있는 접속(`sessions`)을 끊는 문장은 없다.
  계정잠금: {
    ref: "원격 접속 서버에서 이 계정을 사용 중지 상태로 바꾸고, 바뀌었는지 다시 읽어 확인합니다. '해제'로 되돌릴 수 있습니다.",
    risk: "이 계정으로 일하는 사람은 새로 접속하지 못합니다. 이 조치에는 이미 열려 있는 접속을 끊는 동작이 들어 있지 않습니다.",
  },
  // devices.py SCHEMA(`blocked` 표, forward 사슬에서 출발지·목적지 모두 drop)·Firewall.put(막는 시간, 같은 주소는 시간을 새로 줌)·drop(해제), app.py `_address`(복구 길이 끊기는 주소는 거절)
  주소차단: {
    ref: "방화벽의 조치용 표에 이 주소를 넣어, 방화벽을 지나는 통신 가운데 이 주소가 보내거나 받는 것을 버립니다. 고른 시간이 지나면 방화벽이 스스로 풀고, '해제'로 먼저 풀 수도 있습니다.",
    risk: "이 주소와 오가는 통신이 모두 끊깁니다. 업무에 쓰는 주소라면 그 업무도 막힙니다. 복구 길까지 끊기는 주소는 조치 서버가 거절합니다.",
  },
  // devices.py SCHEMA(`isolated` 표)·Firewall.put·drop, app.py `_address`. 주소차단과 같은 길이고 표 이름만 다르다.
  서버분리: {
    ref: "방화벽의 조치용 표에 이 서버의 주소를 분리 대상으로 넣어, 방화벽을 지나는 통신 가운데 이 서버가 보내거나 받는 것을 버립니다. 고른 시간이 지나면 방화벽이 스스로 풀고, '해제'로 먼저 풀 수도 있습니다.",
    risk: "이 서버가 오가는 통신이 모두 끊겨, 이 서버에서 도는 업무도 멈춥니다. 복구 길까지 끊기는 주소는 조치 서버가 거절합니다.",
  },
  // devices.py Services.restart(`docker restart`, 상태 주소가 200으로 답할 때까지 기다림, 답하지 않으면 실패)·app.py act(RESTART는 해제 거절)
  서비스재시작: {
    ref: "정해 둔 서비스를 다시 시작한 뒤, 상태 주소가 응답할 때까지 기다려 확인합니다. 서비스의 로그는 그대로 남습니다.",
    risk: "다시 시작하는 동안 이 서비스를 쓸 수 없습니다. 정해진 시간 안에 응답하지 않으면 실패로 끝나고, 한 번 한 조치를 되돌리는 칸은 없습니다.",
  },
  // devices.py Services.revert(설정 파일을 정상본으로 바꾸고 `.replaced`로 이전 파일을 남김, 다시 시작해 응답 확인)·app.py act(REVERT는 해제 거절)
  설정복구: {
    ref: "설정 파일을 조치 서버가 정해 둔 정상본으로 바꾸고 서비스를 다시 시작한 뒤, 응답하는지 확인합니다. 바뀌기 전 파일은 옆에 '.replaced' 이름으로 남깁니다.",
    risk: "파일을 정상본으로 통째로 바꾸므로, 정상본을 만든 뒤 일부러 고친 설정이 있다면 함께 사라집니다. 다시 시작하는 동안 이 서비스를 쓸 수 없습니다.",
  },
  // devices.py LogBackup.backup(백업 명령은 `log --only <DB>`, 90초 제한, 끝난 뒤 사용률을 다시 읽어 80% 아래일 때만 성공, 열린 작업이 붙잡고 있으면 실패 문장)·app.py act(BACKUP은 해제 거절)
  로그백업: {
    ref: "정해 둔 DB의 로그를 백업한 뒤, 로그 사용률을 다시 읽어 경보 기준인 80% 아래로 내려갔을 때만 성공으로 알립니다.",
    risk: "끝나지 않은 작업이 로그를 붙잡고 있으면 백업이 끝나도 로그가 비워지지 않아 실패로 끝날 수 있습니다. 백업이 90초 안에 끝나지 않아도 실패로 봅니다.",
  },
  // devices.py Folders._old·clean(폴더 바로 아래, 이름 형식이 맞는 일반 파일, 수정 시각이 보관일보다 오래된 것만. 하위 폴더·링크 제외, 지우기 직전에 다시 확인)·app.py act(CLEAN은 해제 거절)
  파일정리: {
    ref: "정해 둔 폴더 바로 아래에서 이름 형식이 맞고 보관 기간이 지난 일반 파일만 지웁니다. 하위 폴더와 링크는 건드리지 않고, 지우기 직전에 파일마다 조건을 다시 확인합니다.",
    risk: "지운 파일은 되돌릴 수 없습니다. 누르기 전에 한 번 더 확인합니다.",
  },
};

/** 조치 종류의 참고·위험 문장. 모르는 종류(예전·새 허브가 보낸 값)는 null이고 화면은 이 칸을 그리지 않는다. */
export const actionNote = (kind: string): ActionNote | null => (Object.hasOwn(ACTION_NOTES, kind) ? ACTION_NOTES[kind as ActionKind] : null);
