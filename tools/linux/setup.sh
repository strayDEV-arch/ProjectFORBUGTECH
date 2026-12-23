#!/bin/bash
# Один раз поставить в окружения сборки нужные библиотеки. Повторный запуск ничего не переделывает.
set -e
HERE="$(dirname "$(readlink -f "$0")")"
BASE="${SVERKA_BUILD:-$HOME/sverka-build}"

if [ ! -f "$BASE/debian.ready" ]; then
  "$HERE/enter.sh" debian '
set -e
export DEBIAN_FRONTEND=noninteractive
O="-o APT::Sandbox::User=root -o Dpkg::Use-Pty=0"
dpkg --configure -a > /tmp/apt.log 2>&1 || true
apt-get $O update -qq
install() {
  apt-get $O install -y -qq --no-install-recommends \
    binutils zstd file fonts-crosextra-carlito fonts-dejavu-core libglib2.0-0 libgl1 libegl1 libfontconfig1 \
    libdbus-1-3 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
    libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libx11-xcb1 libnss3 \
    libxcomposite1 libxdamage1 libxrandr2 libxtst6 libxi6 libxkbfile1 libasound2 libwayland-client0 \
    libwayland-cursor0 libwayland-egl1 libgbm1 libdrm2 libxshmfence1 >> /tmp/apt.log 2>&1
}
install || { dpkg --configure -a >> /tmp/apt.log 2>&1 && install; } || { tail -30 /tmp/apt.log; exit 1; }
pip install -q --no-cache-dir --root-user-action=ignore -r /work/requirements.txt -r /work/requirements-dev.txt
'
  touch "$BASE/debian.ready"
fi

if [ ! -f "$BASE/arch.ready" ]; then
  "$HERE/enter.sh" arch '
set -e
echo "Server = https://geo.mirror.pkgbuild.com/\$repo/os/\$arch" > /etc/pacman.d/mirrorlist
pacman-key --init > /tmp/key.log 2>&1 && pacman-key --populate archlinux >> /tmp/key.log 2>&1 || { tail -20 /tmp/key.log; exit 1; }
# временное окружение без прав администратора не умеет сменить пользователя для скачивания; подписи пакетов проверяются как обычно
sed -i "s/^DownloadUser/#DownloadUser/" /etc/pacman.conf
pacman -Syu --noconfirm --needed fakeroot binutils debugedit > /tmp/pacman.log 2>&1 || { tail -30 /tmp/pacman.log; exit 1; }
'
  touch "$BASE/arch.ready"
fi
echo "Окружения сборки готовы."
