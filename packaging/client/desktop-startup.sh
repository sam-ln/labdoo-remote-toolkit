#!/bin/sh
# Add the log window to the antiX desktop session startup files below ROOT
# (default /). Used by install.sh and the Labtix ISO build.
ROOT=${1:-}
LINE="labdoo-rtk-log &"
for f in "$ROOT"/etc/desktop-session/startup \
         "$ROOT"/etc/skel/.desktop-session/startup \
         "$ROOT"/usr/local/share/live-files/files/etc/desktop-session/startup \
         "$ROOT"/home/*/.desktop-session/startup; do
    [ -f "$f" ] || continue
    grep -qF "$LINE" "$f" && continue
    printf '\n# Labdoo Remote Toolkit: window with the client log\n%s\n' "$LINE" >> "$f"
    echo "   log window added to ${f#$ROOT}"
done
