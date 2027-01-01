"""Breaks this machine for real, one way at a time, and checks that triage.sh names the cause.

Only run it on a machine you can throw away. It needs root and systemd.
"""
import os
import pathlib
import re
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
TRIAGE = HERE.parent / "triage.sh"
DISK = pathlib.Path("/mnt/drill")
WORK = pathlib.Path("/run/drill")
TLS = "localhost:8443"
CA = """[ca]
default_ca = drill
[drill]
new_certs_dir = {dir}
database = {dir}/index.txt
serial = {dir}/serial
default_md = sha256
policy = any
unique_subject = no
[any]
commonName = supplied
"""


def sh(cmd, check=True):
    return subprocess.run(cmd, shell=True, check=check, text=True, capture_output=True).stdout


def service(name, *settings, env="", command=None):
    """Starts a throwaway service, the way a real one runs."""
    lines = "".join(f" -p {s}" for s in settings) + "".join(f" -E {e}" for e in env.split())
    sh(f"systemd-run --quiet --unit={name}{lines} {command or f'/usr/bin/python3 {WORK}/shop.py'}")


def small_disk(options):
    DISK.mkdir(exist_ok=True)
    sh(f"mount -t tmpfs -o {options} tmpfs {DISK}")


def disk_full():
    small_disk("size=20m")
    (DISK / "debug.log").write_bytes(b"x" * 19_800_000)


def deleted_file():
    small_disk("size=20m")
    service("drill-shop", env=f"LOG={DISK}/access.log")
    wait(lambda: (DISK / "access.log").exists() and (DISK / "access.log").stat().st_size >= 20_400_000)
    (DISK / "access.log").unlink()    # "I cleared the log, and the disk is still full"


def too_many_files():
    small_disk("size=20m,nr_inodes=1000")
    (DISK / "sessions").mkdir()
    for n in range(990):
        (DISK / "sessions" / f"s{n}").touch()


def port_taken():
    service("drill-old")
    wait(lambda: ":8095" in sh("ss -Hltn"))
    service("drill-shop")


def no_permission():
    conf = WORK / "shop.conf"
    conf.write_text("colour=blue\n")
    conf.chmod(0o600)
    service("drill-shop", "User=nobody", env=f"CONFIG={conf}")


def out_of_memory():
    service("drill-shop", "MemoryMax=40M", "MemorySwapMax=0", env="EAT=1")


def keeps_restarting():
    """Always about to work. systemd never calls it failed."""
    service("drill-shop", "Restart=always", "RestartSec=3", "StartLimitIntervalSec=0",
            command="/bin/sh -c 'echo error: invalid setting colour on line 1 >&2; exit 1'")
    wait(lambda: "auto-restart" in sh("systemctl show -p SubState drill-shop"))


def dns():
    bad = WORK / "resolv.conf"
    bad.write_text("nameserver 192.0.2.1\noptions timeout:1 attempts:1\n")
    sh(f"mount --bind {bad} $(readlink -f /etc/resolv.conf)")


def certificate(days):
    def start():
        # Only "openssl ca" can make a certificate that has already ended.
        (WORK / "ca.cnf").write_text(CA.format(dir=WORK))
        (WORK / "index.txt").write_text("")
        sh(f"openssl req -newkey rsa:2048 -nodes -subj /CN=localhost -keyout {WORK}/k.pem -out {WORK}/r.csr && "
           f"openssl ca -batch -selfsign -rand_serial -config {WORK}/ca.cnf -keyfile {WORK}/k.pem -in {WORK}/r.csr "
           f"-out {WORK}/c.pem -startdate {stamp(-40)} -enddate {stamp(days)}")
        service("drill-tls", command=f"/usr/bin/openssl s_server -quiet -accept 8443 -cert {WORK}/c.pem -key {WORK}/k.pem")
        wait(lambda: ":8443" in sh("ss -Hltn"))
    return start


def stamp(days):
    return time.strftime("%Y%m%d%H%M%SZ", time.gmtime(time.time() + days * 86400))


def wait(ready, seconds=20):
    end = time.time() + seconds
    while not ready():
        if time.time() > end:
            raise TimeoutError("the fault never took hold")
        time.sleep(0.2)


DRILLS = {
    "disk-full": disk_full, "deleted-file": deleted_file, "too-many-files": too_many_files,
    "port-taken": port_taken, "no-permission": no_permission, "out-of-memory": out_of_memory,
    "service-failed": keeps_restarting, "dns": dns,
    "certificate-expired": certificate(-3), "certificate-soon": certificate(5),
}


def triage(*extra):
    r = subprocess.run(["bash", str(TRIAGE), *extra], text=True, capture_output=True)
    return re.findall(r"^PROBLEM (\S+)", r.stdout, re.M), r.stdout + r.stderr


def clean():
    for unit in ("drill-shop", "drill-old", "drill-tls"):
        sh(f"systemctl stop {unit}; systemctl reset-failed {unit}", check=False)
    sh(f"umount {DISK}; umount $(readlink -f /etc/resolv.conf)", check=False)
    sh("journalctl --rotate; journalctl --vacuum-time=1s", check=False)


def main(names):
    if os.geteuid() != 0:
        sys.exit("This breaks the machine it runs on, so it needs root. Use one you can throw away.")
    WORK.mkdir(exist_ok=True)
    WORK.chmod(0o755)
    (WORK / "shop.py").write_text((HERE / "shop.py").read_text())
    clean()
    before, text = triage()
    print(text)
    if before:
        sys.exit("This machine has problems of its own, so the drills would prove nothing.")
    rows, bad = [], 0
    for name in names or DRILLS:
        tls = ["--tls", TLS] if name.startswith("certificate") else []
        try:
            DRILLS[name]()
            # A service needs a moment to fail. Wait for the first answer, not for the right one.
            end = time.time() + 20
            while True:
                got, text = triage(*tls)
                if got or time.time() > end:
                    break
                time.sleep(0.5)
        finally:
            clean()
        after, _ = triage()
        ok = got == [name] and not after
        bad += not ok
        print(f"{'=' * 20} {name}: {'ok' if ok else f'WRONG, said {got}, and {after} after the repair'}\n{text}")
        rows.append(f"| {name} | {', '.join(got) or 'nothing'} | {'yes' if not after else 'no'} | {'✅' if ok else '❌'} |")
    table = "\n".join(["| Broken on purpose | What the script said | Quiet after the repair | |", "| --- | --- | --- | --- |", *rows])
    pathlib.Path("results.md").write_text(table + "\n")
    print(table)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
