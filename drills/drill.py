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
TRIAGE = pathlib.Path(os.environ.get("TRIAGE", HERE.parent / "triage.sh"))
DISK = pathlib.Path("/mnt/drill")
WORK = pathlib.Path("/run/drill")
TLS = "localhost:8443"
HELPER_CUT_OFF = "OUTPUT -p udp --dport 53 -m owner --uid-owner systemd-resolve -j DROP"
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


def service(name, *settings, env="", extra="", command=None):
    """Starts a throwaway service, the way a real one runs."""
    lines = "".join(f" -p {s}" for s in settings) + "".join(f" -E {e}" for e in [*env.split(), extra] if e)
    sh(f"systemd-run --quiet --unit={name}{lines} {command or f'/usr/bin/python3 {WORK}/shop.py'}")


def small_disk(options):
    DISK.mkdir(exist_ok=True)
    sh(f"mount -t tmpfs -o {options} tmpfs {DISK}")


def disk_full():
    small_disk("size=20m")
    (DISK / "debug.log").write_bytes(b"x" * 19_800_000)


def deleted_file(env=""):
    small_disk("size=20m")
    service("drill-shop", env=f"LOG={DISK}/access.log", extra=env)
    wait(lambda: (DISK / "access.log").exists() and (DISK / "access.log").stat().st_size >= 20_400_000)
    (DISK / "access.log").unlink()    # "I cleared the log, and the disk is still full"


def deleted_in_pieces():
    """A rotated log that was never closed: twelve files, and none of them looks big."""
    small_disk("size=20m")
    service("drill-shop", env=f"LOG={DISK}/access.log PIECES=12")
    wait(lambda: sum(f.stat().st_size for f in DISK.iterdir()) >= 20_400_000)
    for f in DISK.iterdir():
        f.unlink()


def looks_big():
    """The deleted file says 500 MB but takes nothing. The disk is full of something else."""
    disk_full()
    service("drill-shop", env=f"LOG={DISK}/index.db SPARSE=1")
    wait(lambda: (DISK / "index.db").exists() and (DISK / "index.db").stat().st_size == 500_000_000)
    (DISK / "index.db").unlink()


def too_many_files():
    small_disk("size=20m,nr_inodes=1000")
    (DISK / "sessions").mkdir()
    for n in range(990):
        (DISK / "sessions" / f"s{n}").touch()


def port_taken(env=""):
    service("drill-old")
    wait(lambda: ":8095" in sh("ss -Hltn"))
    service("drill-shop", env=env)


def no_permission():
    conf = WORK / "shop.conf"
    conf.write_text("colour=blue\n")
    conf.chmod(0o600)
    service("drill-shop", "User=nobody", env=f"CONFIG={conf}")


def closed_folder():
    """Anyone may read the file. The folder it's in lets nobody through."""
    folder = WORK / "private"
    folder.mkdir(exist_ok=True)
    folder.chmod(0o700)
    (folder / "shop.conf").write_text("colour=blue\n")
    (folder / "shop.conf").chmod(0o644)
    service("drill-shop", "User=nobody", env=f"CONFIG={folder}/shop.conf")


def low_port():
    service("drill-shop", "User=nobody", env="PORT=81")


def out_of_memory():
    service("drill-shop", "MemoryMax=40M", "MemorySwapMax=0", env="EAT=1")


def keeps_restarting():
    """Always about to work. systemd never calls it failed."""
    service("drill-shop", "Restart=always", "RestartSec=3", "StartLimitIntervalSec=0",
            command="/bin/sh -c 'echo error: invalid setting colour on line 1 >&2; exit 1'")
    wait(lambda: "auto-restart" in sh("systemctl show -p SubState drill-shop"))


def crash_loop(last_words):
    """Runs for four seconds, stops, and starts again. Nearly every look at it says "running"."""
    def start():
        service("drill-shop", "Restart=always", "RestartSec=100ms", "StartLimitIntervalSec=0",
                command=f"/bin/sh -c 'sleep 4; {last_words}'")
        wait(lambda: int(sh("systemctl show -p NRestarts --value drill-shop")) >= 3
             and "running" in sh("systemctl show -p SubState drill-shop"))
    return start


