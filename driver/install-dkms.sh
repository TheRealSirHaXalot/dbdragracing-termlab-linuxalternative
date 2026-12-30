#!/bin/sh
# Install the tested source and persistent seat permissions; do not reboot.
set -eu
if [ "$(id -u)" -ne 0 ]; then
    echo 'Run this installer as root.' >&2
    exit 1
fi
command -v dkms >/dev/null
driver_source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
driver_install_dir=/usr/src/dbdrag-racing-cb-das16-0.2.0
if [ -e "$driver_install_dir" ]; then
    cmp "$driver_source_dir/cb_das16_cs.c" "$driver_install_dir/cb_das16_cs.c"
    cmp "$driver_source_dir/dkms.conf" "$driver_install_dir/dkms.conf"
else
    install -d -m 755 "$driver_install_dir"
    install -m 644 "$driver_source_dir/cb_das16_cs.c" "$driver_source_dir/Makefile" "$driver_source_dir/dkms.conf" "$driver_install_dir/"
fi
if ! dkms status -m dbdrag-racing-cb-das16 -v 0.2.0 | grep -q .; then
    dkms add -m dbdrag-racing-cb-das16 -v 0.2.0
fi
dkms install -m dbdrag-racing-cb-das16 -v 0.2.0 -k "$(uname -r)"
install -m 644 "$driver_source_dir/70-dbdrag-racing-comedi.rules" /etc/udev/rules.d/70-dbdrag-racing-comedi.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=comedi --action=change
udevadm settle
modinfo -F filename cb_das16_cs
dkms status -m dbdrag-racing-cb-das16 -v 0.2.0
