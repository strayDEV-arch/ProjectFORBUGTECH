#!/bin/bash
# Собрать пакеты для Debian и Arch Linux. Запускается в WSL (Ubuntu): «Собрать для Linux.bat».
set -e
HERE="$(dirname "$(readlink -f "$0")")"
SRC="$(readlink -f "$HERE/../..")"
BASE="${SVERKA_BUILD:-$HOME/sverka-build}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/sverka/__init__.py" | tr -d '\r')"
DIST="$SRC/release/Дистрибутивы $VERSION"

python3 -I "$HERE/fetch.py" "$BASE"
mkdir -p "$BASE/work"
cp "$SRC/requirements.txt" "$SRC/requirements-dev.txt" "$BASE/work/"
"$HERE/setup.sh"

# в сборку копируется только код программы: документы из корня проекта туда не попадают
rm -rf "$BASE/work/src" "$BASE/work/arch" "$BASE/out"
mkdir -p "$BASE/work/src" "$BASE/work/arch" "$BASE/out" "$DIST"
cp -r "$SRC/sverka" "$SRC/ui" "$SRC/example" "$SRC/tools" "$SRC/tests" "$SRC/run.py" "$BASE/work/src/"
find "$BASE/work/src" -name __pycache__ -prune -exec rm -rf {} +

"$HERE/enter.sh" debian 'set -e; cd /work/src; python -m pytest -q -p no:cacheprovider; python tools/build_linux.py /out > /tmp/build.log 2>&1 || { tail -40 /tmp/build.log; exit 1; }; grep "^deb:" /tmp/build.log'

cp "$BASE/out/tree.tar" "$BASE/work/arch/"
sed "s/@VERSION@/$VERSION/" "$HERE/PKGBUILD" | tr -d '\r' > "$BASE/work/arch/PKGBUILD"
# makepkg не работает от имени администратора, поэтому здесь обычный пользователь
bwrap --unshare-user --uid 1000 --gid 1000 --unshare-pid --die-with-parent \
  --bind "$BASE/arch/root.x86_64" / --dev /dev --proc /proc --tmpfs /tmp \
  --bind "$BASE/work" /work --bind "$BASE/out" /out \
  --clearenv --setenv HOME /tmp --setenv LANG C.UTF-8 --setenv PATH /usr/local/bin:/usr/bin \
  --chdir /work/arch /bin/bash -c 'PKGDEST=/out BUILDDIR=/tmp/pkg makepkg --nodeps --force > /tmp/pkg.log 2>&1 || { tail -30 /tmp/pkg.log; exit 1; }'

cp "$BASE/out/"*.deb "$BASE/out/"*.pkg.tar.zst "$DIST/"
ls -l "$DIST"
