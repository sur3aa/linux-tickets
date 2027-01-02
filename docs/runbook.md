# Runbook

One section for each code `triage.sh` can print.

## disk-full

**Check:** `sudo du -xh / | sort -h | tail -20`. Find out which program writes the biggest files.

**Fix:** For a log, rotate it with `logrotate` instead of deleting it. For the systemd journal, `sudo journalctl --vacuum-size=500M`.

**Then:** Ask why nobody knew. A full disk takes days to happen and seconds to hurt.

## deleted-file

`df` says full, `du` can't find it. A program still has a deleted file open, so the space isn't free yet.

**Check:** `sudo lsof +L1` lists files with no name left.

**Fix:** Restart the program the script named. If you can't restart it now, `sudo truncate -s 0 /proc/PID/fd/N` empties the file while it stays open. Be sure it's a log first.

**Then:** Whoever deletes the log must tell the program. In `logrotate`, that's `postrotate` or `copytruncate`.

## too-many-files

"No space left on device" while `df -h` shows space. Look at `df -i`: a disk also has a limit on how many files it can hold.

**Fix:** Clear old files in batches with `find DIR -type f -mtime +7 -delete`. Run it without `-delete` first and read the list. `rm *` fails with "argument list too long".

**Then:** Find what creates them. Session files and stuck mail are the usual ones.

## port-taken

**Check:** `sudo ss -ltnp 'sport = :80'`, then `systemctl status PID` to see which service owns it.

**Fix:** If it's an old copy of the same service, stop that one. If it's something else, one of them needs another port.

## no-permission

It works by hand because you aren't the user the service runs as.

**Check:** `sudo -u USER cat FILE`, and `namei -l FILE` for every folder on the way. A folder can block a file that looks fine.

The script names the first folder that user can't get through, if it's a folder and not the file.

**Fix:** Give that user that file: `sudo chgrp GROUP FILE && sudo chmod 640 FILE`. Never `chmod 777`.

**A port under 1024** needs a right of its own. Run `sudo systemctl edit UNIT` and add `AmbientCapabilities=CAP_NET_BIND_SERVICE` under `[Service]`. Don't run the whole service as root for it.

If the permissions look right, check AppArmor or SELinux: `sudo journalctl -k | grep -i denied`.

## out-of-memory

**Check:** `systemctl show UNIT -p MemoryMax,MemoryPeak` and the kernel's own note, `sudo journalctl -k | grep -i oom`.

**Fix:** If the limit is simply too low, raise it. If memory climbs all day and drops at each restart, that's a leak. Give the developers the graph, and agree on a restart time until it's fixed.

## service-failed

The script couldn't match the log to a cause above, or the service keeps restarting. systemd calls that "activating", not "failed", so it's easy to miss. If it runs for a while before it dies, systemd even calls it "active". `systemctl show UNIT -p NRestarts` has the count.

**Check:** `journalctl -u UNIT -b`. Read from the first failure. The last line is often only a result of it.

**Then:** What changed just before? `grep " install \| upgrade " /var/log/dpkg.log | tail`.

## dns

Names fail but addresses work, so the network is fine.

**Check:** `resolvectl status`, then ask the server directly: `dig @SERVER example.com`. If another server answers, the problem is that one.

**Then:** See who wrote `/etc/resolv.conf`. A VPN client or DHCP may write it again after you fix it.

## no-network

**Check,** in this order: `ip link`, `ip addr`, `ip route`, then the firewall. In the cloud, check the security group and route table as well.

## certificate-expired

**Check:** `echo | openssl s_client -connect HOST:443 -servername HOST | openssl x509 -noout -dates`. Check `timedatectl` too, because a wrong clock gives the same error.

**Fix:** Renew it, then **reload the service**. A new certificate on disk does nothing until the service reads it.

**Then:** Look at why the renewal didn't run: `systemctl list-timers | grep -i cert`.

## certificate-name

The certificate is good, but for another site. Browsers say `ERR_CERT_COMMON_NAME_INVALID`.

**Check:** the names in the evidence. If they belong to another site on the same server, the server didn't find a match for this name and sent its default.

**Fix:** In nginx or Apache, check `server_name` or `ServerName` for the site. If the name is really missing from the certificate, get a new one that lists it.

## certificate-soon

The same, with time to do it properly.

## no-certificate

Nothing answered with TLS. Check the port, and that the service is up.
