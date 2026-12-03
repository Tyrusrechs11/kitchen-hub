#!/usr/bin/python3
"""Choose and publish the kitchen hub's daily inspirational message.

Runs locally on the Mac mini. It uses a deterministic, original message bank,
writes only the existing Apple Note titled "Message of the Day", then reads the
note back through the same script used by the live hub. It has no network or LLM
dependency and never creates or deletes a note.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import pathlib
import subprocess
import sys


HERE = pathlib.Path(__file__).resolve().parent
WRITE_SCRIPT = HERE / "write_motd.applescript"
READ_SCRIPT = HERE / "read_motd.applescript"
TITLE = "Message of the Day"
EPOCH = dt.date(2026, 11, 25)
MAX_CHARS = 200

# Original, unattributed, family-friendly lines. Index 0 is the message the owner
# approved on the day this automation was installed, making the first run a no-op.
MESSAGES = (
    "Whatever today brings, meet it with courage, kindness and a little laughter — small moments make a great life.",
    "Start where you are, use what you have, and make one good thing happen today.",
    "A little kindness can change the whole shape of someone’s day — including your own.",
    "You do not need a perfect plan; you only need the courage to take the next good step.",
    "Notice the good, help where you can, and leave today a little brighter than you found it.",
    "Progress is often quiet: one choice, one effort and one kind word at a time.",
    "Bring your best effort, forgive the rough edges, and keep moving forward together.",
    "Today is full of small chances to be brave, curious, useful and kind.",
    "The strongest teams listen, laugh, help one another and never stop learning.",
    "Make room today for something useful, something joyful and someone you care about.",
    "A calm start and a determined heart can carry you further than you expect.",
    "Do one thing today that your future self will be grateful you started.",
    "Good things grow when patience, effort and kindness are given time to work.",
    "You can make today meaningful without making it perfect.",
    "When the day feels busy, pause, breathe and choose the next helpful thing.",
    "Big achievements are usually small efforts that kept showing up.",
    "Be proud of how far you have come and curious about what you can learn next.",
    "Your energy matters: spend some on learning, some on helping and some on joy.",
    "A difficult moment is not the whole day; reset, refocus and begin again.",
    "The best kind of confidence grows from trying, learning and trying once more.",
    "Today’s ordinary moments may become tomorrow’s favourite memories.",
    "Choose words that build people up and actions that make home feel lighter.",
    "There is always time for one thoughtful choice that improves the day.",
    "Keep your standards high, your heart kind and your sense of humour close by.",
    "Success today might simply mean learning something and not giving up.",
    "Every person you meet is carrying something; make kindness your first response.",
    "You are allowed to take your time, find your rhythm and still make good progress.",
    "The day ahead does not need a superhero — it needs you, doing the next right thing.",
    "Curiosity turns problems into questions and questions into possibilities.",
    "Give today your attention, not your worry; the next step will reveal the one after it.",
    "Home is stronger when everyone brings a little patience and a little laughter.",
    "A fresh start is available in any minute, not only at the beginning of the day.",
    "Make the effort even when nobody is watching; that is where character grows.",
    "You cannot control every event, but you can choose the spirit you bring to it.",
    "Celebrate small wins — they are the stepping stones of every bigger achievement.",
    "Listen carefully, speak kindly and let your actions do some of the talking.",
    "A good question can open a door that certainty would have walked past.",
    "Do not underestimate the power of being dependable, thoughtful and on time.",
    "The goal is not to rush through today, but to notice where you can make it better.",
    "Courage often looks like asking for help, trying again or telling the truth kindly.",
    "Find one reason to smile, one person to encourage and one task worth finishing.",
    "The effort you make today becomes the confidence you carry tomorrow.",
    "Let gratitude steady you, curiosity guide you and kindness introduce you.",
    "Good days are built together — with patience, humour and plenty of second chances.",
    "Before today ends, create one moment that makes someone glad you were there.",
)


def message_for(day: dt.date) -> str:
    return MESSAGES[(day - EPOCH).days % len(MESSAGES)]


def validate_bank() -> None:
    if len(MESSAGES) != len(set(MESSAGES)):
        raise ValueError("message bank contains duplicates")
    for index, message in enumerate(MESSAGES):
        if not message.strip():
            raise ValueError("message %d is empty" % index)
        if len(message) > MAX_CHARS:
            raise ValueError("message %d exceeds %d characters" % (index, MAX_CHARS))
        if any(char in message for char in "<>&"):
            raise ValueError("message %d contains HTML-sensitive characters" % index)


def clean_readback(raw: str) -> str:
    if not raw.startswith("FOUND\t") or "\n" not in raw:
        raise RuntimeError("Message of the Day note was not found during read-back")
    body = raw.split("\n", 1)[1]
    lines = [line.strip() for line in body.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    if lines and lines[0].lower() == TITLE.lower():
        lines.pop(0)
    return " ".join(line for line in lines if line).strip()


def run_osascript(script: pathlib.Path, *args: str) -> str:
    result = subprocess.run(
        ["/usr/bin/osascript", str(script), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return result.stdout.strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="YYYY-MM-DD selection date; requires --dry-run")
    parser.add_argument("--dry-run", action="store_true", help="select and validate without writing Notes")
    parser.add_argument("--self-test", action="store_true", help="validate the message bank and exit")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    validate_bank()
    if args.self_test:
        print("self_test=passed messages=%d max_chars=%d" % (len(MESSAGES), max(map(len, MESSAGES))))
        return 0
    if args.date and not args.dry_run:
        raise SystemExit("--date may only be used with --dry-run")
    day = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    message = message_for(day)
    digest = hashlib.sha256(message.encode("utf-8")).hexdigest()[:12]
    if args.dry_run:
        print("dry_run=ok date=%s chars=%d sha256=%s" % (day.isoformat(), len(message), digest))
        return 0

    current = clean_readback(run_osascript(READ_SCRIPT))
    if current == message:
        action = "UNCHANGED"
    else:
        action = run_osascript(WRITE_SCRIPT, message)
        if action not in {"UPDATED", "UNCHANGED"}:
            raise RuntimeError("unexpected writer response: %s" % action)
    readback = clean_readback(run_osascript(READ_SCRIPT))
    if readback != message:
        raise RuntimeError("Apple Notes read-back did not match the selected message")
    print(
        "date=%s action=%s chars=%d sha256=%s verified=true"
        % (day.isoformat(), action.lower(), len(message), digest)
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.TimeoutExpired:
        print("error=Apple Notes timed out", file=sys.stderr)
        raise SystemExit(2)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "osascript failed").strip().replace("\n", " ")
        print("error=%s" % detail[:300], file=sys.stderr)
        raise SystemExit(2)
    except Exception as exc:
        print("error=%s" % str(exc), file=sys.stderr)
        raise SystemExit(2)
