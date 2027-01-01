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

## Mistakes the drills caught

**Blaming the wrong run.** The script first read all of a service's log since the server started. A service killed for memory in the morning and broken by a bad setting in the afternoon was reported as out of memory. Now it reads only the latest run, by systemd's invocation ID.

**Useless evidence.** For a failed mount, it quoted "dmesg may have more information" instead of the line above it, which said the disk didn't exist.

**A drill that didn't fill the disk.** One drill stopped at 94%, under the 95% limit, and the script rightly said nothing. The script was fine. The test was wrong.

**The right name with the wrong evidence.** The drills used to check only which problem was named. Once they read the evidence too, two faults came out:

- For `10:15:32 can't open port 8095`, the script took the 15 for the port. It then said the other program had gone, while it was still running.
- A program called `web shop` was reported as `web`, with the rest of its name stuck to the file's path.

## Proving the drills

A test that can't fail is decoration. So `drills/break_it.py` puts 16 faults into a copy of the script, one at a time: DNS blamed on the network, killed for memory read as a crash, a clean exit code after a problem. The drill for each has to say it's wrong, or the whole workflow fails.

Before breaking anything, the drills check that the script finds nothing wrong. Otherwise an old fault could pass for the new one.

## Only reading

The script never changes the server. The closest it gets is two lookups: one name, and one connection to `1.1.1.1` if the name fails. On a server that isn't allowed to reach the internet, use `--name` with a name from your own network.

## Left out on purpose

- **High load.** A high number alone isn't a fault, and a script that reports it teaches people to ignore the script.
- **SSH keys.** If SSH is broken, you aren't running this.
- **Repairs.** Deleting files or restarting services should be someone's decision.
