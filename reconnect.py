"""How a channel starts and how it recovers, as plain functions and classes (no Qt, so they can be tested anywhere).

  ChannelPrefs  remembers, per channel, which stream format (HLS / MPEG-TS) works and whether it needs the full,
                slower stream analysis. Only differences from the defaults are stored.
  next_step()   what to do after a failure: how long to wait, whether to switch format, whether to check the
                internet first.
  is_stalled()  has the picture really stopped, or is a slow stream just buffering?
"""
import json
from collections import namedtuple

FORMATS = ("m3u8", "ts")
DELAYS = (0.4, 2, 4, 8, 15, 30, 30, 30)  # seconds to wait before retry 1, 2, 3 ...
MAX_ATTEMPTS = len(DELAYS)
AUTO_RETRY_SECS = 60       # once a channel has "failed", try again by itself this often ...
MAX_AUTO_CYCLES = 10       # ... this many times (about 10 minutes), then wait for the user
LOADING_LIMIT = 12         # seconds without a picture before giving up on opening a stream
LOADING_LIMIT_FLOWING = 25  # ... if data is still arriving (a slow start rather than a dead stream)
PLAYING_LIMIT = 8          # seconds of frozen picture before reconnecting
PLAYING_LIMIT_BUFFERING = 20  # ... if the player is buffering and data is still arriving


def other(ext):
    return "ts" if ext == "m3u8" else "m3u8"


Step = namedtuple("Step", "delay flip check_net")


def next_step(attempt, phase):
    """`attempt` = failures so far in this series (1 for the first); `phase` = "loading" if the stream never
    showed a picture, "playing" if it was working and then stopped."""
    delay = DELAYS[min(max(attempt, 1), len(DELAYS)) - 1]
    # Never opened: the format itself is the likeliest culprit, so switch straight away. A working stream that
    # merely hiccuped is retried as it was first; only repeated trouble switches format.
    flip = (phase == "loading" and attempt == 1) or (attempt >= 2 and attempt % 2 == 0)
    # The first retry goes straight out; later ones first make sure the internet is actually there.
    return Step(delay, flip, attempt >= 2)


def is_stalled(state, idle_secs, buffering=False, data_flowing=False):
    """True when the stream should be reloaded. A stream that is buffering but still receiving data is given
    longer: reloading it would only start the buffering again."""
    if state == "loading":
        limit = LOADING_LIMIT_FLOWING if data_flowing else LOADING_LIMIT
    else:
        limit = PLAYING_LIMIT_BUFFERING if (buffering and data_flowing) else PLAYING_LIMIT
    return idle_secs > limit


class ChannelPrefs:
    MAX_ENTRIES = 400

    def __init__(self, raw=""):
        self.data = {}
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict):
            for key, val in parsed.items():
                if isinstance(val, dict):
                    entry = {}
                    if val.get("ext") in FORMATS:
                        entry["ext"] = val["ext"]
                    if val.get("full"):
                        entry["full"] = 1
                    if entry:
                        self.data[str(key)] = entry

    def ext(self, sid, default):
        e = self.data.get(str(sid), {}).get("ext")
        return e if e in FORMATS else default

    def full_probe(self, sid):
        return bool(self.data.get(str(sid), {}).get("full"))

    def _touch(self, sid, entry):
        key = str(sid)
        self.data.pop(key, None)
        if entry:
            self.data[key] = entry  # newest last
        while len(self.data) > self.MAX_ENTRIES:
            self.data.pop(next(iter(self.data)))

    def remember_ext(self, sid, ext, default):
        """The stream at `ext` just worked. Returns True if anything changed (so the caller knows to save)."""
        entry = dict(self.data.get(str(sid), {}))
        before = dict(entry)
        if ext == default:
            entry.pop("ext", None)  # the global setting is fine again for this channel
        else:
            entry["ext"] = ext
        if entry == before:
            return False
        self._touch(sid, entry)
        return True

    def flag_full_probe(self, sid):
        entry = dict(self.data.get(str(sid), {}))
        if entry.get("full"):
            return False
        entry["full"] = 1
        self._touch(sid, entry)
        return True

    def dumps(self):
        return json.dumps(self.data, separators=(",", ":"))
