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
    ("a space in a program's name moves everything along", "IFS=$'\\t' read", "read",
     "deleted-file, by a program with a space in its name"),
    ("a disk out of file entries isn't looked at", "\ncheck_inodes\n", "\n", "too-many-files"),
    ("the time in a log line is read as a port", "s/[0-9]{2}:[0-9]{2}:[0-9]{2}//g", "", "port-taken, with the time in the log"),
    ("it doesn't say who has the port", "ss -Hltnp", "ss -Hltn", "port-taken"),
    ("it gives the wrong user for a service", "$(run_as \"$unit\")", "root", "no-permission"),
    ("killed for memory looks like any crash", """"$result" = oom-kill ] || grep -q 'oom-kill' <<<"$log\"""", "1 = 2 ]", "out-of-memory"),
    ("a service that restarts for ever is missed", "= auto-restart ]", "= never ]", "service-failed"),
    ("bad DNS is blamed on the network", "/dev/tcp/1.1.1.1/443", "/dev/tcp/192.0.2.1/443", "dns"),
    ("a dead network is blamed on DNS", "if timeout 5 bash -c '</dev/tcp/1.1.1.1/443' 2>/dev/null", "if true", "no-network"),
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