def dns():
    bad = WORK / "resolv.conf"
    bad.write_text("nameserver 192.0.2.1\noptions timeout:1 attempts:1\n")
    sh(f"mount --bind {bad} $(readlink -f /etc/resolv.conf)")


def dns_behind_resolved():
    """How Ubuntu comes: resolv.conf only says 127.0.0.53, and the real server is somewhere else."""
    stub = WORK / "resolv.conf"
    stub.write_text("nameserver 127.0.0.53\noptions timeout:1 attempts:1\n")
    sh(f"mount --bind {stub} $(readlink -f /etc/resolv.conf)")
    sh("resolvectl dns $(ip route show default | grep -oP 'dev \\K\\S+' | head -1) 192.0.2.1 && resolvectl flush-caches")
    sh(f"iptables -I {HELPER_CUT_OFF}")    # Ubuntu 22.04 keeps the old server next to the new one


def dns_without_internet():
    """A server that isn't allowed out. Its own DNS server is there, and doesn't answer."""
    dns()
    sh("ip addr add 192.0.2.1/32 dev lo && ip route add unreachable 1.1.1.1/32")


def no_openssl():
    """Every program in /usr/bin but one."""
    tools = WORK / "bin"
    tools.mkdir(exist_ok=True)
    for tool in pathlib.Path("/usr/bin").iterdir():
        if tool.name != "openssl" and not (tools / tool.name).is_symlink():
            (tools / tool.name).symlink_to(tool)


