#!/bin/bash
# Looks at a Linux server and says what's wrong, with the evidence and a next step.
# It only reads. Run it with sudo, or it can't see other people's processes and logs.
#
#   sudo ./triage.sh [--tls host:port]... [--name a-name-to-look-up]
#
# Leaves with 0 when it found nothing, 1 when it found something, 2 when it couldn't look properly.
set -uo pipefail
export LC_ALL=C

FULL=95          # percent
CERT_DAYS=14
LOOKUP=github.com
TLS=()
found=0
blind=0

while [ $# -gt 0 ]; do
  case "$1" in
    --tls)  TLS+=("${2:?--tls needs host:port}"); shift 2 ;;
    --name) LOOKUP="${2:?--name needs a name}"; shift 2 ;;
    *) sed -n '2,7s/^# \{0,1\}//p' "$0"; exit 2 ;;
  esac
done

problem() {  # code, what, evidence, next step
  found=1
  printf '\nPROBLEM %s\n  what:     %s\n  evidence: %s\n  next:     %s\n' "$1" "$2" "$3" "$4"
}
not_checked() { blind=1; printf '\nNOT CHECKED %s\n' "$1"; }
# Some filesystems answer "-" instead of a number.
full() { [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge "$FULL" ]; }
size() { numfmt --to=iec "$1"; }

# --- Disks -------------------------------------------------------------------------------------

