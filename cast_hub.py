#!/usr/bin/env python3
"""Cast the kitchen hub to a Chromecast, and keep it there.

    cast_hub.py                 # cast now, whatever the TV is doing
    cast_hub.py --watchdog      # cast only if the Chromecast is sitting idle
    cast_hub.py --status        # report what the Chromecast is showing, change nothing

WHY THIS IS NOT THE `catt` CLI
------------------------------
`catt` runs on Homebrew Python, and macOS Local Network privacy blocks that binary
from reaching the LAN when launchd starts it: every connection to the Chromecast
fails with "[Errno 65] No route to host", even though the very same request from
/usr/bin/curl succeeds. The permission is granted per binary, and Apple's own
binaries already have it. So this script runs on a venv built from Apple's
/usr/bin/python3 (a symlink to the signed com.apple.python3), which keeps that
access, and talks to the device with pychromecast directly. No permission for
anyone to grant, and nothing to click.

It connects straight to the device's address - no mDNS, which is blocked for
non-Apple binaries under launchd anyway.
"""
import argparse
import datetime
import json
import logging
import os
import socket
import sys
import urllib.parse
import urllib.request
import warnings

warnings.filterwarnings("ignore")                     # LibreSSL notice from urllib3
logging.getLogger("pychromecast").setLevel(logging.CRITICAL)

HUB = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HUB, "logs", "cast.log")
LOCK = os.path.join(HUB, ".cast.lock")

DEFAULT_TARGET = os.environ.get("CC_TARGET", "chromecast.example.internal")
FALLBACK_IP = os.environ.get("CC_FALLBACK_IP", "")
DEFAULT_URL = os.environ.get("HUB_URL", "http://127.0.0.1:8787")
CAST_STATUS_URL = os.environ.get("CAST_STATUS_URL", "http://127.0.0.1:8787/cast-status")
MAX_HUB_POLL_AGE = int(os.environ.get("MAX_HUB_POLL_AGE", "180"))

APP_DASHCAST = "84912283"
APP_BACKDROP = "E8C28D3C"      # the idle "ambient photos" app
IDLE_APPS = {APP_BACKDROP, "", None}


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = "%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG, "a") as f:
            f.write(line)
    except OSError:
        pass


def resolve(target):
    """Name or address -> address. Uses normal DNS (AdGuard), never mDNS."""
    try:
        socket.inet_aton(target)
        return target
    except OSError:
        pass
    try:
        return socket.gethostbyname(target)
    except OSError as e:
        if FALLBACK_IP:
            log("WARN %s did not resolve (%s); falling back to %s" % (target, e, FALLBACK_IP))
            return FALLBACK_IP
        raise


def connect(ip, timeout=15):
    import pychromecast
    from pychromecast import discovery

    info = discovery.get_device_info(ip, timeout=timeout)
    if not info:
        raise RuntimeError("no Chromecast answered at %s" % ip)
    cast = pychromecast.get_chromecast_from_host(
        (ip, 8009, info.uuid, info.model_name, info.friendly_name), timeout=timeout
    )
    cast.wait(timeout=timeout)
    return cast


def current_app(cast):
    st = cast.status
    return (st.app_id if st else None), (st.display_name if st else None)


def cast_url(cast, url):
    from pychromecast.controllers.dashcast import DashCastController
    ctrl = DashCastController()
    cast.register_handler(ctrl)
    # force=True matters: DashCast stops answering ordinary launch requests once a
    # page is loaded, so without it a re-cast silently does nothing.
    ctrl.load_url(url, force=True)


def hub_poll_age(client):
    """Age in seconds of the hub page's last data poll from this Chromecast.

    DashCast's app state only tells us that its receiver is open. A blank
    "Waiting for address" receiver has the same app id as a loaded dashboard,
    so the hub server records its ordinary 60-second data polls and this reads
    that local-only status endpoint.
    """
    url = CAST_STATUS_URL + "?" + urllib.parse.urlencode({"client": client})
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "::1", "localhost"):
        log("WARN cast status endpoint must be loopback HTTP(S)")
        return None
    try:
        with urllib.request.urlopen(url, timeout=6) as r:  # nosec B310
            return json.load(r).get("age_s")
    except Exception as e:
        log("WARN hub poll status unavailable: %s: %s" % (type(e).__name__, e))
        return None


def take_lock():
    try:
        os.mkdir(LOCK)
        return True
    except FileExistsError:
        try:                                   # clear a lock left by a killed run
            age = datetime.datetime.now().timestamp() - os.path.getmtime(LOCK)
            if age > 300:
                os.rmdir(LOCK); os.mkdir(LOCK); return True
        except OSError:
            pass
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", nargs="?", default=DEFAULT_TARGET)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--watchdog", action="store_true",
                    help="cast only if the Chromecast is idle; never interrupt another app")
    ap.add_argument("--status", action="store_true", help="report and change nothing")
    a = ap.parse_args()

    if not a.status and not take_lock():
        log("skip: another run in progress")
        return 0
    try:
        ip = resolve(a.target)
        cast = connect(ip)
        app_id, app_name = current_app(cast)

        if a.status:
            print("%s (%s) -> app_id=%s name=%s" % (a.target, ip, app_id, app_name))
            return 0

        if a.watchdog:
            if app_id == APP_DASHCAST:
                age = hub_poll_age(ip)
                if age is not None and age <= MAX_HUB_POLL_AGE:
                    return 0                               # actual hub page is polling
                detail = "no hub poll" if age is None else "hub poll %.0fs old" % age
                log("watchdog: %s is DashCast but %s, re-casting" % (a.target, detail))
            elif app_id not in IDLE_APPS:
                log("watchdog: leaving %s alone, it is running %s" % (a.target, app_name or app_id))
                return 0
            else:
                log("watchdog: %s was idle (%s), re-casting" % (a.target, app_name or "backdrop"))

        cast_url(cast, a.url)
        log("OK  cast %s -> %s (%s)%s" % (a.url, a.target, ip, " [watchdog]" if a.watchdog else ""))
        try:
            cast.disconnect(blocking=False)
        except Exception:
            pass
        return 0
    except Exception as e:
        log("FAIL %s -> %s: %s: %s" % (a.url, a.target, type(e).__name__, e))
        return 1
    finally:
        if not a.status:
            try:
                os.rmdir(LOCK)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
