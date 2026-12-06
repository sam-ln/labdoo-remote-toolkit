#!/bin/sh
# Build a Labtix (antiX) ISO with the Labdoo Remote Toolkit Client installed.
#
#   sudo packaging/labtix/build-iso.sh SOURCE.iso CLIENT.tar.gz OUTPUT.iso [labdoo-client.ini]
#
# SOURCE.iso     Labtix ISO, e.g. from https://ftp.labdoo.org/download/install-disk/Labtix/
# CLIENT.tar.gz  labdoo-rtk-client-*-linux-x86_64.tar.gz (match the ISO architecture)
# OUTPUT.iso     result
# labdoo-client.ini  optional; written into the config slot of the ISO.
#                Without it the slot stays empty and is filled later by the
#                server ("Configure USB stick"), on the .iso file or on the
#                stick the ISO was written to.
#
# The boot menu gets a new default entry that boots to RAM.
#
# Two stages:
#   base    Labtix root filesystem with extra packages, kernel headers
#           (for building the Broadcom wl driver on the laptop), the client
#           service and the log window, re-compressed.
#           Slow (minutes); cached in BASE_CACHE when given.
#   client  The client binary goes into /antiX/xtra.tgz, which antiX unpacks
#           over the root filesystem at boot (and copies to RAM with
#           toram). Changing the client only repacks the ISO.
#
# Environment:
#   WORK_DIR     scratch directory (default: ./build/labtix), needs ~8 GB
#   BASE_CACHE   directory to keep the base root filesystem between builds
#   APT_PROXY    https proxy for apt inside the image, e.g. http://127.0.0.1:3128
#   APT_CAINFO   CA bundle for apt (when the proxy intercepts TLS)
#
# Needs root (chroot, mount), xorriso, squashfs-tools, python3.

set -eu

SRC=$1
CLIENT_TGZ=$2
OUT=$3
CLIENT_INI=${4:-}
WORK_DIR=${WORK_DIR:-$(pwd)/build/labtix}
EXTRA_PKGS="bluez firmware-atheros nvme-cli hdparm smartmontools dmidecode pciutils iw rfkill wpasupplicant isc-dhcp-client alsa-utils"
NAME=labdoo-rtk-client
REPO=$(cd "$(dirname "$0")/../.." && pwd)

for t in xorriso unsquashfs mksquashfs; do
    command -v $t >/dev/null || { echo "missing $t" >&2; exit 1; }
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

ISO=$WORK_DIR/iso
ROOT=$WORK_DIR/root
TOOLS=$ROOT/rtk-build

cleanup() {
    for m in tmp proc sys dev; do
        if mountpoint -q "$ROOT/$m" 2>/dev/null; then umount -R "$ROOT/$m" || umount -lR "$ROOT/$m"; fi
    done
}
trap cleanup EXIT

echo "== extract ISO"
cleanup  # never delete a tree that still has /dev or /sys bound into it
rm -rf "$ISO" "$ROOT"
mkdir -p "$ISO"
xorriso -osirrox on -indev "$SRC" -extract / "$ISO" >/dev/null 2>&1
chmod -R u+w "$ISO"
[ -f "$ISO/antiX/linuxfs" ] || { echo "not an antiX ISO (no /antiX/linuxfs)" >&2; exit 1; }
COMP=$(unsquashfs -s "$ISO/antiX/linuxfs" | awk '/^Compression/ {print $2}')
BLOCK=$(unsquashfs -s "$ISO/antiX/linuxfs" | awk '/^Block size/ {print $3}')

# Everything the base depends on: the source ISO and the scripts below
BASE_KEY=$( {
    md5sum < "$ISO/antiX/linuxfs"
    md5sum < "$ISO/antiX/vmlinuz"
    cat "$0" "$REPO/packaging/client/labdoo-rtk-client.init" \
        "$REPO/packaging/client/labdoo-rtk-log" "$REPO/packaging/client/desktop-startup.sh"
} | sha256sum | cut -c1-16)
echo "   base key $BASE_KEY"

