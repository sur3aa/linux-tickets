# Linux tickets

[![tests](https://github.com/sur3aa/linux-tickets/actions/workflows/tests.yml/badge.svg)](https://github.com/sur3aa/linux-tickets/actions/workflows/tests.yml)

`triage.sh` finds the cause of eleven common Linux server faults, from a full disk to an expired certificate. For each one it prints the evidence and the next step. It only reads, so it's safe to run on a live server before you know what's wrong.

![The disk is full but no file explains it. The script finds the deleted file a program still has open](img/deleted-file.png)

## Does it work?

Every push breaks two real Ubuntu servers, 22.04 and 24.04, in the eleven ways below. The script has to name the right cause, give the right evidence, name nothing else, and go quiet again after the repair. Fifteen more drills cover the awkward cases, such as no network, no sudo, and a log deleted in twelve small pieces.

Then it turns round: 27 faults go into the script itself, one at a time, and a drill has to complain about each.

| Broken on purpose | What people usually say |
| --- | --- |
| [A disk full of logs](docs/runbook.md#disk-full) | "It won't save" |
| [A disk full of a file that isn't there](docs/runbook.md#deleted-file) | "I deleted the log and it's still full" |
| [A disk with space, but no room for more files](docs/runbook.md#too-many-files) | "It says no space, but there's plenty" |
| [A port something else is using](docs/runbook.md#port-taken) | "It won't start after the update" |
| [A file the service can't read](docs/runbook.md#no-permission) | "It works when I run it myself" |
| [A service killed for using too much memory](docs/runbook.md#out-of-memory) | "It just disappears" |
| [A service that restarts for ever](docs/runbook.md#service-failed) | "It was running when I checked" |
| [Names that don't look up](docs/runbook.md#dns) | "The internet is down" |
| [A certificate that has ended](docs/runbook.md#certificate-expired) | "The site isn't safe" |
| [A certificate for another site](docs/runbook.md#certificate-name) | "It works on the old address" |
| [A certificate that ends this week](docs/runbook.md#certificate-soon) | Nothing yet |

It found something I hadn't planned, too. GitHub's servers start with a broken `/mnt` mount, and the script reported it before I'd broken anything.

## Use it

```console
$ curl -O https://raw.githubusercontent.com/sur3aa/linux-tickets/main/triage.sh
$ less triage.sh        # read it before you run it with sudo
$ sudo bash triage.sh --tls shop.example.com:443
```

It needs bash, systemd and the usual tools (`ss`, `journalctl`, `openssl`). It leaves with 0 when it found nothing, 1 when it found something, and 2 when it couldn't look properly. Without sudo it can't see everything, and it says so instead of calling the server healthy.

To run the drills, use a server you can throw away:

```console
$ sudo python3 drills/drill.py            # all of them, about two minutes
$ sudo python3 drills/drill.py dns        # just one
```

## What it doesn't do

- It doesn't repair anything. The next step is for a person to take.
- It can't see slow databases, bad code or a broken switch. "Nothing found" means none of these.
- For a certificate it checks the dates and the name, not who signed it.
- A network drive that has stopped answering can make it hang, because `df` hangs too.
- It's tested on Ubuntu only. Other systemd Linux should be close, but I haven't tried them.
- The full disks in the drills are small ones made for the test, not the server's main disk.

[Design notes](docs/design.md) explain how each cause is told apart from the one it looks like.

## Licence

MIT
