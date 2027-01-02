# Design notes

## Telling lookalikes apart

Most of these causes share a message with another one. That's where time goes on a real ticket, so that's what the script works on.

| They look the same | What separates them |
| --- | --- |
| Full disk, and a deleted file still open | Every open file is in `/proc`. If a deleted one holds more than a quarter of what's used, it's named as the cause |
| Full disk, and out of files | `df -i`. Both give "No space left on device" |
| DNS down, and network down | Connect to an address that needs no name. If that works, it's DNS |
| Killed for memory, and crashed | systemd records `oom-kill` as the result |
| Starting, and failing for ever | The unit's sub-state is `auto-restart` |
| Running, and crashing every minute | systemd's restart count, a start in the last ten minutes, and a last run that failed |
| A closed file, and an open file in a closed folder | Try each folder on the way as the service's own user |
| A file you can't read, and a port you can't open | "Permission denied" with a port under 1024 and no path |

## Mistakes the drills caught

**Blaming the wrong run.** The script first read all of a service's log since the server started. A service killed for memory in the morning and broken by a bad setting in the afternoon was reported as out of memory. Now it reads only the latest run, by systemd's invocation ID.

**Useless evidence.** For a failed mount, it quoted "dmesg may have more information" instead of the line above it, which said the disk didn't exist.

**A drill that didn't fill the disk.** One drill stopped at 94%, under the 95% limit, and the script rightly said nothing. The script was fine. The test was wrong.

**The right name with the wrong evidence.** The drills used to check only which problem was named. Once they read the evidence too, two faults came out:

- For `10:15:32 can't open port 8095`, the script took the 15 for the port. It then said the other program had gone, while it was still running.
- A program called `web shop` was reported as `web`, with the rest of its name stuck to the file's path.

**A drill that let the script get lucky.** The crash loop drill kept looking for 20 seconds. By then even a broken script had caught the service between two runs. Now it looks once.

## What version 1.0.1 got wrong

I went looking for servers it would call healthy, or blame on the wrong thing. Ten of the eleven new drills failed on version 1.0.1.

- **A crash loop looked fine.** A service that runs for four seconds, dies and comes back is "running" nearly every time you look. The script only saw the ones it caught between two runs.
- **A worker that stops on purpose isn't a crash loop.** Queue workers often exit and start again to free memory. So the last run has to have failed, not only ended.
- **It named the wrong DNS server.** Ubuntu's `resolv.conf` says `127.0.0.53`, which is a helper on the server itself. That's no use in a ticket. Now it names the servers the helper asks.
- **No internet was read as no network.** Some servers aren't allowed out. If their own DNS server can be reached, the network works and DNS doesn't.
- **Size isn't space.** A file can say 500 MB and take nothing, and twelve small deleted logs can fill a disk together. It now adds up the blocks each program really holds.
- **A certificate for another site passed,** as long as its dates were good.
- **A forgotten `:443` was reported as a missing certificate.** So was a server without `openssl`.

## Proving the drills

A test that can't fail is decoration. So `drills/break_it.py` puts 27 faults into a copy of the script, one at a time: DNS blamed on the network, killed for memory read as a crash, a clean exit code after a problem. The drill for each has to say it's wrong, or the whole workflow fails.

Before breaking anything, the drills check that the script finds nothing wrong. Otherwise an old fault could pass for the new one.

## Only reading

The script never changes the server. The closest it gets is one name to look up and, if that fails, a connection to `1.1.1.1` and to its own DNS servers. On a server that isn't allowed to reach the internet, use `--name` with a name from your own network.

## Left out on purpose

- **High load.** A high number alone isn't a fault, and a script that reports it teaches people to ignore the script.
- **SSH keys.** If SSH is broken, you aren't running this.
- **Repairs.** Deleting files or restarting services should be someone's decision.
