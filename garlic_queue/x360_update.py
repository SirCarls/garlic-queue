"""Sends the newest Xbox 360 oracle program to the 360 over the network, where the running oracle starts it from memory.

    garlic-queue oracle update status    which version the 360 runs, and which one was built here
    garlic-queue oracle update send      send the built one if the 360's is different (--force: send anyway)

The first version still has to start from the USB stick (XeLL starts xenon.elf). From then on the stick stays in the 360:
each new build goes over the network, and nothing is written to the 360 or the stick. After a power-off the stick's version
starts again and gets the newest one the same way. Only garlic-queue's own build is ever sent; the 360 checks its SHA-256 and
that it is an oracle program before it starts it. [console-oracles 2026-12-15]"""
import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request

from . import config, consoles

PIECE = 48 * 1024           # the 360 takes about 64 KB in one request
MARK = b"garlic-queue-x360-oracle-image-v1\0"
WAIT_SECONDS = 60


class UpdateError(RuntimeError):
    pass


def built(settings):
    """(program, build name) of the newest build on this PC."""
    folder = consoles.work_folder(settings) / "x360"
    try:
        image = (folder / "xenon_oracle.elf32").read_bytes()
        name = (folder / "build_id.txt").read_text(encoding="ascii").strip()
    except OSError:
        raise UpdateError("The 360 program isn't built yet: Consoles, Xbox 360, Build.") from None
    if image[:6] != b"\x7fELF\x01\x02" or MARK not in image or name.encode() not in image:
        raise UpdateError("The built 360 program can't be sent over the network. Build it again.")
    return image, name


def _ask(settings, path, body=None, timeout=10):
    """One request to the 360. The key goes only to its private-network address, with no proxy and no redirects."""
    found = consoles.all_consoles(settings).get("x360")
    key = consoles._keys(settings).get("x360") or ""
    if not found or not found.get("url") or not found.get("enabled", True):
        raise UpdateError("No Xbox 360 address yet: enter it on the Consoles page.")
    if not key:
        raise UpdateError("No key for the 360 yet: build its program first.")
    request = urllib.request.Request(found["url"] + path, data=body, headers={"X-API-Key": key},
                                     method="GET" if body is None else "POST")
    try:
        with consoles._OPENER.open(request, timeout=timeout) as answer:
            return json.loads(answer.read(65536).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read(4096).decode("utf-8", "replace")).get("error", "")
        except (ValueError, AttributeError):
            why = ""
        raise UpdateError(f"The 360 refused ({e.code}). {why}".strip()) from None
    except (OSError, ValueError) as e:
        raise UpdateError(f"The 360 doesn't answer ({getattr(e, 'reason', e)}).") from None


def running(settings):
    """What the 360 says about itself."""
    status = _ask(settings, "/api/status", timeout=4)
    return {"build": str(status.get("build") or ""), "can_update": status.get("net_update") is True}


def send(settings, log=print, force=False, sleep=time.sleep):
    """Returns True if the 360 now runs the build made here."""
    image, name = built(settings)
    now = running(settings)
    if now["build"] == name and not force:
        log("[OK] The 360 already runs the newest build.")
        return True
    if not now["can_update"]:
        raise UpdateError("The version on the 360 is from before network updates. Copy the new xenon.elf to the stick once.")
    log(f"Sending the new 360 program ({len(image) // 1024} KB)...")
    for at in range(0, len(image), PIECE):
        _ask(settings, f"/load/{at}/{len(image)}", image[at:at + PIECE])
    _ask(settings, f"/run/{hashlib.sha256(image).hexdigest()}", b"")
    log("The 360 has it and is restarting into it...")
    sleep(4)
    for _ in range(WAIT_SECONDS // 2):
        try:
            if running(settings)["build"] == name:
                log("[OK] The 360 runs the new version.")
                return True
        except UpdateError:
            pass                    # still starting
        sleep(2)
    log("[FAIL] The 360 didn't come back with the new version. Look at the TV; if it is stuck, turn the 360 off and start "
        "XeLL from the stick again. Its address may also have changed.")
    return False


def main(argv=None, load=config.load):
    parser = argparse.ArgumentParser(prog="garlic-queue oracle update", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("status", "send"))
    parser.add_argument("--force", action="store_true", help="send even if the 360 already runs this build")
    args = parser.parse_args(argv)
    settings = load()
    try:
        if args.command == "send":
            return 0 if send(settings, force=args.force) else 1
        name, now = built(settings)[1], running(settings)
        print(f"built here: {name}\non the 360: {now['build'] or 'a version from before network updates'}")
        return 0
    except UpdateError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