if [ -n "${BASE_CACHE:-}" ] && [ "$(cat "$BASE_CACHE/key" 2>/dev/null)" = "$BASE_KEY" ] \
        && [ -f "$BASE_CACHE/linuxfs" ]; then
    echo "== base root filesystem from cache $BASE_CACHE"
    for f in linuxfs linuxfs.md5 linuxfs.info; do
        [ -f "$BASE_CACHE/$f" ] && cp "$BASE_CACHE/$f" "$ISO/antiX/$f"
    done
else
build_base() {
echo "== extract root filesystem ($COMP, block $BLOCK)"
unsquashfs -q -d "$ROOT" "$ISO/antiX/linuxfs" >/dev/null
HAD_TMP=no; [ -d "$ROOT/tmp" ] && HAD_TMP=yes

echo "== chroot setup"
mkdir -p "$ROOT/tmp" "$TOOLS/lists/partial" "$TOOLS/archives/partial"
mount -t tmpfs tmpfs "$ROOT/tmp"
mount -t proc proc "$ROOT/proc"
mount --rbind /sys "$ROOT/sys"
mount --rbind /dev "$ROOT/dev"
# DNS for apt; the live system generates its own resolv.conf at boot, so
# remember what was there and restore it afterwards
RESOLV_SAVED=none
if [ -e "$ROOT/etc/resolv.conf" ] || [ -L "$ROOT/etc/resolv.conf" ]; then
    mv "$ROOT/etc/resolv.conf" "$ROOT/etc/resolv.conf.rtk-orig"
    RESOLV_SAVED=yes
fi
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"
chmod 0755 "$ROOT/usr/sbin/policy-rc.d"

# Separate apt state so the image's own sources and lists stay untouched
SUITE=$(sed -n 's/^\([a-z]*\)\/.*/\1/p' "$ROOT/etc/debian_version")
[ -n "$SUITE" ] || case $(cut -d. -f1 "$ROOT/etc/debian_version") in
    11) SUITE=bullseye ;; 12) SUITE=bookworm ;; 13) SUITE=trixie ;; *) echo "unknown Debian version" >&2; exit 1 ;;
esac
# Firmware comes only from Debian's non-free-firmware (non-free before
# bookworm): Debian puts firmware there only when it may be redistributed
case $SUITE in bullseye) FW_COMP=non-free ;; *) FW_COMP=non-free-firmware ;; esac
cat > "$TOOLS/sources.list" <<EOF
deb https://deb.debian.org/debian $SUITE main $FW_COMP
deb https://deb.debian.org/debian $SUITE-updates main $FW_COMP
deb https://deb.debian.org/debian-security $SUITE-security main $FW_COMP
EOF
cat > "$TOOLS/apt.conf" <<EOF
Dir::Etc::SourceList "/rtk-build/sources.list";
Dir::Etc::SourceParts "-";
Dir::State::Lists "/rtk-build/lists";
Dir::Cache::Archives "/rtk-build/archives";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
APT::Install-Recommends "false";
EOF
if [ -n "${APT_PROXY:-}" ]; then
    echo "Acquire::https::Proxy \"$APT_PROXY\";" >> "$TOOLS/apt.conf"
fi
if [ -n "${APT_CAINFO:-}" ]; then
    cp "$APT_CAINFO" "$TOOLS/ca.crt"
    echo 'Acquire::https::CAInfo "/rtk-build/ca.crt";' >> "$TOOLS/apt.conf"
fi

echo "== install packages"
in_root() { APT_CONFIG=/rtk-build/apt.conf chroot "$ROOT" /usr/bin/env DEBIAN_FRONTEND=noninteractive "$@"; }
in_root apt-get update -q
MISSING=""
for p in $EXTRA_PKGS; do
    chroot "$ROOT" dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || MISSING="$MISSING $p"
