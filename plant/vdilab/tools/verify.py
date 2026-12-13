# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow", "pywinrm==0.5.0"]
# ///
"""가상 데스크톱 검증: 사람이 쓰는 길(게이트웨이 로그인 → 데스크톱)로 실제로 들어가 일하고, 끊고, 로그아웃하고, 이미지를 바꿔 본다. 5분쯤 걸린다.

    uv run tools/verify.py            # 세 대가 모두 비어 있어야 한다
"""

from __future__ import annotations

import sys
import time

import vdi  # noqa: I001 - adlab 도구의 경로를 넣어 주므로 먼저
import gateway
import guac
from vdi import ROOT, ad

A, B, OUTSIDER = "160021", "X250031", "150012"  # 설계 직원, 외부 설계 인력, 가상 데스크톱 대상이 아닌 직원
RESULTS: list[str] = []
FAILS = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global FAILS
    FAILS += not ok
    RESULTS.append(f"{'통과' if ok else '실패'}  {name}" + (f" | {detail}" if detail != "" else ""))
    print(RESULTS[-1], flush=True)


def wait(what, sec: float = 40, step: float = 0.3):
    """조건이 참이 될 때까지 기다려 (값, 걸린 초)를 준다."""
    t = time.time()
    while time.time() - t < sec:
        if got := what():
            return got, round(time.time() - t, 1)
        time.sleep(step)
    return None, round(time.time() - t, 1)


def using(user: str) -> str | None:
    return next((n for n, s in vdi.status().items() if s["state"] == "사용 중" and (s["user"] or "").lower() == user.lower()), None)


def ready(*names: str) -> bool:
    s = vdi.status()
    return all(s[n]["state"] == "준비됨" for n in names or vdi.DESKTOPS)


def view(token: str) -> tuple[str | None, dict[str, str]]:
    """로그인한 사람에게 보이는 것: (풀 번호, 따로 보이는 데스크톱)."""
    t = guac.groups(token)
    pool = next((g["identifier"] for g in t.get("childConnectionGroups", []) if g["name"] == gateway.POOL), None)
    return pool, {c["name"]: c["identifier"] for c in t.get("childConnections", [])}


def home(user: str, *files: str) -> str:
    return ad.ps(f"Get-ChildItem C:\\vdihome\\{user} | select -exp Name; " + "; ".join(f"Get-Content C:\\vdihome\\{user}\\{f} -Encoding UTF8" for f in files))


def reopen(token: str, cid: str) -> guac.Desktop | None:
    """게이트웨이가 앞 연결이 끝난 것을 알아차리기 전이면 '이미 쓰는 중'(429)이라고 한다."""
    try:
        return guac.Desktop(token, cid, kind="c")
    except ConnectionError as e:
        if "429" in str(e):
            return None
        raise


def clean() -> None:
    ad.ps(f"Remove-Item C:\\vdihome\\{A}\\verify-*, C:\\vdihome\\{B}\\verify-* -Force -ErrorAction SilentlyContinue")


def logout(d: guac.Desktop, name: str) -> float:
    d.terminal()
    d.type("xfce4-session-logout --logout --fast\n")
    wait(lambda: vdi.status()[name]["state"] != "사용 중", 20)
    return wait(lambda: ready(name), 60)[1]


