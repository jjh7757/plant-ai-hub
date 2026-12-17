#!/bin/sh
# 상자 틀(설계 AI 13 2.2절). 장비의 원래 명령을 감싸 화면 글·상태·프로그램 목록을 $BOX_OUT 에 남기고,
# $BOX_IN/$BOX_NAME.want 에 적힌 정해진 이름의 일만 한다. 쓰는 법은 ../상자.md.
#   box.sh run 명령…        장비를 띄운다(컨테이너의 첫 명령)
#   box.sh tee 파일 바이트 [표시 파일]   표준 입력을 파일에 덧붙이고 넘치면 파일.1 로 넘긴다(방화벽 기록 등)
set -u
O=${BOX_OUT:-/box-out}
IN=${BOX_IN:-/box-in}
NAME=${BOX_NAME:?BOX_NAME}
RUN=${BOX_RUN:-/tmp/box}
JOBS=${BOX_JOBS:-/box/jobs}
MAX=${BOX_LOG_MAX:-4194304}

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
# mawk(Debian)는 표준 입력을 크게 모아 읽는다. 줄마다 바로 적게 한다
AWK_LINE=; awk -W version 2>/dev/null | grep -q mawk && AWK_LINE="-W interactive"
export BOX_OUT="$O" BOX_IN="$IN" BOX_RUN="$RUN"

put() { # 파일 내용을 한 번에 바꾼다(반쯤 쓴 것을 읽지 않게)
	printf '%s\n' "$2" > "$1.new" && mv -f "$1.new" "$1"
}

# 줄마다 UTC 시각을 붙여 파일에 덧붙이고, 넘치면 .1 로 넘긴다. echo=1 이면 화면(도커 로그)에도 낸다
stamp() {
	n=0; [ -f "$1" ] && n=$(wc -c < "$1")
	# 표시 파일은 환경으로 넘긴다(명령줄에 임시 폴더 경로가 보이지 않게)
	CTL="${5:-}" TZ=UTC awk $AWK_LINE -v out="$1" -v max="$2" -v echo="$3" -v n="$n" -v ts="$4" '
	BEGIN { ctl = ENVIRON["CTL"] }
	{ if (ctl != "" && (getline x < ctl) >= 0) { close(ctl); system("rm -f \"" ctl "\""); close(out); n = 0; if ($0 == "") next }
	  line = (ts ? strftime("%Y-%m-%dT%H:%M:%SZ") " " : "") $0
	  if (echo) { print $0; fflush() }
	  print line >> out; fflush(out); n += length(line) + 1
	  if (n > max) { close(out); system("mv -f \"" out "\" \"" out ".1\""); n = 0 } }'
}

state() { # 도커의 {{json .State}} 와 같은 모양
	run=false; st=exited; [ "$1" = running ] && run=true && st=running
	put "$O/state.json" "{\"Status\":\"$st\",\"Running\":$run,\"Paused\":false,\"Restarting\":false,\"OOMKilled\":false,\"Dead\":false,\"Pid\":${2:-0},\"ExitCode\":${3:-0},\"Error\":\"\",\"StartedAt\":\"$STARTED\",\"FinishedAt\":\"$FINISHED\"}"
}

top() { # docker top -eo pid,user,etimes,pcpu,args 와 같은 모양. 상자 자신의 일(감시·기록)은 뺀다
	hide=" $(tr "\n" " " 2>/dev/null < "$RUN/hide") "
	up=$(cut -d' ' -f1 /proc/uptime)
	for d in /proc/[0-9]*; do
		p=${d#/proc/}
		a=$(tr '\0\n\t' '   ' 2>/dev/null < "$d/cmdline") || continue
		printf '%s\t%s\n' "$p" "$a"
	done | awk -F'\t' -v up="$up" -v hide="$hide" '
	BEGIN { while ((getline l < "/etc/passwd") > 0) { split(l, f, ":"); who[f[3]] = f[1] } }
	{ p = $1; a = $2; s = ""; if ((getline s < ("/proc/" p "/stat")) <= 0) next; close("/proc/" p "/stat")
	  sub(/^[^)]*\) /, "", s); split(s, f, " ")
	  if (index(hide, " " p " ") || index(hide, " " f[2] " ")) next
	  uid = ""; while ((getline l < ("/proc/" p "/status")) > 0) if (l ~ /^Uid:/) { split(l, u, /[ \t]+/); uid = u[2] }
	  close("/proc/" p "/status")
	  e = int(up - f[20] / 100); if (e < 0) e = 0
	  c = e > 0 ? (f[12] + f[13]) / 100 / e * 100 : 0
	  sub(/ +$/, "", a); if (a == "") a = "[" f[1] "]"
	  rows[++n] = sprintf("%s %s %d %.1f %s", p, (uid in who ? who[uid] : uid), e, c, a) }
	END { print "PID USER ELAPSED %CPU COMMAND"; for (i = 1; i <= n; i++) print rows[i] }' > "$O/top.txt.new" && mv -f "$O/top.txt.new" "$O/top.txt"
}

