#!/bin/sh
# Construye un RPM de libfprint de Fedora con el driver focaltech_spi incluido.
#
# Requisitos (una vez):
#   sudo dnf install -y rpm-build rpmdevtools opencv-devel
#   sudo dnf builddep -y libfprint
#
# Uso:  ./make-rpm.sh            -> RPMs en build/rpmbuild/RPMS/x86_64/
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
BUILD="$ROOT/build"
TOP="$BUILD/rpmbuild"
DRIVER_VERSION=$(python3 -I -c "exec(open('$ROOT/version.py').read()); print(__version__.replace('-', '~'))")

mkdir -p "$BUILD" && cd "$BUILD"
SRPM=$(ls libfprint-*.src.rpm 2>/dev/null | head -1 || true)
if [ -z "$SRPM" ]; then
    dnf download --source libfprint
    SRPM=$(ls libfprint-*.src.rpm | head -1)
fi
rm -rf srpm && mkdir srpm && (cd srpm && rpm2cpio "../$SRPM" | cpio -idm --quiet)
TARBALL=$(ls srpm/libfprint-v*.tar.gz)
UPVER=$(basename "$TARBALL" .tar.gz | sed 's/^libfprint-v//')

# parche regenerado desde el codigo actual del driver
rm -rf a b && mkdir a b
tar xzf "$TARBALL" -C a --strip-components=1
tar xzf "$TARBALL" -C b --strip-components=1
sh "$HERE/apply.sh" b >/dev/null
diff -ruN a b > "$HERE/0001-focaltech_spi.patch" || true
rm -rf a b

mkdir -p "$TOP/SOURCES" "$TOP/SPECS"
cp srpm/* "$TOP/SOURCES/"
cp "$HERE/0001-focaltech_spi.patch" "$HERE/61-focaltech-spi.rules" "$HERE/focaltech-spi.conf" "$TOP/SOURCES/"

python3 - "$TOP/SOURCES/libfprint.spec" "$TOP/SPECS/libfprint.spec" "$DRIVER_VERSION" <<'EOF'
import sys, re
src, dst, drv = sys.argv[1:]
s = open(src).read()
drvtag = drv.replace("~", "").replace(".", "_")
s = re.sub(r"^Release:.*$", f"Release:        %autorelease -e ft9362.{drvtag}", s, count=1, flags=re.M)
s = re.sub(r"^(Source0:.*)$",
           r"\1\nPatch100:       0001-focaltech_spi.patch\nSource100:      61-focaltech-spi.rules\nSource101:      focaltech-spi.conf",
           s, count=1, flags=re.M)
s = s.replace("BuildRequires:  meson\n", "BuildRequires:  meson\nBuildRequires:  opencv-devel\n", 1)
s = s.replace("%meson_install\n",
              "%meson_install\n"
              "install -Dpm 0644 %{SOURCE100} %{buildroot}%{_udevrulesdir}/61-focaltech-spi.rules\n"
              "install -Dpm 0644 %{SOURCE101} %{buildroot}%{_prefix}/lib/modprobe.d/focaltech-spi.conf\n", 1)
s = s.replace("%{_udevrulesdir}/70-libfprint-2.rules\n",
              "%{_udevrulesdir}/70-libfprint-2.rules\n"
              "%{_udevrulesdir}/61-focaltech-spi.rules\n"
              "%{_prefix}/lib/modprobe.d/focaltech-spi.conf\n", 1)
for needle in ("Patch100", "opencv-devel", "61-focaltech-spi.rules", "ft9362"):
    assert needle in s, needle
open(dst, "w").write(s)
EOF

rpmbuild -ba --define "_topdir $TOP" "$TOP/SPECS/libfprint.spec"
echo
echo "RPMs listos:"
ls "$TOP"/RPMS/*/libfprint-[0-9]*.rpm
