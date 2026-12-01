#!/bin/bash
# Xtream TV update safety net.                                                                  GUARD_VERSION=1
#
# run-kiosk.sh calls this before EVERY start of the app. It lives outside the app folder on purpose, so an update
# can never replace or break it. It never fails and never delays the start: every path ends in "exit 0".
#
# How it works: after an in-app update the app writes <data>/update-pending. Every start while that file exists is
# counted, and the app deletes the file once it has run fine for a minute. If the app dies (or freezes) over and
# over before that, the previous version (kept in <data>/backup) is put back automatically, and the app tells you
# about it on the next start.
#
# Paths can be overridden for testing: XTV_APP_DIR, XTV_DATA_DIR, XTV_MAX_TRIES, XTV_HANG_SECS.

APP="${XTV_APP_DIR:-/opt/xtream-tv/app}"
DATA="${XTV_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/xtreamtv}"
MARK="$DATA/update-pending"
BACKUP="$DATA/backup"
NOTE="$DATA/update-rolled-back"
MAX_TRIES="${XTV_MAX_TRIES:-3}"
HANG_SECS="${XTV_HANG_SECS:-300}"

say() { echo "[xtreamtv-guard] $*"; }

[ -f "$MARK" ] || exit 0          # no update on probation: nothing to do (the normal case, takes a millisecond)

get() { sed -n "s/^$1=//p" "$MARK" 2>/dev/null | head -n 1; }
tries="$(get tries)"
case "$tries" in ''|*[!0-9]*) tries=0 ;; esac
tries=$((tries + 1))

set_tries() {   # keep the other lines of the marker, replace the counter (written atomically)
  local tmp="$MARK.tmp.$$"
  { grep -v '^tries=' "$MARK" 2>/dev/null; echo "tries=$1"; } > "$tmp" 2>/dev/null && mv -f "$tmp" "$MARK" 2>/dev/null \
    || rm -f "$tmp" 2>/dev/null
}

if [ "$tries" -le "$MAX_TRIES" ]; then
  set_tries "$tries"
  say "checking the new version ($(get to_label)): start $tries of $MAX_TRIES allowed"
  # If the app freezes without crashing, nothing would ever restart it: restart it ourselves when it still has
  # not confirmed it is healthy after HANG_SECS. (This runs inside the service, so stopping the service ends it.)
  APP_PID="$PPID"
  ( sleep "$HANG_SECS"
    if [ -f "$MARK" ] && tr '\0' ' ' < "/proc/$APP_PID/cmdline" 2>/dev/null | grep -q 'main.py'; then
      echo "the app did not confirm it was healthy within ${HANG_SECS}s - restarting it" | logger -t xtreamtv-guard 2>/dev/null
      kill -TERM "$APP_PID" 2>/dev/null; sleep 8; kill -KILL "$APP_PID" 2>/dev/null
    fi ) </dev/null >/dev/null 2>&1 &
  disown 2>/dev/null
  exit 0
fi

# Too many starts without the app ever confirming it was healthy: put the previous version back.
say "the updated version ($(get to_label)) did not start properly $MAX_TRIES times - restoring the previous version ($(get from_label))"
restored=no
if [ -f "$BACKUP/main.py" ] && [ -d "$APP" ]; then
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete --exclude=__pycache__ --exclude=.ref --exclude=.venv --exclude=venv --exclude=.git \
          "$BACKUP"/ "$APP"/
    rc=$?
  else
    find "$APP" -mindepth 1 -maxdepth 1 ! -name .venv ! -name venv ! -name .git ! -name __pycache__ -exec rm -rf {} + 2>/dev/null
    cp -a "$BACKUP"/. "$APP"/ && rm -f "$APP/.ref"
    rc=$?
  fi
  if [ "$rc" -eq 0 ] && [ -f "$APP/main.py" ]; then
    restored=yes
    { cat "$MARK"; echo "reason=did not start $MAX_TRIES times"; } > "$NOTE" 2>/dev/null
    say "previous version restored"
  else
    say "could not restore the previous version (error $rc) - will try again at the next start"
  fi
else
  say "there is no previous version to go back to"
  restored=none
fi
[ "$restored" = no ] || rm -f "$MARK" 2>/dev/null   # keep the marker only if the restore failed, so it is retried
exit 0
