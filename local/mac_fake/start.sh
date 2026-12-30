#!/bin/sh
# The invented Mac's start: keys of its own making, the client's half in the volume the system
# service mounts, then sshd. authorized_keys starts empty: the test writes the line the real
# `make system-authorized-key` prints.
set -eu
ssh-keygen -q -t ed25519 -N "" -C mac-fake -f /home/app/host_key
rm -f /keys/id_ed25519 /keys/id_ed25519.pub
ssh-keygen -q -t ed25519 -N "" -C mission-control -f /keys/id_ed25519
printf 'host.docker.internal %s\n' "$(cut -d ' ' -f 1,2 /home/app/host_key.pub)" >/keys/known_hosts
: >/home/app/.ssh/authorized_keys
chmod 600 /home/app/.ssh/authorized_keys
exec /usr/sbin/sshd -D -e -f /mac/sshd_config
