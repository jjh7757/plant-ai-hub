#!/bin/sh
set -eu
for f in /gear/rspamd/*.conf /gear/rspamd/*.inc; do sed "s/10\.90\./$GEAR_NET./g" "$f" > "/etc/rspamd/local.d/${f##*/}"; done
cp /gear/rspamd/override.d/* /etc/rspamd/override.d/
exec /usr/bin/rspamd -f