done
if [ -n "$MISSING" ]; then
    echo "   missing:$MISSING"
    in_root apt-get install -y -q $MISSING
fi

echo "== kernel headers for the Broadcom wl driver"
# Labtix ships broadcom-sta-dkms (source plus Broadcom's binary blob) but
# no headers for the kernel it boots, so wl can never be built and
# Broadcom Wi-Fi (e.g. BCM43142) has no driver. A prebuilt wl.ko may not
# be redistributed (proprietary blob linked into a kernel module), so the
# image only gets the headers (GPL) and the client builds wl on the
# laptop with DKMS when it finds a Broadcom card, as Debian does.
KVER=$(file -bL "$ISO/antiX/vmlinuz" | sed -n 's/.*version \([^ ]*\).*/\1/p')
echo "   boot kernel: ${KVER:-unknown}"
WL_DKMS=$(chroot "$ROOT" dpkg-query -W -f='${Version}' broadcom-sta-dkms 2>/dev/null || true)
if [ -z "$KVER" ] || [ ! -d "$ROOT/lib/modules/$KVER" ]; then
    echo "   cannot determine the boot kernel, skipping"
elif [ -z "$WL_DKMS" ]; then
    echo "   broadcom-sta-dkms not in the image, skipping"
elif [ -e "$ROOT/usr/src/linux-headers-$KVER/Makefile" ]; then
    echo "   headers already there"
