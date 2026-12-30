#!/usr/bin/env python3
"""Is the running image what it should be? check.py x86_64 run/ [--apps]"""

import hashlib
import http.server
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from vm import picture, sh, tap

# Apps that only have ARM code, each made another way.
APPS = {
    "termux": ("com.termux", "https://github.com/termux/termux-app/releases/download/v0.118.3/termux-app_v0.118.3+github-debug_arm64-v8a.apk"),
    "localsend": ("org.localsend.localsend_app", "https://github.com/localsend/localsend/releases/download/v1.17.0/LocalSend-1.17.0-android-arm64v8.apk"),
}

arch, run = sys.argv[1], Path(sys.argv[2])
bad = []


def check(name, ok, seen=""):
    print("ok  " if ok else "FAIL", name, "" if ok else repr(seen), flush=True)
    if not ok:
        bad.append(name)


def root(command, **kw):
    return sh(run, f"su -c '{command}'", **kw)


def give(path, to):
    """Into the device, which fetches it: 10.0.2.2 is this computer."""
    folder = str(path.parent)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=folder)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    out = sh(run, f"curl -s -o {to} http://10.0.2.2:{server.server_port}/{path.name} && echo given", limit=120)
    server.shutdown()
    assert out == "given", out


def eventually(what, limit=60):
    until = time.time() + limit
    while time.time() < until:
        if what():
            return True
        time.sleep(1)
    return False


check("root", root("id -u") == "0")
check("selinux stays on", sh(run, "getenforce") == "Enforcing")
packages = sh(run, "pm list packages")
check("bridge installed", "co.strobes.bridge" in packages, packages[-200:])
uid = sh(run, "pm list packages -U co.strobes.bridge").rsplit("uid:", 1)[-1]
check("bridge may be root", f"policy=2" in root(f'magisk --sqlite "SELECT policy FROM policies WHERE uid={uid}"'))
check("no setup screen", "setupwizard" not in sh(run, "dumpsys window | grep mCurrentFocus"))
check("internet", sh(run, "curl -s -o /dev/null -w %{http_code} https://example.com/") == "200")

with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(t / "key"), "-out", str(t / "ca.pem"), "-days", "30", "-subj", "/CN=Strobes check"], check=True, capture_output=True)
    name = subprocess.run(["openssl", "x509", "-in", str(t / "ca.pem"), "-noout", "-subject_hash_old"], check=True, capture_output=True, text=True).stdout.strip() + ".0"
    give(t / "ca.pem", "/data/local/tmp/ca.pem")
    added = "/data/misc/user/0/cacerts-added"
    root(f"mkdir -p {added}; cp /data/local/tmp/ca.pem {added}/{name}; chmod 644 {added}/{name}")
    sh(run, "am start -n co.strobes.bridge/.MainActivity")
    apex = "/apex/com.android.conscrypt/cacerts"
    look = lambda: root(f"nsenter -t $(pidof co.strobes.bridge) -m -- ls {apex}")
    check("added certificate is the system's, in an app", eventually(lambda: name in look()))
    check("the system's own are still there", len(look().split()) > 100)
    root(f"rm {added}/{name}")
    check("gone when removed", eventually(lambda: name not in look()))
sh(run, "input keyevent HOME")
sh(run, "am start -a android.settings.SETTINGS")
time.sleep(3)
before = sh(run, "dumpsys window | grep mCurrentFocus")
tap(run, 0.5, 0.515)
check("a touch does something", eventually(lambda: sh(run, "dumpsys window | grep mCurrentFocus") != before, 8), before)
sh(run, "input keyevent HOME")

# As the bridge leaves it when the machine is cut off: the next start has to cope.
sh(run, "settings put global http_proxy 127.0.0.1:4; settings put global global_http_proxy_host 127.0.0.1; settings put global global_http_proxy_port 4; sync")

if arch == "x86_64":
    check("runs ARM apps", "arm64-v8a" in sh(run, "getprop ro.product.cpu.abilist"), sh(run, "getprop ro.product.cpu.abilist"))

if "--apps" in sys.argv:
    folder = Path(tempfile.mkdtemp())
    for name, (package, url) in APPS.items():
        apk = folder / f"{name}.apk"
        urllib.request.urlretrieve(url, apk)
        print(name, hashlib.sha256(apk.read_bytes()).hexdigest())
        give(apk, "/data/local/tmp/app.apk")
        said = sh(run, "pm install -r -g /data/local/tmp/app.apk", limit=180)
        check(f"{name}: installs", "Success" in said, said)
        sh(run, "logcat -c")
        sh(run, f"monkey -p {package} -c android.intent.category.LAUNCHER 1")
        time.sleep(20)
        alive = sh(run, f"pidof {package}")
        crash = sh(run, "logcat -d -b crash | tail -30")
        check(f"{name}: runs", bool(alive) and package not in crash, crash)
        picture(run, run / f"{name}.png")

sys.exit(f"{len(bad)} failed" if bad else 0)
