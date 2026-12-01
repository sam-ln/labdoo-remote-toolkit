#!/bin/sh
# Install the Labdoo Remote Toolkit Client on an antiX stick.
# Run as root from the extracted release folder:  sudo ./install.sh
#
# On a live stick, run this with root persistence enabled (or remaster
# afterwards), otherwise the installation is gone after the next boot.

set -e

NAME=labdoo-rtk-client
PREFIX=/opt/$NAME
CONF_DIR=/etc/labdoo-rtk
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$(id -u)" != "0" ]; then
    echo "run as root" >&2
    exit 1
fi

echo "Installing packages used by the checks"
PKGS="smartmontools dmidecode pciutils usbutils iw wireless-tools rfkill bluez nvme-cli util-linux wpasupplicant isc-dhcp-client"
if command -v apt-get >/dev/null 2>&1; then
    apt-get update || true
    for p in $PKGS; do
        apt-get install -y --no-install-recommends "$p" || echo "warning: could not install $p"
    done
fi

echo "Copying files to $PREFIX"
mkdir -p "$PREFIX" "$CONF_DIR"
install -m 0755 "$HERE/$NAME" "$PREFIX/$NAME"
if [ ! -f "$CONF_DIR/labdoo-client.ini" ]; then
    install -m 0600 "$HERE/labdoo-client.ini" "$CONF_DIR/labdoo-client.ini"
    echo "Edit $CONF_DIR/labdoo-client.ini (Wi-Fi, server, token)"
else
    echo "Keeping existing $CONF_DIR/labdoo-client.ini"
fi

# Wrapper that restarts the client if it ever exits
cat > "$PREFIX/run.sh" <<EOF
#!/bin/sh
while true; do
    $PREFIX/$NAME -c $CONF_DIR/labdoo-client.ini
    sleep 5
done
EOF
chmod 0755 "$PREFIX/run.sh"

if [ -d /etc/runit/runsvdir ]; then
    # runit flavour of antiX
    mkdir -p /etc/sv/$NAME
    cat > /etc/sv/$NAME/run <<EOF
#!/bin/sh
exec $PREFIX/$NAME -c $CONF_DIR/labdoo-client.ini 2>&1
EOF
    chmod 0755 /etc/sv/$NAME/run
    for d in /etc/runit/runsvdir/default /etc/service; do
        if [ -d "$d" ]; then
            ln -sfn /etc/sv/$NAME "$d/$NAME"
            echo "runit service linked in $d"
            break
        fi
    done
    START="sv start $NAME"
else
    # sysvinit (antiX default)
    install -m 0755 "$HERE/$NAME.init" /etc/init.d/$NAME
    update-rc.d $NAME defaults
    echo "sysvinit service installed"
    START="/etc/init.d/$NAME start"
fi

echo "Done. The client starts on the next boot, or now with:"
echo "  $START"