else
    KPKG=$(chroot "$ROOT" dpkg-query -W -f='${Version}' "linux-image-$KVER" 2>/dev/null || true)
    [ -n "$KPKG" ] || { echo "linux-image-$KVER not installed in the image" >&2; exit 1; }
    KBASE=${KVER%-amd64}
    HDR_PKGS="linux-headers-$KVER linux-headers-$KBASE-common linux-kbuild-$KBASE"
    mkdir -p "$TOOLS/hdr"
    for pkg in $HDR_PKGS; do
        # Older backports kernels are gone from the archive, use the
        # Debian snapshot archive with checksum verification
        info=$(curl -fsSL ${APT_CAINFO:+--cacert "$APT_CAINFO"} \
            "https://snapshot.debian.org/mr/binary/$pkg/$KPKG/binfiles?fileinfo=1" \
            | python3 -c 'import json,sys
d=json.load(sys.stdin)
r=[x for x in d["result"] if x["architecture"] in ("amd64","all")][0]
print(r["hash"], d["fileinfo"][r["hash"]][0]["name"])')
        HASH=${info%% *}
        FILE=${info#* }
        curl -fsSL ${APT_CAINFO:+--cacert "$APT_CAINFO"} -o "$TOOLS/hdr/$FILE" "https://snapshot.debian.org/file/$HASH"
        echo "$HASH  $TOOLS/hdr/$FILE" | sha1sum -c --quiet
        echo "   fetched $FILE"
    done
    # Keep the headers' dkms hook from building modules into the image
    HOOK=$ROOT/etc/kernel/header_postinst.d/dkms
    [ -e "$HOOK" ] && mv "$HOOK" "$TOOLS/dkms-hook"
    DEBS=""
    for f in "$TOOLS"/hdr/*.deb; do DEBS="$DEBS /rtk-build/hdr/$(basename "$f")"; done
    in_root apt-get install -y -q $DEBS
    [ -e "$TOOLS/dkms-hook" ] && mv "$TOOLS/dkms-hook" "$HOOK"
    [ -e "$ROOT/usr/src/linux-headers-$KVER/Makefile" ] || { echo "kernel headers missing after install" >&2; exit 1; }
    AUDIT=$(chroot "$ROOT" dpkg --audit || true)
    [ -z "$AUDIT" ] || { echo "dpkg state not clean: $AUDIT" >&2; exit 1; }
fi
# Never ship a built wl.ko (e.g. from a Labtix release that has one)
if [ -n "$KVER" ] && [ -n "$WL_DKMS" ]; then
    chroot "$ROOT" dkms remove "broadcom-sta/${WL_DKMS%%-*}" -k "$KVER" >/dev/null 2>&1 || true
fi
WL_FOUND=$(find "$ROOT/lib/modules" "$ROOT/var/lib/dkms" -name 'wl.ko*' 2>/dev/null || true)
[ -z "$WL_FOUND" ] || { echo "prebuilt wl.ko left in the image: $WL_FOUND" >&2; exit 1; }
[ -z "$KVER" ] || chroot "$ROOT" depmod -a "$KVER"

echo "== client service and log window"
# The binary itself is not part of the base, it comes with xtra.tgz
mkdir -p "$ROOT/opt/$NAME" "$ROOT/etc/labdoo-rtk"
cat > "$ROOT/opt/$NAME/run.sh" <<EOF
#!/bin/sh
while true; do
    /opt/$NAME/$NAME -v
    sleep 5
done
EOF
chmod 0755 "$ROOT/opt/$NAME/run.sh"
install -m 0755 "$REPO/packaging/client/$NAME.init" "$ROOT/etc/init.d/$NAME"
# Terminal window with the live client log when the desktop starts
install -m 0755 "$REPO/packaging/client/labdoo-rtk-log" "$ROOT/usr/local/bin/labdoo-rtk-log"
sh "$REPO/packaging/client/desktop-startup.sh" "$ROOT"
# antiX's network check opens the connman window (cmst) at start when there is
# no network yet; the client joins Wi-Fi itself, so leave it out
for f in "$ROOT"/etc/desktop-session/startup \
         "$ROOT"/etc/skel/.desktop-session/startup* \
         "$ROOT"/usr/local/share/live-files/files/etc/desktop-session/startup \
         "$ROOT"/home/*/.desktop-session/startup \
         "$ROOT"/root/.desktop-session/startup; do
    [ -f "$f" ] || continue
    sed -i -E 's/^([[:space:]]*)(network-check-antix|network-readiness-state|cmst)([[:space:]].*)?$/\1#\2\3  # off: Labdoo RTK/' "$f"
done
in_root update-rc.d $NAME defaults

echo "== clean up image"
cleanup
rm -f "$ROOT/usr/sbin/policy-rc.d" "$ROOT/etc/resolv.conf"
[ "$RESOLV_SAVED" = yes ] && mv "$ROOT/etc/resolv.conf.rtk-orig" "$ROOT/etc/resolv.conf"
rm -rf "$TOOLS"
[ "$HAD_TMP" = yes ] || rmdir "$ROOT/tmp"

echo "== pack root filesystem"
rm -f "$ISO/antiX/linuxfs"
mksquashfs "$ROOT" "$ISO/antiX/linuxfs" -comp "$COMP" -b "$BLOCK" -noappend -no-progress -quiet
(cd "$ISO/antiX" && md5sum linuxfs > linuxfs.md5)
if [ -f "$ISO/antiX/linuxfs.info" ]; then
    KB=$(du -sk "$ROOT" | cut -f1)
    sed -i "s/^UncompressedSizeKB=.*/UncompressedSizeKB=$KB/" "$ISO/antiX/linuxfs.info"
fi
rm -rf "$ROOT"
}
build_base
if [ -n "${BASE_CACHE:-}" ]; then
    mkdir -p "$BASE_CACHE"
    for f in linuxfs linuxfs.md5 linuxfs.info; do
        [ -f "$ISO/antiX/$f" ] && cp "$ISO/antiX/$f" "$BASE_CACHE/$f"
    done
    echo "$BASE_KEY" > "$BASE_CACHE/key"
    echo "   base saved to $BASE_CACHE"
fi
fi

echo "== client binary in /antiX/xtra.tgz"
[ ! -e "$ISO/antiX/xtra.tgz" ] || { echo "the source ISO already has an xtra.tgz" >&2; exit 1; }
XTRA=$WORK_DIR/xtra
rm -rf "$XTRA"
mkdir -p "$XTRA/client" "$XTRA/root/opt/$NAME"
tar -xzf "$CLIENT_TGZ" -C "$XTRA/client" --strip-components=1
install -m 0755 "$XTRA/client/$NAME" "$XTRA/root/opt/$NAME/$NAME"
chmod 0755 "$XTRA/root/opt" "$XTRA/root/opt/$NAME"
tar -czf "$ISO/antiX/xtra.tgz" --owner=0 --group=0 --numeric-owner -C "$XTRA/root" opt
VERSION=$("$XTRA/root/opt/$NAME/$NAME" --version)
echo "   client $VERSION ($(du -k "$ISO/antiX/xtra.tgz" | cut -f1) KB)"
rm -rf "$XTRA"

echo "== boot menu: default entry boots to RAM"
GRUB=$ISO/boot/grub/grub.cfg
if [ -f "$GRUB" ] && ! grep -q -- '--id=labdoo-rtk' "$GRUB"; then
    awk '
        /^set default=/ && !done_default { print "set default=labdoo-rtk"; done_default=1; next }
        /^menuentry / && !done_entry {
            print "menuentry \" Labdoo Remote Toolkit (load to RAM)\" --id=labdoo-rtk {"
            print "linux /antiX/vmlinuz quiet toram"
            print "initrd /antiX/initrd.gz"
            print "}"
            print ""
            done_entry=1
        }
        # antiX sources config/bootmenu.cfg after "set default", which selects
        # "Language - Keyboard - Timezone" and turns the timeout off. The
        # timeout line comes after it, so set the default again there.
        /^set timeout=/ { print "set default=labdoo-rtk"; print "set timeout=5"; next }
        { print }
    ' "$GRUB" > "$GRUB.new" && mv "$GRUB.new" "$GRUB"
fi
ISOLINUX=$ISO/boot/isolinux/isolinux.cfg
for cfg in "$ISOLINUX" "$ISO/boot/syslinux/syslinux.cfg"; do
    [ -f "$cfg" ] || continue
    grep -q '^LABEL labdoo-rtk' "$cfg" && continue
    awk '
        /^LABEL / && !done {
            print "LABEL labdoo-rtk"
            print "    MENU LABEL Labdoo Remote Toolkit (load to RAM)"
            print "    KERNEL /antiX/vmlinuz"
            print "    APPEND quiet toram"
            print "    INITRD /antiX/initrd.gz"
            print ""
            done=1
        }
        /^timeout / { print "timeout 50"; next }
        /^default *$/ { print "default labdoo-rtk"; next }
        { print }
    ' "$cfg" > "$cfg.new" && mv "$cfg.new" "$cfg"
done

echo "== config slot /boot/labdoo-rtk/client.ini"
# Fixed-size file the server overwrites in place. toram copies the whole
# /boot directory to RAM, so it must live there.
mkdir -p "$ISO/boot/labdoo-rtk"
PYTHONPATH="$REPO/src" python3 -m labdoo_rtk.common.configslot "$ISO/boot/labdoo-rtk/client.ini" ${CLIENT_INI:+"$CLIENT_INI"}
[ -n "$CLIENT_INI" ] && echo "   filled from $CLIENT_INI"

echo "== write ISO"
rm -f "$OUT"
xorriso -indev "$SRC" -outdev "$OUT" -boot_image any replay \
    -update_r "$ISO" / -commit >/dev/null 2>&1
xorriso -indev "$OUT" -report_el_torito plain 2>/dev/null | grep -E "Boot record|El Torito img path"
(cd "$(dirname "$OUT")" && md5sum "$(basename "$OUT")" > "$(basename "$OUT").md5")
echo "built $OUT"
