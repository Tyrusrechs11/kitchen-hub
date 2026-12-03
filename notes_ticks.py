#!/usr/bin/python3
"""Recover Apple Notes checklist tick state for one note, in document order.

AppleScript cannot see whether a checklist item is ticked: both `plaintext` and
`body` come back as a plain list. The state does exist in Notes' own local
store, inside a gzipped protobuf blob, so that is what this reads.

STRICTLY READ-ONLY, and it works on a COPY of the database so the live file is
never opened, locked or modified.

That blob is Apple's private, undocumented format: it works today and may stop
working after a macOS update. Every failure path returns None, which callers
must treat as "tick state unknown" and fall back to showing items unticked —
never as "nothing is ticked".

    tick_flags("Shopping List") -> [False, False, False, False, True]
                                               or None if unavailable
"""
import os, shutil, sqlite3, tempfile, zlib

DB = os.path.expanduser("~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite")

last_error = ""   # why the last tick_flags() call gave up, for the hub log


def _varint(b, i):
    r = s = 0
    while True:
        if i >= len(b):
            raise IndexError
        x = b[i]; i += 1
        r |= (x & 0x7F) << s
        if not x & 0x80:
            return r, i
        s += 7
        if s > 63:
            raise ValueError


def _fields(b):
    """Yield (field_no, wire_type, value). Returns early on anything malformed."""
    i = 0
    while i < len(b):
        try:
            key, i = _varint(b, i)
        except (IndexError, ValueError):
            return
        fn, wt = key >> 3, key & 7
        if fn == 0:
            return
        try:
            if wt == 0:
                v, i = _varint(b, i)
            elif wt == 2:
                ln, i = _varint(b, i)
                if ln < 0 or i + ln > len(b):
                    return
                v = b[i:i + ln]; i += ln
            elif wt == 5:
                v = b[i:i + 4]; i += 4
            elif wt == 1:
                v = b[i:i + 8]; i += 8
            else:
                return
        except (IndexError, ValueError):
            return
        yield fn, wt, v


def _walk(b, found, depth=0):
    """Collect every Checklist-shaped submessage: {1: 16-byte uuid, 2: done int}."""
    if depth > 8:
        return
    got = list(_fields(b))
    if not got:
        return
    d = {}
    for fn, wt, v in got:
        d.setdefault(fn, v)
    u, done = d.get(1), d.get(2)
    if isinstance(u, bytes) and len(u) == 16 and isinstance(done, int) and done in (0, 1):
        found.append((u, done))
    for fn, wt, v in got:
        if wt == 2 and len(v) >= 2:
            _walk(v, found, depth + 1)


def tick_flags(title):
    """-> [bool, ...] in document order, or None when the state cannot be read."""
    global last_error
    last_error = ""
    tmpdir = None
    try:
        if not os.path.exists(DB):
            last_error = "database not found at %s" % DB
            return None
        tmpdir = tempfile.mkdtemp(prefix="hubnotes-")
        copy = os.path.join(tmpdir, "n.sqlite")
        for ext in ("", "-wal", "-shm"):
            try:
                shutil.copyfile(DB + ext, copy + ext)
            except FileNotFoundError:
                pass
        db = sqlite3.connect("file:%s?mode=ro" % copy, uri=True)
        try:
            row = db.execute(
                "SELECT d.ZDATA FROM ZICCLOUDSYNCINGOBJECT n "
                "JOIN ZICNOTEDATA d ON d.ZNOTE = n.Z_PK "
                "WHERE n.ZTITLE1 = ? ORDER BY n.ZMODIFICATIONDATE1 DESC LIMIT 1",
                (title,)).fetchone()
        finally:
            db.close()
        if not row or not row[0]:
            return None
        raw = zlib.decompress(row[0], 16 + zlib.MAX_WBITS)
        found = []
        _walk(raw, found)
        if not found:
            return None
        # One checklist item spans several attribute runs, so keep the first
        # sighting of each uuid and preserve document order.
        seen, out = set(), []
        for u, done in found:
            if u in seen:
                continue
            seen.add(u)
            out.append(bool(done))
        return out or None
    except Exception as e:
        last_error = "%s: %s" % (type(e).__name__, e)
        return None
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    import sys
    t = sys.argv[1] if len(sys.argv) > 1 else "Shopping List"
    print(t, "->", tick_flags(t))