confs() { # BOX_CONF 에 적은 설정 파일이 바뀌면 conf/ 에 옮겨 둔다(수집기가 바뀐 줄을 읽는다)
	for f in ${BOX_CONF:-}; do
		b="$O/conf/$(basename "$f")"
		[ -r "$f" ] && ! cmp -s "$f" "$b" 2>/dev/null && cp "$f" "$b.new" && mv -f "$b.new" "$b"
		[ -f "$b" ] && chmod 0644 "$b"  # 수집기(10500)가 읽는다. 옛 판이 남긴 0600 사본도 고친다
	done
}

job() { # $1 번호, $2 이름. 정해진 이름만. 글은 job.log, 끝나면 ack
	case $2 in restart|[a-z0-9]|[a-z0-9]*[a-z0-9]) ;; *) return ;; esac
	case $2 in *[!a-z0-9-]*) return ;; esac
	[ ${#2} -le 32 ] || return
	if [ "$2" = restart ]; then
		kill -USR1 "$BOXPID"; code=0
	elif [ "$2" = newlog ]; then  # 화면 글을 새 파일로 시작한다. 앞의 것은 out.old.log 에 남긴다(수집기는 읽지 않는다)
		cat "$O/out.log.1" "$O/out.log" > "$O/out.old.log" 2>/dev/null
		rm -f "$O/out.log.1" "$O/out.log"; : > "$RUN/newlog"; echo > "$RUN/fifo"; code=0
	elif [ -f "$JOBS/$2" ]; then
		echo "$(now) 일 $2 시작" > "$O/job.log"
		timeout "${BOX_JOB_SEC:-120}" sh "$JOBS/$2" >> "$O/job.log" 2>&1; code=$?
		echo "$(now) 일 $2 끝(종료 코드 $code)" >> "$O/job.log"
		[ -e "$RUN/restart-now" ] && rm -f "$RUN/restart-now" && kill -USR1 "$BOXPID"
	else
		code=127
	fi
	put "$O/ack" "$1 $2 $code"
}

watch() { # 부탁 보기(1초), 프로그램 목록·설정(5초)
	seen=$(cut -d' ' -f1 "$IN/$NAME.want" 2>/dev/null)  # 켜지기 전의 부탁은 하지 않는다
	while :; do
		if [ -r "$IN/$NAME.want" ] && read -r n w < "$IN/$NAME.want" && [ "$n" != "$seen" ]; then
			seen=$n
			case $n in ''|*[!0-9]*) ;; *) job "$n" "$w" ;; esac
		fi
		sleep 1
	done
}

tick() { # 프로그램 목록·설정(5초). 일이 길어도 멈추지 않게 따로 돈다
	while :; do top; confs; sleep 5; done
}

case ${1:-} in
tee) stamp "$2" "$3" 0 0 "${4:+$RUN/$4}"; exit ;;  # 표시 파일은 $BOX_RUN 아래 이름(명령줄에 경로를 남기지 않는다)
run) shift ;;
*) echo "사용: box.sh run 명령… | box.sh tee 파일 바이트" >&2; exit 2 ;;
esac

mkdir -p "$O/conf" "$RUN"
BOXPID=$$
STARTED=0001-01-01T00:00:00Z FINISHED=0001-01-01T00:00:00Z
CHILD=0 RESTART=0 STOP=0
rm -f "$RUN/fifo" "$RUN/hide" "$RUN/newlog"
mkfifo "$RUN/fifo"
stamp "$O/out.log" "$MAX" 1 1 "$RUN/newlog" < "$RUN/fifo" &
echo "$!" > "$RUN/hide"
exec 3> "$RUN/fifo"
watch < /dev/null &
WATCH=$!
tick < /dev/null &
TICK=$!
echo "$WATCH $TICK" >> "$RUN/hide"
trap 'RESTART=1; kill -TERM $CHILD 2>/dev/null' USR1
trap 'STOP=1; kill -TERM $CHILD 2>/dev/null' TERM INT

while :; do
	"$@" >&3 2>&3 < /dev/null &
	CHILD=$! STARTED=$(now)
	state running "$CHILD"
	code=0
	while kill -0 "$CHILD" 2>/dev/null; do wait "$CHILD"; code=$?; done
	FINISHED=$(now)
	state exited 0 "$code"
	[ "$STOP" = 1 ] && break
	if [ "$RESTART" = 1 ]; then RESTART=0; else sleep "${BOX_AGAIN:-5}"; fi
	[ "$STOP" = 1 ] && break
done
kill "$WATCH" "$TICK" 2>/dev/null
exec 3>&-
wait
exit "$code"