def certificate(days, name="localhost"):
    def start():
        # Only "openssl ca" can make a certificate that has already ended.
        (WORK / "ca.cnf").write_text(CA.format(dir=WORK))
        (WORK / "index.txt").write_text("")
        sh(f"openssl req -newkey rsa:2048 -nodes -subj /CN={name} -keyout {WORK}/k.pem -out {WORK}/r.csr && "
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


def nothing():
    """The fault is in how triage.sh is run, such as with no network."""


PROGRAM = r"{} \(process \d+\) still has /mnt/drill/access\.log open"
HOLDER = r"port 8095\n  evidence: python3,pid=\d+\n"

# What to break, the problem triage.sh should name, and what its evidence has to say
DRILLS = {
    "disk-full": (disk_full, "disk-full", r"/mnt/drill/debug\.log"),
    "deleted-file": (deleted_file, "deleted-file", PROGRAM.format("python3")),
    "deleted-file, by a program with a space in its name":
        (lambda: deleted_file("NAME=web\\ shop"), "deleted-file", PROGRAM.format("web shop")),
    "deleted-file, in twelve small pieces": (deleted_in_pieces, "deleted-file",
                                             r"python3 \(process \d+\) still has 12 deleted files open, such as /mnt/drill/access\.log"),
    "disk-full, next to a deleted file that only looks big": (looks_big, "disk-full", r"/mnt/drill/debug\.log"),
    "too-many-files": (too_many_files, "too-many-files", r"990 files in /mnt/drill/sessions"),
    "port-taken": (port_taken, "port-taken", HOLDER),
    "port-taken, with the time in the log": (lambda: port_taken("STAMP=1"), "port-taken", HOLDER),
    "no-permission": (no_permission, "no-permission",
                      r"/run/drill/shop\.conf is -rw-------, owned by root:root \| runs as nobody"),
    "no-permission, because of the folder": (closed_folder, "no-permission",
                                             r"/run/drill/private is drwx------, owned by root:root \| runs as nobody"),
    "no-permission, for a port under 1024": (low_port, "no-permission", r"port 81: .* \| runs as nobody\n  next: .*CAP_NET_BIND_SERVICE"),
    "out-of-memory": (out_of_memory, "out-of-memory", r"its limit is 40M"),
    "service-failed": (keeps_restarting, "service-failed", r"invalid setting colour"),
    "service-failed, seen while it runs": (crash_loop("echo error: lost the database >&2; exit 1"), "service-failed", r"lost the database"),
    "a worker that stops and starts on purpose": (crash_loop("echo done"), None, r"Nothing found"),
    "dns, behind systemd-resolved": (dns_behind_resolved, "dns", r"no answer from (\S+ )*192\.0\.2\.1"),
    "dns, on a network with no way out": (dns_without_internet, "dns", r"no answer from 192\.0\.2\.1\n"),
    "dns": (dns, "dns", r"no answer from 192\.0\.2\.1\n"),
    "no-network": (nothing, "no-network", r"default route: none"),
    "no-certificate": (nothing, "no-certificate", r"localhost:8443"),
    "certificate-expired": (certificate(-3), "certificate-expired", r"it ended \w{3} "),
    "certificate-soon": (certificate(5), "certificate-soon", r"it ends \w{3} "),
    "certificate-name": (certificate(90, "shop.example"), "certificate-name", r"shop\.example"),
    "certificate, without a port": (nothing, None, r"--tls needs host:port"),
    "certificate, without openssl": (no_openssl, None, r"NOT CHECKED the certificate on localhost:8443"),
    "run without sudo": (nothing, None, r"NOT CHECKED other users' open files"),
}
# The ones that need triage.sh run in a special way: in front of it, and after it
FRONT = {"no-network": "unshare --net", "run without sudo": "runuser -u nobody --",
         "certificate, without openssl": f"env PATH={WORK}/bin"}
ARGS = {"certificate, without a port": "--tls localhost"}
# Look at these once, right after a start. Keep looking, and any script gets lucky between two runs.
ONE_LOOK = {"service-failed, seen while it runs"}
ALL_WELL = {"a worker that stops and starts on purpose"}


def triage(name=""):
    """The problems it named, the code it left with, and all it said."""
    tls = ARGS.get(name) or (f"--tls {TLS}" if "certificate" in name else "")
    r = subprocess.run(f"{FRONT.get(name, '')} bash -s -- {tls} < {TRIAGE}", shell=True, text=True, capture_output=True)
    return re.findall(r"^PROBLEM (\S+)", r.stdout, re.M), r.returncode, r.stdout + r.stderr


def clean():
    for unit in ("drill-shop", "drill-old", "drill-tls"):
        sh(f"systemctl stop {unit}; systemctl reset-failed {unit}", check=False)
    sh(f"umount {DISK}; umount $(readlink -f /etc/resolv.conf)", check=False)
    sh(f"iptables -D {HELPER_CUT_OFF}", check=False)
    sh("ip route del unreachable 1.1.1.1/32; ip addr del 192.0.2.1/32 dev lo; "
       "resolvectl revert $(ip route show default | grep -oP 'dev \\K\\S+' | head -1); resolvectl flush-caches", check=False)
    # The helper takes a second or two to get its real server back.
    sh("for n in $(seq 20); do getent hosts github.com && break; sleep 1; done", check=False)
    sh("journalctl --rotate; journalctl --vacuum-time=1s", check=False)


def main(names):
    if os.geteuid() != 0:
        sys.exit("This breaks the machine it runs on, so it needs root. Use one you can throw away.")
    WORK.mkdir(exist_ok=True)
    WORK.chmod(0o755)
    (WORK / "shop.py").write_text((HERE / "shop.py").read_text())
    clean()
    before, _, text = triage()
    print(text)
    if before:
        sys.exit("This machine has problems of its own, so the drills would prove nothing.")
    rows, bad = [], 0
    for name in names or DRILLS:
        start, problem, evidence = DRILLS[name]
        try:
            start()
            # A service needs a moment to fail. Wait for the first answer, not for the right one.
            end = time.time() + 20
            while True:
                got, code, text = triage(name)
                if got or not problem or name in ONE_LOOK or time.time() > end:
                    break
                time.sleep(0.5)
        finally:
            clean()
        after, quiet, _ = triage()
        # 1 means it found something, 2 that it couldn't look properly, 0 that all is well.
        ok = (got == ([problem] if problem else []) and re.search(evidence, text)
              and code == (1 if problem else 0 if name in ALL_WELL else 2) and not after and quiet == 0)
        bad += not ok
        print(f"{'=' * 20} {name}: {'ok' if ok else f'WRONG, said {got} and left with {code}. After the repair: {after} and {quiet}. Evidence wanted: {evidence}'}\n{text}")
        rows.append(f"| {name} | {', '.join(got) or 'nothing'} | {'yes' if not after else 'no'} | {'✅' if ok else '❌'} |")
    table = "\n".join(["| Broken on purpose | What the script said | Quiet after the repair | |", "| --- | --- | --- | --- |", *rows])
    pathlib.Path("results.md").write_text(table + "\n")
    print(table)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
