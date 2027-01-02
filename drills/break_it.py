"""Do the drills notice when triage.sh is wrong?

Puts one fault at a time into a copy of triage.sh and runs the drill that should complain.
Like drill.py, only run it on a machine you can throw away.
"""
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
CODE = (HERE.parent / "triage.sh").read_text()
COPY = pathlib.Path("/run/triage-broken.sh")

# What goes wrong, the right code, the wrong code, and the drill that should notice
FAULTS = [
    ("full disks aren't looked at", "\ncheck_disks\n", "\n", "disk-full"),
    ("a deleted file is never big enough to matter", "used * 1024 / 4", "used * 1024 * 4", "deleted-file"),
    ("each deleted file is judged alone", "sum[$1] += $3", "sum[$1] = $3", "deleted-file, in twelve small pieces"),
    ("a deleted file counts as big as it says it is", "'%d %b %B %i'", "'%d %s 1 %i'",
     "disk-full, next to a deleted file that only looks big"),
    ("a disk out of file entries isn't looked at", "\ncheck_inodes\n", "\n", "too-many-files"),
    ("the time in a log line is read as a port", "s/[0-9]{2}:[0-9]{2}:[0-9]{2}//g", "s/none//", "port-taken, with the time in the log"),
    ("it doesn't say who has the port", "ss -Hltnp", "ss -Hltn", "port-taken"),
    ("it gives the wrong user for a service", "user=$(run_as \"$unit\")", "user=root", "no-permission"),
    ("it blames the file when the folder is closed", '{ echo "$folder"; return; }', "true", "no-permission, because of the folder"),
    ("a low port is treated like a file", '"$port" -lt 1024', '"$port" -lt 1', "no-permission, for a port under 1024"),
    ("killed for memory looks like any crash", """"$result" = oom-kill ] || grep -q 'oom-kill' <<<"$log\"""", "1 = 2 ]", "out-of-memory"),
    ("a service that restarts for ever is missed", "= auto-restart ]", "= never ]", "service-failed"),
    ("a crash loop is missed while it runs", "\n             restarting\n", "\n", "service-failed, seen while it runs"),
    ("it reads the run that's still fine", 'run=$(last_run "$unit" "$run")', ":", "service-failed, seen while it runs"),
    ("a worker that restarts on purpose is a fault", "grep -q 'Failed with result' <<<\"$log\" || continue", "true",
     "a worker that stops and starts on purpose"),
    ("bad DNS is blamed on the network", "reaches 1.1.1.1 443", "reaches 192.0.2.1 443", "dns"),
    ("a dead network is blamed on DNS", "if reaches 1.1.1.1 443", "if true", "no-network"),
    ("no internet means no network", '! reaches "$server" 53', "true", "dns, on a network with no way out"),
    ("it names the helper, not the DNS server", '"$all" = 127.0.0.53', '"$all" = never', "dns, behind systemd-resolved"),
    ("a certificate for another site is fine", "does NOT match", "never said", "certificate-name"),
    ("a forgotten port is taken for a missing certificate", '[[ "${2:-}" =~ ^.+:[0-9]+$ ]]', "true", "certificate, without a port"),
    ("a missing tool is taken for a missing certificate", "command -v openssl >/dev/null", "true", "certificate, without openssl"),
    ("no certificate means no problem", "      problem no-certificate", "      : no-certificate", "no-certificate"),
    ("an expired certificate is only ending soon", "if ! openssl x509 -noout -checkend 0", "if false && ! openssl x509 -noout -checkend 0",
     "certificate-expired"),
    ("it warns about certificates a day before", "CERT_DAYS=14", "CERT_DAYS=1", "certificate-soon"),
    ("it finds a problem and still leaves with 0", '[ "$found" = 1 ] && exit 1\n', "", "no-certificate"),
    ("it looks healthy when it couldn't look", '[ "$blind" = 1 ] && exit 2\n', "", "run without sudo"),
]


def main():
    missed = 0
    for what, right, wrong, drill in FAULTS:
        if CODE.count(right) != 1:
            sys.exit(f"This is in triage.sh {CODE.count(right)} times, not once: {right}")
        COPY.write_text(CODE.replace(right, wrong))
        run = subprocess.run([sys.executable, HERE / "drill.py", drill], text=True, capture_output=True,
                             env=os.environ | {"TRIAGE": str(COPY)})
        # The drill has to say it's wrong. Stopping for another reason isn't noticing.
        noticed = run.returncode == 1 and f"{drill}: WRONG" in run.stdout
        missed += not noticed
        print(f"{'noticed' if noticed else 'MISSED '}  {what}", flush=True)
        if not noticed:
            print(run.stdout[-1500:], run.stderr[-1500:])
    COPY.unlink()
    print(f"\n{len(FAULTS) - missed} of {len(FAULTS)} faults noticed")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
