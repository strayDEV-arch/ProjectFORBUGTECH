#!/bin/bash
# Выполнить команду внутри отдельного окружения Debian или Arch.
# Работает без прав администратора; сама Ubuntu не меняется.
#   enter.sh debian|arch "команды"
BASE="${SVERKA_BUILD:-$HOME/sverka-build}"
ROOTFS="$BASE/debian"
[ "$1" = arch ] && ROOTFS="$BASE/arch/root.x86_64"
mkdir -p "$BASE/work" "$BASE/out" "$ROOTFS/work" "$ROOTFS/out"
exec bwrap --unshare-user --uid 0 --gid 0 --unshare-pid --die-with-parent \
  --bind "$ROOTFS" / --dev /dev --proc /proc --tmpfs /tmp \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --bind "$BASE/work" /work --bind "$BASE/out" /out \
  --clearenv --setenv HOME /root --setenv LANG C.UTF-8 \
  --setenv PATH /usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  --chdir /work /bin/bash -c "$2"