def main() -> None:
    pw = ad.env()["USER_PASSWORD"]
    if not ready():
        raise SystemExit("세 대가 모두 비어 있어야 합니다: " + str(vdi.status()))
    start = vdi.status()["vdi01"]["image"]
    clean()

    # 1. 들어오는 문
    check("틀린 비밀번호는 거절", guac.login(A, "wrong-" + pw)[0] == 403)
    check("가상 데스크톱 대상이 아닌 직원은 맞는 비밀번호로도 거절", guac.login(OUTSIDER, pw)[0] == 403)
    st, got = guac.login(A, pw, second_factor=False)
    check("비밀번호만으로는 들어오지 못함(2단계 인증)", st != 200 and "authToken" not in got, st)
    st, got = guac.login(A, pw)
    check("AD 계정과 인증번호로 로그인", st == 200, got.get("dataSource"))
    ta = got["authToken"]
    pool, own = view(ta)
    check("풀 하나만 보임(기계를 고르지 않는다)", bool(pool) and not own)

    # 2. 데스크톱 안
    t = time.time()
    a = guac.Desktop(ta, pool)
    na, _ = wait(lambda: using(A))
    sec = round(time.time() - t, 1)
    check("빈 데스크톱이 배정되고 다시 로그인하지 않음", bool(na), f"{na}, {sec}초")
    time.sleep(8)
    a.terminal()
    other = next(ip for n, ip in vdi.DESKTOPS.items() if n != na)
    a.type("D=$(findmnt -nt cifs -o TARGET); echo keep > $D/verify-keep.txt; echo gone > ~/gone.txt\n")
    a.type(f"for t in {other}/3389 10.90.20.20/8480 10.90.40.21/3389 1.1.1.1/443; do timeout 3 bash -c \"</dev/tcp/$t\" 2>/dev/null && echo open $t || echo no $t; done > $D/verify-in.txt\n")
    a.type("(sudo -n id; su -c id </dev/null; wget -qO- -T3 http://10.90.20.20:8480/; mount | grep cifs) >> $D/verify-in.txt 2>&1; echo end >> $D/verify-in.txt\n")
    time.sleep(16)
    a.shot(ROOT / ".generated" / "desktop.png")
    inside = home(A, "verify-in.txt")
    check("안의 시험이 끝까지 돎", "end" in inside.splitlines()[-1:][0] if inside else False)
    check("옆 데스크톱·도메인 컨트롤러 관리·인터넷으로 나가지 못함", all(f"no {t}" in inside for t in (f"{other}/3389", "10.90.40.21/3389", "1.1.1.1/443")))
    check("풀의 상태(누가 쓰는지)를 데스크톱에서 읽지 못함", "준비됨" not in inside and "사용 중" not in inside)
    check("관리자 권한 없음", "uid=0" not in inside)
    check("개인 폴더는 본인의 Kerberos 표로, 암호화해 연결", "sec=krb5" in inside and "seal" in inside and f"vdihome$/{A}" in inside)

    # 3. 두 사람
    tb = guac.login(B, pw)[1].get("authToken")
    pool_b, own_b = view(tb)
    check("다른 사람에게 남의 데스크톱이 보이지 않음", na not in own_b)
    t = time.time()
    b = guac.Desktop(tb, pool_b)
    nb, _ = wait(lambda: using(B))
    sec = round(time.time() - t, 1)
    check("두 번째 사람은 다른 데스크톱", bool(nb) and nb != na, f"{B} → {nb}, {sec}초")
    acl = ad.ps(f"(Get-Acl C:\\vdihome\\{A}).Access | % {{ $_.IdentityReference.Value }} | sort -Unique")
    check("개인 폴더는 본인과 관리자만", sorted([x.strip() for x in acl.splitlines()]) == sorted([f"GARAM\\{A}", "BUILTIN\\Administrators", "NT AUTHORITY\\SYSTEM"]), acl.replace("\n", ", "))

    # 4. 연결만 끊김
    a.close()
    closed = time.time()
    time.sleep(3)
    check("연결이 끊겨도 데스크톱은 그대로", using(A) == na)
    ta = guac.login(A, pw)[1]["authToken"]
    _, own = view(ta)
    check("다시 들어오면 쓰던 데스크톱이 보임", list(own) == [na], list(own))
    a, _ = wait(lambda: reopen(ta, own.get(na, "0")), 40, 1)
    check("쓰던 데스크톱으로 다시 연결", a is not None, f"끊은 지 {time.time() - closed:.0f}초 뒤")
    time.sleep(6)
    a.type("ls ~ > $D/verify-again.txt\n")  # 열어 둔 터미널과 그 안의 변수가 살아 있어야 써진다
    time.sleep(3)
    check("하던 일이 그대로(열어 둔 터미널에서 이어서 침)", "gone.txt" in home(A, "verify-again.txt").split())

    # 5. 로그아웃 = 초기화
    sec = logout(a, na)
    check("로그아웃하면 초기화하고 다시 준비됨", ready(na), f"{sec}초")
    time.sleep(3)
    pool, own = view(ta)
    check("초기화된 데스크톱은 나눠 주는 묶음으로 돌아감", not own and bool(pool))
    a = guac.Desktop(ta, pool)
    na, _ = wait(lambda: using(A))
    time.sleep(8)
    a.terminal()
    a.type("D=$(findmnt -nt cifs -o TARGET); (ls ~; cat $D/verify-keep.txt) > $D/verify-new.txt\n")
    time.sleep(4)
    new = home(A, "verify-new.txt").split()
    check("바탕에 둔 파일은 사라지고 개인 폴더의 파일은 남음", "keep" in new and "gone.txt" not in new)
    logout(a, na)

    # 6. 표준 이미지 교체와 되돌리기(v1 ↔ v2). B는 계속 쓰고 있다
    to = "v2" if start == "v1" else "v1"
    free = [n for n in vdi.DESKTOPS if n != nb]
    vdi.use(to)
    t = time.time()
    vdi.refresh()
    wait(lambda: ready(*free) and all(vdi.status()[n]["image"] == to for n in free), 60)
    sec = round(time.time() - t, 1)
    s = vdi.status()
    check(f"이미지 교체 {start}→{to}: 빈 데스크톱이 새 판으로", all(s[n]["image"] == to for n in free), f"{sec}초")
    check("쓰고 있는 사람은 끊기지 않음", s[nb]["image"] == start and using(B) == nb and b.alive, b.error)
    logout(b, nb)
    check("그 사람도 로그아웃하면 새 판", vdi.status()[nb]["image"] == to)

    # 7. 바뀐 이미지는 쓰지 않는다
    vdi.volume("cp --reflink=auto /images/golden-v1.qcow2 /images/golden-tampered.qcow2 && chmod u+w /images/golden-tampered.qcow2 && "
               "printf X | dd of=/images/golden-tampered.qcow2 bs=1 seek=1000000 conv=notrunc 2>/dev/null && "
               "sed 's/\"v1\"/\"tampered\"/' /images/golden-v1.json > /images/golden-tampered.json")
    try:
        vdi.use("tampered")
        vdi.host("sh", "-c", "echo system_powerdown | socat - UNIX-CONNECT:/run/vdi03.sock")
        bad, _ = wait(lambda: vdi.status()["vdi03"]["state"] == "고장", 40)
        check("한 바이트라도 바뀐 이미지로는 켜지 않음", bool(bad) and "해시" in (vdi.status()["vdi03"]["error"] or ""), vdi.status()["vdi03"]["error"])
    finally:
        vdi.use(start)
        vdi.volume("rm -f /images/golden-tampered.*")
    vdi.refresh()
    _, sec = wait(lambda: ready() and all(x["image"] == start for x in vdi.status().values()), 90)
    check(f"되돌리기 {to}→{start}", all(x["image"] == start for x in vdi.status().values()) and ready(), f"{sec}초")

    # 8. 게이트웨이를 건너뛴 로그인은 데스크톱이 그룹 정책(GPO-VDI-Logon)으로 막는다
    for user, want in ((OUTSIDER, False), (B, True)):
        if not wait(lambda: ready("vdi02"), 60)[0]:
            raise RuntimeError("vdi02가 비어 있어야 이 시험에 뜻이 있다")
        cid = gateway.direct(user, A)
        d = guac.Desktop(guac.login(A, pw)[1]["authToken"], cid, kind="c")
        got_in, _ = wait(lambda: using(user), 15)
        check(f"그룹 정책: {'대상이 아닌 직원은 데스크톱도 거절' if not want else '같은 방법으로 대상 직원은 들어감(대조)'}", bool(got_in) == want, got_in or "열리지 않음")
        if got_in:
            time.sleep(8)  # 화면이 다 떠야 로그아웃을 칠 수 있다
            logout(d, got_in)
        d.close()
        gateway.undirect()

    # 9. 개인 폴더가 안 되면 로그인도 막는다
    wait(ready, 60)
    ad.ps(f"Rename-Item C:\\vdihome\\{B} {B}.off")
    try:
        tb = guac.login(B, pw)[1]["authToken"]
        b = guac.Desktop(tb, view(tb)[0])
        hit, _ = wait(lambda: next((s["error"] for s in vdi.status().values() if s.get("error")), None), 25)
        time.sleep(3)
        check("개인 폴더를 연결하지 못하면 들이지 않고 알린다", bool(hit) and using(B) is None, hit)
        b.close()
    finally:
        ad.ps(f"Rename-Item C:\\vdihome\\{B}.off {B}")
    vdi.refresh()
    wait(ready, 60)
    clean()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    try:
        main()
    except Exception as e:  # noqa: BLE001 - 중간에 멈춰도 그때까지의 결과와 이유를 남긴다
        check("검증이 끝까지 돎", False, repr(e)[:300])
    summary = f"가상 데스크톱 검증 {len(RESULTS) - FAILS}/{len(RESULTS)} 통과 ({time.time() - t0:.0f}초)"
    print(summary)
    with (ROOT / ".generated" / "verify-vdi.txt").open("a", encoding="utf-8", newline="\n") as f:
        f.write("\n".join([time.strftime("== %Y-%m-%d %H:%M:%S  ") + summary, *RESULTS]) + "\n")
    sys.exit(bool(FAILS))
