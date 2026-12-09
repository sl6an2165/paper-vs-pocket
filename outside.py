"""Outside lists: what other public sources say about a token. INFORMATION ONLY: nothing here changes any score.

Sources (all read-only, no key, no sign-up; terms and rate limits are written up in OUTSIDE-LISTS.md):
  * CoinGecko coin list      free: the list pvp.py already downloads for the lookalike check (0 extra calls)
  * Jupiter Token API v2     https://api.jup.ag/tokens/v2/search  (keyless: 0.5 requests/s; up to 100 mints per request)
                             signals: isVerified, tags, audit.isSus
  * RugCheck                 https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary  (keyless free tier, cached reports)
                             signal: risk score bands (raw score <1,000 good, 1,000-5,000 warning, >5,000 danger, per RugCheck's docs)
  * community_reports.json   entries Sultan reviewed by hand. Only these produce the "Community-reported (reviewed)" chip.

Every call is capped, spaced, cached on disk and wrapped so that a failure only removes that source's chips for the run
(`status[source]["ok"] = False`); a stale cached answer (up to 7 days) is used before giving up. The pipeline never stops because of this module.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

UA = "paper-vs-pocket/1.0 (+https://github.com/sl6an2165/paper-vs-pocket)"
JUP_URL = "https://api.jup.ag/tokens/v2/search"
RUG_URL = "https://api.rugcheck.xyz/v1/tokens/%s/report/summary"
JUP_DOC = "https://developers.jup.ag/docs/token-api/"
RUG_DOC = "https://fluxrpc.com/docs/rugcheck"
RUG_PAGE = "https://rugcheck.xyz/tokens/%s"

JUP_BATCH = 100            # mints per request (documented maximum)
JUP_MAX_CALLS = 2          # so at most 200 mints per run
JUP_GAP_S = 2.1            # keyless limit is 0.5 requests per second
RUG_MAX_TOKENS = 20        # RugCheck lookups per run (one request each)
RUG_GAP_S = 1.2            # RugCheck documents 1 request/s for keyless use (its pricing page says 3); stay under the lower number
RUG_MAX_FAILS = 2          # stop RugCheck for this run after this many failures in a row
TTL_S = 6 * 3600           # a cached answer younger than this is used without a call
STALE_OK_S = 7 * 86400     # a failed call may fall back to a cached answer up to this old
RUG_GOOD_BELOW, RUG_DANGER_ABOVE = 1000, 5000   # raw score bands from RugCheck's docs
CORE = ("So11111111111111111111111111111111111111112",     # wrapped SOL
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",     # USDC
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB")     # USDT
B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
SOURCE_NAMES = {"coingecko": "CoinGecko", "jupiter": "Jupiter", "rugcheck": "RugCheck", "community": "Community"}


# ---------------------------------------------------------------- disk cache + one guarded HTTP GET
class Cache:
    def __init__(self, directory, offline=False, now=time.time):
        self.dir, self.offline, self.now = directory, offline, now
        if directory and not offline:
            os.makedirs(directory, exist_ok=True)

    def _path(self, key):
        return os.path.join(self.dir, hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def read(self, key, max_age):
        """(body, fetched_at) when a cached answer exists and is at most max_age old (None = any age), else (None, None)."""
        if not self.dir:
            return None, None
        try:
            with open(self._path(key), encoding="utf-8") as f:
                rec = json.load(f)
            if max_age is None or self.now() - rec["fetched_at"] <= max_age:
                return rec["body"], rec["fetched_at"]
        except (OSError, ValueError, KeyError):
            pass
        return None, None

    def write(self, key, body):
        if not self.dir or self.offline:
            return
        try:
            with open(self._path(key), "w", encoding="utf-8") as f:
                json.dump({"fetched_at": self.now(), "key": key, "body": body}, f, separators=(",", ":"))
        except OSError:
            pass


def http_get_json(url, opener=None, timeout=20):
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "application/json"})
    with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Budget:
    """Spaces calls and counts them. `sleep` is injectable so tests do not wait."""
    def __init__(self, max_calls, gap_s, sleep=time.sleep):
        self.max_calls, self.gap_s, self.sleep, self.calls, self._last = max_calls, gap_s, sleep, 0, None

    def left(self):
        return self.max_calls - self.calls

    def spend(self):
        if self.calls >= self.max_calls:
            return False
        if self._last is not None:
            wait = self.gap_s - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
        self.calls += 1
        self._last = time.monotonic()
        return True


def _status(**k):
    base = {"ok": False, "checked": 0, "calls": 0, "from_cache": 0, "stale": 0, "error": None, "fetched_at": None}
    base.update(k)
    return base


# ---------------------------------------------------------------- Jupiter
def jup_normalise(t):
    a = t.get("audit") or {}
    return {"verified": bool(t.get("isVerified")), "tags": [x for x in (t.get("tags") or []) if isinstance(x, str)][:8],
            "sus": a.get("isSus") is True, "organic": t.get("organicScoreLabel")}


def fetch_jupiter(mints, cache, fetch=http_get_json, sleep=time.sleep):
    """{mint: normalised} for every mint Jupiter answered for, plus a status dict. One request per 100 mints, at most JUP_MAX_CALLS."""
    mints = [m for m in dict.fromkeys(mints) if B58.match(m or "")]
    st, out, bud = _status(), {}, Budget(JUP_MAX_CALLS, JUP_GAP_S, sleep)
    newest = None
    for i in range(0, min(len(mints), JUP_BATCH * JUP_MAX_CALLS), JUP_BATCH):
        batch = mints[i:i + JUP_BATCH]
        url = JUP_URL + "?query=" + ",".join(batch)
        body, ts = cache.read(url, TTL_S if not cache.offline else None)
        if body is not None:
            st["from_cache"] += 1
        elif cache.offline:
            continue
        else:
            try:
                if not bud.spend():
                    break
                body, ts = fetch(url), time.time()
                if not isinstance(body, list):
                    raise ValueError("unexpected answer")
                cache.write(url, body)
            except Exception as e:  # noqa: BLE001 - this source is optional
                st["error"] = "%s" % type(e).__name__
                body, ts = cache.read(url, STALE_OK_S)
                if body is None:
                    continue
                st["stale"] += 1
        newest = max(newest or 0, ts or 0)
        for t in body:
            if isinstance(t, dict) and t.get("id") in batch:
                out[t["id"]] = jup_normalise(t)
    st.update(calls=bud.calls, checked=len(out), ok=bool(out), fetched_at=newest or None)
    return out, st


# ---------------------------------------------------------------- RugCheck
def rug_level(score):
    if score is None:
        return None
    return "good" if score < RUG_GOOD_BELOW else ("danger" if score > RUG_DANGER_ABOVE else "warning")


def rug_normalise(j):
    risks = [{"name": r.get("name"), "level": r.get("level"), "value": r.get("value")}
             for r in (j.get("risks") or []) if isinstance(r, dict) and r.get("name")]
    score = j.get("score") if isinstance(j.get("score"), (int, float)) else None
    return {"score": score, "norm": j.get("score_normalised"), "level": rug_level(score), "risks": risks[:6],
            "n_danger": sum(1 for r in risks if r["level"] == "danger"), "lp_locked_pct": j.get("lpLockedPct")}


def fetch_rugcheck(mints, cache, fetch=http_get_json, sleep=time.sleep, max_tokens=RUG_MAX_TOKENS):
    mints = [m for m in dict.fromkeys(mints) if B58.match(m or "")][:max_tokens]
    st, out, bud, fails, newest = _status(), {}, Budget(max_tokens, RUG_GAP_S, sleep), 0, None
    for m in mints:
        url = RUG_URL % m
        body, ts = cache.read(url, TTL_S if not cache.offline else None)
        if body is not None:
            st["from_cache"] += 1
        elif cache.offline or fails >= RUG_MAX_FAILS:
            body, ts = cache.read(url, STALE_OK_S if not cache.offline else None)
            if body is None:
                continue
            st["stale"] += 1
        else:
            try:
                if not bud.spend():
                    break
                body, ts = fetch(url), time.time()
                if not isinstance(body, dict) or "risks" not in body:
                    raise ValueError("unexpected answer")
                cache.write(url, body)
                fails = 0
            except Exception as e:  # noqa: BLE001
                fails += 1
                st["error"] = "%s" % type(e).__name__
                body, ts = cache.read(url, STALE_OK_S)
                if body is None:
                    continue
                st["stale"] += 1
        newest = max(newest or 0, ts or 0)
        out[m] = rug_normalise(body)
    st.update(calls=bud.calls, checked=len(out), ok=bool(out), fetched_at=newest or None)
    return out, st


# ---------------------------------------------------------------- community_reports.json (hand-curated by Sultan)
def load_reports(path):
    """Valid reviewed entries {mint: entry}. An entry without a base58 mint, a reviewer and a review date is ignored (reported in `skipped`)."""
    out, skipped = {}, []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out, skipped
    for e in (data.get("reports") if isinstance(data, dict) else None) or []:
        if not isinstance(e, dict):
            continue
        m = e.get("mint")
        if not (isinstance(m, str) and B58.match(m) and e.get("reviewed_by") and e.get("reviewed")):
            skipped.append(m if isinstance(m, str) else "?")
            continue
        links = [u for u in (e.get("links") or []) if isinstance(u, str) and re.match(r"^https?://", u)][:5]
        out[m] = {"mint": m, "imitates": str(e.get("imitates") or "")[:40], "reason": str(e.get("reason") or "")[:300],
                  "links": links, "reviewed": str(e["reviewed"])[:10], "reviewed_by": str(e["reviewed_by"])[:40],
                  "issue": e.get("issue") if isinstance(e.get("issue"), str) and e["issue"].startswith("https://") else None}
    return out, skipped


# ---------------------------------------------------------------- chips
def chips_for(mint, jup=None, rug=None, listed=None, report=None):
    """The information chips for one mint. level: pos (a list says yes) | info | note (not on a list) | flag (a source or reviewer raised it)."""
    c = []
    if listed:   # `listed` is the set of Solana mints on CoinGecko's coin list; empty/None = list not available this run
        if mint in listed:
            c.append({"source": "coingecko", "level": "pos", "text": "CoinGecko: on the coin list",
                      "detail": "This mint is on CoinGecko's coin list for Solana."})
        else:
            c.append({"source": "coingecko", "level": "note", "text": "Not on CoinGecko's coin list",
                      "detail": "CoinGecko's coin list does not include this mint. Many new real tokens are not listed yet."})
    if jup is not None:
        if jup["verified"]:
            c.append({"source": "jupiter", "level": "pos", "text": "Jupiter: verified", "url": JUP_DOC,
                      "detail": "Jupiter marks this token verified (tags: %s)." % ", ".join(jup["tags"])})
        else:
            c.append({"source": "jupiter", "level": "note", "text": "Not on Jupiter verified list", "url": JUP_DOC,
                      "detail": "Jupiter's Token API does not mark this token verified (tags: %s)." % (", ".join(jup["tags"]) or "none")})
        if jup["sus"]:
            c.append({"source": "jupiter", "level": "flag", "text": "Jupiter: audit flags it suspicious", "url": JUP_DOC,
                      "detail": "Jupiter's audit data has isSus = true for this token."})
    if rug is not None and rug.get("level"):
        names = "; ".join("%s (%s)" % (r["name"], r["level"]) for r in rug["risks"][:3]) or "no risks listed"
        c.append({"source": "rugcheck", "level": {"good": "info", "warning": "note", "danger": "flag"}[rug["level"]],
                  "text": "RugCheck: " + rug["level"], "url": RUG_PAGE % mint,
                  "detail": "RugCheck risk score %s (normalised %s; higher is riskier). %s." % (rug["score"], rug["norm"], names)})
    if report:
        c.append({"source": "community", "level": "flag", "text": "Community-reported (reviewed)", "url": report.get("issue") or (report["links"][0] if report["links"] else None),
                  "detail": "Reported and reviewed by %s on %s: %s A report is not proof of wrongdoing." % (report["reviewed_by"], report["reviewed"], report["reason"] or "no reason given.")})
    return c


SNAPSHOT = "snapshot.json"


def load_snapshot(directory):
    """Demo mode: a recorded {"jupiter": {mint: normalised}, "rugcheck": {...}, "status": {...}} (real answers saved on the date in `status`)."""
    try:
        with open(os.path.join(directory, SNAPSHOT), encoding="utf-8") as f:
            d = json.load(f)
        return d.get("jupiter") or {}, d.get("rugcheck") or {}, d.get("status") or {}
    except (OSError, ValueError):
        return None


def save_snapshot(directory, jup, rug, sources):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, SNAPSHOT), "w", encoding="utf-8") as f:
        json.dump({"jupiter": jup, "rugcheck": rug, "status": sources}, f, indent=1, sort_keys=True)


def pick_rug_targets(rows, looks, trust_keys=(), limit=RUG_MAX_TOKENS):
    """Who gets a RugCheck lookup: SOL/USDC/USDT, then lookalikes, then the on-chain checked tokens, then the largest gaps."""
    order = list(CORE) + [x["address"] for x in looks] + list(trust_keys) + [r["address"] for r in rows]
    return list(dict.fromkeys(a for a in order if a))[:limit]


def build(rows, looks, listed=None, trust_keys=(), cache_dir=None, offline=False, reports_path=None, enabled=True,
          fetch=http_get_json, sleep=time.sleep, log=print):
    """-> (outside {mint: {"chips": [...]}}, meta {"sources": {...}, "reports": n}). Never raises."""
    allm = list(dict.fromkeys([r["address"] for r in rows] + [x["address"] for x in looks]))
    jup, rug, sources = {}, {}, {}
    snap = load_snapshot(cache_dir) if (enabled and cache_dir and offline) else None
    if snap is not None:
        jup, rug, sources = snap
        log("Outside lists: recorded answers (demo); Jupiter %d, RugCheck %d tokens" % (len(jup), len(rug)))
    elif enabled and cache_dir:
        cache = Cache(cache_dir, offline=offline)
        try:
            jup, sources["jupiter"] = fetch_jupiter(allm, cache, fetch, sleep)
        except Exception as e:  # noqa: BLE001
            sources["jupiter"] = _status(error=type(e).__name__)
        try:
            rug, sources["rugcheck"] = fetch_rugcheck(pick_rug_targets(rows, looks, trust_keys), cache, fetch, sleep)
        except Exception as e:  # noqa: BLE001
            sources["rugcheck"] = _status(error=type(e).__name__)
        for k, s in sources.items():
            log("Outside list %s: %s (%d checked, %d calls, %d cached, %d stale)%s" % (
                k, "ok" if s["ok"] else "unavailable", s["checked"], s["calls"], s["from_cache"], s["stale"],
                "" if not s["error"] else " [" + s["error"] + "]"))
    reports, skipped = load_reports(reports_path) if reports_path else ({}, [])
    if skipped:
        log("community_reports.json: %d entr%s ignored (needs a valid mint, reviewed_by and reviewed)" % (len(skipped), "y" if len(skipped) == 1 else "ies"))
    outside = {}
    for m in allm + [m for m in reports if m not in allm]:
        ch = chips_for(m, jup.get(m), rug.get(m), listed, reports.get(m))
        if ch:
            outside[m] = {"chips": ch}
    sources["coingecko"] = _status(ok=bool(listed), checked=len(allm) if listed else 0)
    return outside, {"sources": sources, "reports": len(reports)}
