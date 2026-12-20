#!/bin/sh
# 장비 묶음의 비밀값과 DNS 설정을 서버에서 만든다(켤 때마다 돈다. 있는 열쇠는 그대로 둔다).
# 열쇠는 볼륨에만 있고 저장소·이미지·로그·명령줄에 남지 않는다. 화면에는 무엇을 만들었는지만 적는다.
set -eu
N=${GEAR_NET:?}
D=garampower.example
umask 077

key() { # $1 폴더 $2 이름 $3 CN [SAN]
	[ -s "$1/$2.key" ] && return
	openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$3" ${4:+-addext "subjectAltName=$4"} \
		-keyout "$1/$2.key.new" -out "$1/$2.crt.new" 2>/dev/null
	mv "$1/$2.crt.new" "$1/$2.crt"; mv "$1/$2.key.new" "$1/$2.key"
	echo "만듦: $2 인증서"
}

# DKIM: 중계가 서명하는 열쇠(중계만 마운트)
if [ ! -s /v/dkim/$D.private ]; then
	openssl genrsa -traditional -out /v/dkim/$D.private.new 2048 2>/dev/null
	mv /v/dkim/$D.private.new /v/dkim/$D.private
	echo "만듦: DKIM 열쇠"
fi
key /v/mx mx "mx.$D"
key /v/partner partner mail.hanbit-heavy.example
chmod 0644 /v/mx/mx.crt /v/partner/partner.crt

# DNS 정상본(공개 열쇠는 비밀이 아니다). 켤 때 설정을 정상본으로 맞춘다(앞서 체험이 남긴 것을 지운다)
pub=$(openssl rsa -in /v/dkim/$D.private -pubout 2>/dev/null | grep -v -- -----  | tr -d '\n')
txt() { # 250자씩 나눈다
	printf 'txt-record=%s' "$1"
	echo "$2" | fold -w 250 | while IFS= read -r c; do printf ',"%s"' "$c"; done
	echo
}
{
	echo "# 사내 DNS. 바깥으로 묻지 않는다."
	printf '%s\n' no-resolv no-hosts log-queries log-facility=- local=/example/ local=/in-addr.arpa/
	grep -v '^#' /gear/hosts | while read -r h z i; do echo "host-record=$h.$D,$h,$N.$z.$i"; done
	echo "server=/corp.garampower.internal/$N.40.21"
	echo "mx-host=$D,mx.$D,10"
	txt "$D" "v=spf1 ip4:$N.40.25 -all"
	txt "mail._domainkey.$D" "v=DKIM1; k=rsa; p=$pub"
	txt "_dmarc.$D" "v=DMARC1; p=reject; rua=mailto:dmarc@$D; adkim=s; aspf=s"
} > /v/dns/dnsmasq.conf.good.new
chmod 0644 /v/dns/dnsmasq.conf.good.new
mv /v/dns/dnsmasq.conf.good.new /v/dns/dnsmasq.conf.good
cp /v/dns/dnsmasq.conf.good /v/dns/dnsmasq.conf.new && mv /v/dns/dnsmasq.conf.new /v/dns/dnsmasq.conf
rm -f /v/dns/dnsmasq.conf.replaced
echo "DNS 설정을 정상본으로 맞춤"

# 상자 출력 폴더의 주인(상자는 자기 폴더만 쓴다)
for d in /v/out/*; do
	[ -d "$d" ] || continue
	case ${d##*/} in dlp) o=10001 ;; pc) o=10002 ;; rspamd) o=11333 ;; remote) o=1001 ;; *) o=0 ;; esac  # remote: Guacamole(1001)
	chown "$o:$o" "$d"; chmod 0755 "$d"
done
chmod 0755 /v/in

# 원격 접속 게이트웨이(remote/gen_secrets.py): 쓰는 곳마다 다른 볼륨에 값 하나씩. 있는 값은 그대로 둔다. 값은 출력하지 않는다
if [ -d /v/remote/master ]; then
	DESKTOP_HOST=$N.20.11 python3 /gear/gen_secrets.py /v/remote
	cp /gear/01-schema.sql /v/remote/guac-init/01-schema.sql
	chmod 0644 /v/remote/guac-init/*.sql && chmod 0755 /v/remote/guac-init
	cp /gear/Caddyfile /v/remote/tls/Caddyfile && chmod 0644 /v/remote/tls/Caddyfile
	chown 70:70 /v/pg/rw /v/pg/ro && chmod 0755 /v/pg/rw /v/pg/ro  # PostgreSQL(70)의 소켓 폴더
fi

# 수집기가 만료를 보는 인증서의 공개 사본(AI 24 3.3절). 열쇠(.key)는 두지 않는다: 수집기에는 이 볼륨만 읽기 전용으로 붙는다. 켤 때마다 다시 복사한다. remote.crt를 만드는 gen_secrets.py 뒤에 둔다(처음 켤 때도 셋 다 들어가게)
for c in /v/mx/mx.crt /v/partner/partner.crt /v/remote/tls/remote.crt; do
	if [ -s "$c" ]; then cp "$c" /v/pubcerts/; fi
done
chmod 0755 /v/pubcerts && chmod 0644 /v/pubcerts/*.crt
