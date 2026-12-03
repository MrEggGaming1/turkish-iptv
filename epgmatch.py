"""Matching channels to TV-guide (XMLTV) data, as plain Python (no Qt) so it can be tested anywhere.

A channel's guide used to be found only by the provider's exact guide ID, so a channel with a blank or slightly
different ID showed "No guide information" even when the guide had the programme under another name. Now a channel
gets its guide, in this order, from:
  1. its guide ID (ignoring upper/lower case and stray spaces),
  2. the guide channel with the same NAME (ignoring tags such as "TR|", "(TURKEY)", "4K", "HD", Turkish letters ...),
  3. another channel in the list with the same name (EURO D 4K shares the guide of EURO D),
  4. the provider's own per-channel guide, asked a few channels at a time (fetch_short_epg).
"""
import re
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

API_CAP = 400       # most channels asked one by one per refresh
API_WORKERS = 3     # how many are asked at the same time
API_BUDGET = 90     # seconds before the rest is left for the next refresh

QUALITY = frozenset({"4k", "uhd", "fhd", "hd", "sd", "hevc", "h265", "h264", "raw", "1080p", "1080i", "720p",
                     "2160p", "60fps", "50fps", "25fps", "hq", "lq", "backup"})


def fold(text):
    """Lower case without accents; Turkish dotted and dotless i both become plain i."""
    text = (text or "").replace("\u0130", "i").replace("I", "i").replace("\u0131", "i")
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def words(name):
    s = fold(name)
    # leading country tag: "tr| ", "tr|", "tr: ", "uk - ". A hyphen or slash only counts with spaces around it, so
    # names such as "TRT-1" keep their letters.
    s = re.sub(r"^\s*[a-z]{2,3}\s*\|\s*|^\s*[a-z]{2,3}\s*:\s+|^\s*[a-z]{2,3}\s+[-/]\s+", "", s)
    s = re.sub(r"[\[\(\{][^\]\)\}]*[\]\)\}]", " ", s)    # tags in brackets: (TURKEY) [MULTI]
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return [w for w in s.split() if w not in QUALITY]


def keys(name):
    """The forms of a name that count as 'the same channel', most exact first."""
    ws = words(name)
    if not ws:
        return []
    first = "".join(ws)
    out = [first]
    loose = "".join(w for w in ws if w != "tv")  # "Show TV" ~ "Show"
    if loose != first and len(loose) >= 3 and not loose.isdigit():
        out.append(loose)
    return out


def name_index(xml_channels):
    """{match key: [guide channel ids]} from the guide's own channel list ({id: [display names]})."""
    idx = defaultdict(list)
    for cid, names in (xml_channels or {}).items():
        seen = set()
        for n in list(names or []) + [str(cid).split(".")[0]]:
            for k in keys(n):
                if k not in seen:
                    seen.add(k)
                    idx[k].append(cid)
    return idx


def candidate_ids(chans, xml_channels):
    """Guide channel ids worth keeping programmes for, beyond the exact IDs the provider gave."""
    idx = name_index(xml_channels)
    ids_lower = {str(cid).strip().lower(): cid for cid in (xml_channels or {})}
    out = set()
    for c in chans:
        eid = (c.get("epg_id") or "").strip().lower()
        if eid in ids_lower:
            out.add(ids_lower[eid])
        for k in keys(c.get("name")):
            out.update(idx.get(k, ()))
    return out


def assign(chans, xml_rows, xml_channels, key_fn):
    """Work out which guide data each channel gets.
    xml_rows: (guide channel id, start, stop, title, descr) tuples. key_fn(channel) is the key programmes are stored
    under. Returns (rows for the database, statistics, channels that found nothing)."""
    by_id = defaultdict(list)
    for r in xml_rows:
        by_id[r[0]].append(r)
    ids_lower = {str(cid).strip().lower(): cid for cid in set(xml_channels or {}) | set(by_id)}
    idx = name_index(xml_channels)
    how, source = {}, {}
    for c in chans:
        sid, src = c["stream_id"], None
        eid = (c.get("epg_id") or "").strip()
        if eid:
            if eid in by_id:
                src = eid
            elif ids_lower.get(eid.lower()) in by_id:
                src = ids_lower[eid.lower()]
            if src:
                how[sid] = "id"
        if src is None:
            for k in keys(c.get("name")):
                src = next((i for i in idx.get(k, ()) if i in by_id), None)
                if src:
                    how[sid] = "name"
                    break
        if src:
            source[sid] = src
    groups = defaultdict(list)
    for c in chans:
        for k in keys(c.get("name")):
            groups[k].append(c)
    for c in chans:  # a channel with nothing borrows from a same-named channel that has guide data
        sid = c["stream_id"]
        if sid in source:
            continue
        for k in keys(c.get("name")):
            mate = next((m for m in groups[k] if m["stream_id"] != sid and m["stream_id"] in source), None)
            if mate:
                source[sid], how[sid] = source[mate["stream_id"]], "sibling"
                break
    rows, emitted = [], set()
    for c in chans:  # channels that share a guide ID share one set of rows
        sid = c["stream_id"]
        key = key_fn(c)
        if sid in source and key not in emitted:
            emitted.add(key)
            rows.extend((key, s, e, t, d) for _id, s, e, t, d in by_id[source[sid]])
    missing = [c for c in chans if c["stream_id"] not in source]
    count = lambda kind: sum(1 for v in how.values() if v == kind)
    stats = {"total": len(chans), "id": count("id"), "name": count("name"), "sibling": count("sibling"),
             "api": 0, "kept": 0, "none": len(missing)}
    return rows, stats, missing


def fetch_short_epg(client, chans, key_fn, workers=API_WORKERS, budget=API_BUDGET):
    """Last resort: ask the provider for each channel's own guide, a few at a time, within a time budget.
    Returns (rows, how many channels got something)."""
    rows, got = [], 0
    if not chans:
        return rows, got
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {pool.submit(client.short_epg, c["stream_id"]): c for c in chans}
        try:
            for fut in as_completed(futures, timeout=budget):
                try:
                    listing = fut.result()
                except Exception:
                    continue
                if listing:
                    got += 1
                    key = key_fn(futures[fut])
                    rows.extend((key, s, e, t, d) for s, e, t, d in listing)
        except Exception:  # time ran out: keep what arrived, the rest waits for the next refresh
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return rows, got
