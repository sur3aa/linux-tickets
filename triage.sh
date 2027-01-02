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
    --tls)  [[ "${2:-}" =~ ^.+:[0-9]+$ ]] || { echo "--tls needs host:port, such as example.com:443" >&2; exit 2; }
            TLS+=("$2"); shift 2 ;;
    --name) [ -n "${2:-}" ] || { echo "--name needs a name" >&2; exit 2; }
            LOOKUP=$2; shift 2 ;;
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
# Counts the space a file really takes, not the size it gives, and adds up everything one program holds.
deleted_on() {  # device number -> bytes, pid, how many files, and the biggest one's path
  local link pid blocks unit inode dev
  find /proc/[0-9]*/fd -maxdepth 1 -lname '/*(deleted)' 2>/dev/null | while read -r link; do
    read -r dev blocks unit inode < <(stat -L -c '%d %b %B %i' "$link" 2>/dev/null) || continue
    [ "$dev" = "$1" ] || continue
    pid=${link#/proc/}; pid=${pid%%/*}
    printf '%s\t%s\t%s\t%s\n' "$pid" "$inode" $((blocks * unit)) "$(readlink "$link")"
  done | sort -n | awk -F'\t' '
    !seen[$2]++ { sum[$1] += $3; n[$1]++; if ($3 >= big[$1]) { big[$1] = $3; path[$1] = $4 } }
    END { for (pid in sum) printf "%.0f %s %d %s\n", sum[pid], pid, n[pid], path[pid] }' | sort -rn
}

check_disks() {
  local used pct mount dev top bytes pid name count path biggest
  while read -r used pct mount; do
    full "${pct%\%}" || continue
    pct=${pct%\%}
    dev=$(stat -c %d "$mount") || continue
    top=$(deleted_on "$dev" | head -1)
    read -r bytes pid count path <<<"$top"
    if [ -n "$top" ] && [ "$bytes" -gt $((used * 1024 / 4)) ]; then
      name=$(cat "/proc/$pid/comm" 2>/dev/null)
      path=${path% (deleted)}
      [ "$count" = 1 ] || path="$count deleted files open, such as $path"
      problem deleted-file "$mount is $pct% full, and $(size "$bytes") of it is held by something already deleted" \
        "$name (process $pid) still has $path$([ "$count" = 1 ] && echo ' open')" \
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

# Crashes, starts again, and looks fine whenever you check. systemd only keeps count.
restarting() {
  systemctl show '*.service' -p Id -p ActiveState -p NRestarts -p ExecMainStartTimestampMonotonic |
    awk -F= -v now="$(cut -d. -f1 /proc/uptime)" '
      function look() {
        if (is["ActiveState"] == "active" && is["NRestarts"] >= 3 &&
            now - is["ExecMainStartTimestampMonotonic"] / 1000000 < 600) print is["Id"]
        split("", is)
      }
      { if ($0 == "") look(); else is[$1] = $2 }
      END { look() }'
}

# The run before this one, which is the one that failed.
last_run() {
  journalctl "UNIT=$1" -n 50 -r -o cat --output-fields=INVOCATION_ID --no-pager 2>/dev/null |
    grep . | grep -vxF "$2" | head -1
}

check_services() {
  local unit result run log line port holder file user state looping
  while read -r unit; do
    [ -n "$unit" ] || continue
    result=$(systemctl show -p Result --value "$unit")
    run=$(systemctl show -p InvocationID --value "$unit")
    state="isn't running ($result)"
    # Only the last run. An old out-of-memory kill isn't why it's failing now.
    looping=
    if [ "$(systemctl show -p ActiveState --value "$unit")" = active ]; then
      looping=1
      run=$(last_run "$unit" "$run")
      state="keeps failing and starting again, $(systemctl show -p NRestarts --value "$unit") times so far. It looks fine in between"
    fi
    log=$(journalctl "_SYSTEMD_INVOCATION_ID=$run" + "INVOCATION_ID=$run" -n 60 --no-pager -o cat 2>/dev/null)
    # Some programs stop and start on purpose. Only a run that failed counts.
    [ -z "$looping" ] || grep -q 'Failed with result' <<<"$log" || continue

    if [ "$result" = oom-kill ] || grep -q 'oom-kill' <<<"$log"; then
      problem out-of-memory "$unit was killed for using too much memory" \
        "its limit is $(memory_limit "$unit")" \
        "See if its use climbs slowly (a leak) or jumps (one big request) before raising the limit"
    elif line=$(grep -i 'address already in use' <<<"$log" | tail -1) && [ -n "$line" ]; then
      port=$(port_in "$line")
      holder=$(ss -Hltnp "sport = :${port:-0}" 2>/dev/null | grep -oE '"[^"]+",pid=[0-9]+' | head -1 | tr -d '"')
      problem port-taken "$unit can't start, because something else has port ${port:-it needs}" \
        "${holder:-the other program has gone since}" \
        "Find out what that program is before stopping it. It may be an old copy of the same service"
    elif line=$(grep -i 'permission denied' <<<"$log" | tail -1) && [ -n "$line" ]; then
      user=$(run_as "$unit")
      file=$(grep -oE "/[^'\": ]+" <<<"$line" | tail -1)
      port=$(port_in "$line")
      if [ -z "$file" ] && [ -n "$port" ] && [ "$port" -lt 1024 ]; then
        problem no-permission "$unit isn't allowed to open port $port" "$line | runs as $user" \
          "Ports under 1024 need a right of their own. Add AmbientCapabilities=CAP_NET_BIND_SERVICE to the unit, not User=root"
      else
        [ -z "$file" ] || file=$(blocked_at "$user" "$file")
        problem no-permission "$unit can't read or write something it needs" \
          "$line${file:+ | $file is $(stat -c '%A, owned by %U:%G' "$file" 2>/dev/null)} | runs as $user" \
          "Give that one user access to that one place. Not chmod 777, and not running it as root"
      fi
    else
      line=$(grep -iE 'error|fail|invalid|cannot|no such|not exist|not found|refused|unable' <<<"$log" |
        grep -vE '^Failed to |^Dependency failed|: (Failed with result|(Main|Mount|Control) process exited|Scheduled restart)|dmesg' | tail -1)
      problem service-failed "$unit $state" "${line:-nothing useful in its log}" \
        "Read the log from before the first failure: journalctl -u $unit -b"
    fi
  done < <({ systemctl list-units --state=failed --plain --no-legend | awk '{print $1}'
             # Still trying, over and over. It never shows as failed.
             systemctl list-units --type=service --state=activating --plain --no-legend | awk '{print $1}' |
               while read -r u; do [ "$(systemctl show -p SubState --value "$u")" = auto-restart ] && echo "$u"; done
             restarting
           } | sort -u)
}

memory_limit() {
  local max; max=$(systemctl show -p MemoryMax --value "$1")
  if [ "$max" = infinity ]; then echo "not set, so the whole server ran short"; else size "$max"; fi
}
# Takes the time out first, or the minutes in 10:15:32 look like a port.
port_in() {
  sed -E 's/[0-9]{2}:[0-9]{2}:[0-9]{2}//g' <<<"$1" | grep -oiE '(:|port )[0-9]{2,5}' | grep -oE '[0-9]+' | head -1
}
# A file can be open to everyone inside a folder that isn't. Finds the first folder this user can't pass.
blocked_at() {  # user, file -> the folder, or the file itself
  local folder='' rest=${2#/}
  if runuser -u "$1" -- true 2>/dev/null; then
    while [[ $rest == */* ]]; do
      folder+=/${rest%%/*}; rest=${rest#*/}
      runuser -u "$1" -- test -x "$folder" || { echo "$folder"; return; }
    done
  fi
  echo "$2"
}
run_as() { local u; u=$(systemctl show -p User --value "$1"); echo "${u:-root}"; }

# --- Network ----------------------------------------------------------------------------------

# On Ubuntu resolv.conf only names a helper on the server itself. The helper knows the real ones.
dns_servers() {
  local all; all=$(awk '/^nameserver/{print $2}' /etc/resolv.conf)
  if [ "$all" = 127.0.0.53 ]; then all=$(resolvectl dns 2>/dev/null | sed 's/^[^:]*://' | tr ' ' '\n' | grep . | sort -u); fi
  paste -sd' ' <<<"${all:-none}"
}
# "Connection refused" is an answer too: the machine is there.
reaches() {
  local said
  said=$(timeout 5 bash -c "</dev/tcp/$1/$2" 2>&1) || [[ $said == *refused* ]]
}

check_names() {
  local servers server works
  timeout 8 getent hosts "$LOOKUP" >/dev/null && return
  servers=$(dns_servers)
  # Is it the phone book or the phone line? This address needs no name.
  works=
  if reaches 1.1.1.1 443; then works=1; fi
  # Not every server may reach the internet. Then ask if its DNS servers are there at all.
  for server in $servers; do
    [ -z "$works" ] || break
    [[ $server == 127.* || $server == none ]] || ! reaches "$server" 53 || works=1
  done
  if [ -n "$works" ]; then
    problem dns "names can't be looked up, but the network works" \
      "$LOOKUP has no answer from $servers" \
      "Ask that server directly (dig @address $LOOKUP), then see what last changed /etc/resolv.conf"
  else
    problem no-network "neither names nor addresses can be reached" \
      "default route: $(ip route show default | head -1 | grep . || echo none)" \
      "Check the cable or virtual network first, then the route, then the firewall"
  fi
}

check_certificates() {
  local where cert end host kind
  for where in ${TLS[@]+"${TLS[@]}"}; do
    command -v openssl >/dev/null || { not_checked "the certificate on $where, because openssl isn't installed"; continue; }
    host=${where%:*}; host=${host#[}; host=${host%]}
    kind=-checkhost; [[ $host =~ ^[0-9.]+$|: ]] && kind=-checkip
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
    elif grep -q 'does NOT match' <<<"$(openssl x509 -noout "$kind" "$host" <<<"$cert")"; then
      problem certificate-name "the certificate on $where is for another name" \
        "it's for $(openssl x509 -noout -subject -ext subjectAltName <<<"$cert" 2>/dev/null | grep -oE '(CN ?= ?|DNS:|IP Address:)[^,]+' | sed -E 's/^(CN ?= ?|DNS:|IP Address:)//' | sort -u | paste -sd' ')" \
        "See which site the server sends by default. Then get a certificate that lists $host"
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