# A deleted file keeps its space until the last program using it lets go. du can't see it.
deleted_on() {  # device number -> bytes, pid, name and path with tabs between, biggest first
  local link pid bytes dev
  find /proc/[0-9]*/fd -maxdepth 1 -lname '/*(deleted)' 2>/dev/null | while read -r link; do
    read -r dev bytes < <(stat -L -c '%d %s' "$link" 2>/dev/null) || continue
    [ "$dev" = "$1" ] || continue
    pid=${link#/proc/}; pid=${pid%%/*}
    printf '%s\t%s\t%s\t%s\n' "$bytes" "$pid" "$(cat "/proc/$pid/comm" 2>/dev/null)" "$(readlink "$link")"
  done | sort -rn
}

check_disks() {
  local used pct mount dev top bytes pid name path biggest
  while read -r used pct mount; do
    full "${pct%\%}" || continue
    pct=${pct%\%}
    dev=$(stat -c %d "$mount") || continue
    top=$(deleted_on "$dev" | head -1)
    IFS=$'\t' read -r bytes pid name path <<<"$top"
    if [ -n "$top" ] && [ "$bytes" -gt $((used * 1024 / 4)) ]; then
      problem deleted-file "$mount is $pct% full, and a deleted file is holding $(size "$bytes") of it" \
        "$name (process $pid) still has ${path% (deleted)} open" \
        "Restart $name to give the space back. Then find out who deletes its files without telling it"
    else
      biggest=$(find "$mount" -xdev -type f -printf '%s %p\n' 2>/dev/null | sort -rn | head -3 |
        while read -r bytes path; do printf '%s %s; ' "$(size "$bytes")" "$path"; done)
      problem disk-full "$mount is $pct% full" "${biggest:-no large files found}" \
        "Check what wrote these before deleting anything. If it's a log, fix its rotation too"
    fi
  done < <(df -k -x squashfs -x overlay -x devtmpfs -x efivarfs -x iso9660 --output=used,pcent,target | tail -n +2)
}

# "No space left on device" with plenty of space: the disk has run out of file entries.
check_inodes() {
  local pct mount where
  while read -r pct mount; do
    full "${pct%\%}" || continue
    pct=${pct%\%}
    where=$(find "$mount" -xdev -type f -printf '%h\n' 2>/dev/null | sort | uniq -c | sort -rn | head -1)
    problem too-many-files "$mount has used $pct% of the files it can hold, whatever the space left" \
      "most are here: $(echo "$where" | sed 's/^ *//; s/ / files in /')" \
      "Find what creates them, such as sessions or a mail queue, and clear the old ones in batches"
  done < <(df -x squashfs -x overlay -x devtmpfs -x efivarfs -x iso9660 --output=ipcent,target | tail -n +2)
}

# --- Services ----------------------------------------------------------------------------------

check_services() {
  local unit result run log line port holder file
  while read -r unit; do
    [ -n "$unit" ] || continue
    result=$(systemctl show -p Result --value "$unit")
    run=$(systemctl show -p InvocationID --value "$unit")
    # Only the last run. An old out-of-memory kill isn't why it's failing now.
    log=$(journalctl "_SYSTEMD_INVOCATION_ID=$run" + "INVOCATION_ID=$run" -n 60 --no-pager -o cat 2>/dev/null)

    if [ "$result" = oom-kill ] || grep -q 'oom-kill' <<<"$log"; then
      problem out-of-memory "$unit was killed for using too much memory" \
        "its limit is $(memory_limit "$unit")" \
        "See if its use climbs slowly (a leak) or jumps (one big request) before raising the limit"
    elif line=$(grep -i 'address already in use' <<<"$log" | tail -1) && [ -n "$line" ]; then
      # Take the time out first, or the minutes in 10:15:32 look like a port.
      port=$(sed -E 's/[0-9]{2}:[0-9]{2}:[0-9]{2}//g' <<<"$line" | grep -oiE '(:|port )[0-9]{2,5}' | grep -oE '[0-9]+' | head -1)
      holder=$(ss -Hltnp "sport = :${port:-0}" 2>/dev/null | grep -oE '"[^"]+",pid=[0-9]+' | head -1 | tr -d '"')
      problem port-taken "$unit can't start, because something else has port ${port:-it needs}" \
        "${holder:-the other program has gone since}" \
        "Find out what that program is before stopping it. It may be an old copy of the same service"
    elif line=$(grep -i 'permission denied' <<<"$log" | tail -1) && [ -n "$line" ]; then
      file=$(grep -oE "/[^'\": ]+" <<<"$line" | tail -1)
      problem no-permission "$unit can't read or write something it needs" \
        "$line${file:+ | $(stat -c '%A, owned by %U:%G' "$file" 2>/dev/null)} | runs as $(run_as "$unit")" \
        "Give that one user access to that one file. Not chmod 777, and not running it as root"
    else
      line=$(grep -iE 'error|fail|invalid|cannot|no such|not exist|not found|refused|unable' <<<"$log" |
        grep -vE '^Failed to |^Dependency failed|: (Failed with result|(Main|Mount|Control) process exited|Scheduled restart)|dmesg' | tail -1)
      problem service-failed "$unit isn't running ($result)" "${line:-nothing useful in its log}" \
        "Read the log from before the first failure: journalctl -u $unit -b"
    fi
  done < <({ systemctl list-units --state=failed --plain --no-legend | awk '{print $1}'
             # Still trying, over and over. It never shows as failed.
             systemctl list-units --type=service --state=activating --plain --no-legend | awk '{print $1}' |
               while read -r u; do [ "$(systemctl show -p SubState --value "$u")" = auto-restart ] && echo "$u"; done
           } | sort -u)
}

memory_limit() {
  local max; max=$(systemctl show -p MemoryMax --value "$1")
  if [ "$max" = infinity ]; then echo "not set, so the whole server ran short"; else size "$max"; fi
}
run_as() { local u; u=$(systemctl show -p User --value "$1"); echo "${u:-root}"; }

# --- Network ----------------------------------------------------------------------------------

check_names() {
  timeout 8 getent hosts "$LOOKUP" >/dev/null && return
  # Is it the phone book or the phone line? This address needs no name.
  if timeout 5 bash -c '</dev/tcp/1.1.1.1/443' 2>/dev/null; then
    problem dns "names can't be looked up, but the network works" \
      "$LOOKUP has no answer from $(awk '/^nameserver/{print $2}' /etc/resolv.conf | paste -sd' ')" \
      "Ask that server directly (dig @address $LOOKUP), then see what last changed /etc/resolv.conf"
  else
    problem no-network "neither names nor addresses can be reached" \
      "default route: $(ip route show default | head -1 | grep . || echo none)" \
      "Check the cable or virtual network first, then the route, then the firewall"
  fi
}

check_certificates() {
  local where cert end
  for where in ${TLS[@]+"${TLS[@]}"}; do
    cert=$(timeout 8 openssl s_client -connect "$where" -servername "${where%:*}" </dev/null 2>/dev/null |
      openssl x509 2>/dev/null)
    if [ -z "$cert" ]; then
      problem no-certificate "$where didn't offer a certificate" "no TLS answer" "Check the service is up and the port is right"
      continue
    fi
    end=$(openssl x509 -noout -enddate <<<"$cert" | cut -d= -f2)
    if ! openssl x509 -noout -checkend 0 <<<"$cert" >/dev/null; then
      problem certificate-expired "the certificate on $where has run out" "it ended $end" \
        "Renew it, reload the service, and check the clock. Then find out why the renewal didn't run"
    elif ! openssl x509 -noout -checkend $((CERT_DAYS * 86400)) <<<"$cert" >/dev/null; then
      problem certificate-soon "the certificate on $where ends within $CERT_DAYS days" "it ends $end" \
        "Renew it now, while nobody is waiting"
    fi
  done
}

printf 'Checked %s at %s. Up since %s.\n' "$(hostname)" "$(date '+%Y-%m-%d %H:%M %Z')" "$(uptime -s)"
[ "$(id -u)" = 0 ] || not_checked "other users' open files and some logs. Run it with sudo"
check_disks
check_inodes
if [ -d /run/systemd/system ]; then check_services; else not_checked "services, because this machine doesn't use systemd"; fi
check_names
check_certificates

[ "$found" = 1 ] && exit 1
[ "$blind" = 1 ] && exit 2
printf '\nNothing found. If someone still has a problem, it is somewhere this script does not look.\n'
