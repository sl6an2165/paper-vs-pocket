"""Outside lists (outside.py): chips, caps, caching, fallbacks, community reports, and that nothing here changes a score.
Run: python3 tests/test_outside.py (no key, no network: every fetch is injected)."""
import copy, json, os, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import outside as ob  # noqa: E402
import page  # noqa: E402
import pvp  # noqa: E402
import trustmeter  # noqa: E402

SOL, USDC, USDT = ob.CORE
FAKE = "6FUsoDDeG9gUY5taoYoMdhU8hDR2BdDS6oy5GogAuJjD"


def mint(i):
    """A 44-character base58 string, different for every i."""
    return ("Mint" + "".join("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"[int(d)] for d in "%040d" % i))[:44]


def jup_tok(m, verified=True, sus=False):
    return {"id": m, "isVerified": verified, "tags": ["verified"] if verified else [], "audit": {"isSus": sus}, "organicScoreLabel": "high"}


def rug_body(score=1):
    return {"score": score, "score_normalised": 1, "risks": [{"name": "Mutable metadata", "level": "warn", "value": "x"}], "lpLockedPct": 0}


class Net:
    """A fake fetch that records calls and can fail."""
    def __init__(self, fail=False, verified=True, sus=False, score=1):
        self.urls, self.fail, self.verified, self.sus, self.score = [], fail, verified, sus, score

    def __call__(self, url, **k):
        self.urls.append(url)
        if self.fail:
            raise OSError("down")
        if url.startswith(ob.JUP_URL):
            return [jup_tok(m, self.verified, self.sus) for m in url.split("query=")[1].split(",")]
        return rug_body(self.score)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class T(unittest.TestCase):
    def cache(self, offline=False, clock=None):
        return ob.Cache(tempfile.mkdtemp(), offline=offline, now=clock or Clock())

    # ---- bands and normalisation
    def test_rugcheck_bands(self):
        self.assertEqual([ob.rug_level(x) for x in (0, 999, 1000, 5000, 5001, None)], ["good", "good", "warning", "warning", "danger", None])

    def test_normalisers(self):
        j = ob.jup_normalise(jup_tok("x", verified=False, sus=True))
        self.assertEqual((j["verified"], j["sus"]), (False, True))
        r = ob.rug_normalise(rug_body(6000))
        self.assertEqual((r["score"], r["level"], r["risks"][0]["name"]), (6000, "danger", "Mutable metadata"))

    # ---- chips
    def test_chips_name_their_source_and_carry_no_points(self):
        ch = ob.chips_for(FAKE, ob.jup_normalise(jup_tok(FAKE, False, True)), ob.rug_normalise(rug_body(9000)), {SOL})
        texts = [c["text"] for c in ch]
        self.assertEqual(texts, ["Not on CoinGecko's coin list", "Not on Jupiter verified list", "Jupiter: audit flags it suspicious", "RugCheck: danger"])
        for c in ch:
            self.assertNotIn("points", c)
            self.assertNotRegex(c["text"] + c["detail"], r"(?i)\b(safe|buy|avoid|sell now)\b")

    def test_good_chips(self):
        ch = ob.chips_for(SOL, ob.jup_normalise(jup_tok(SOL)), ob.rug_normalise(rug_body(1)), {SOL})
        self.assertEqual([c["text"] for c in ch], ["CoinGecko: on the coin list", "Jupiter: verified", "RugCheck: good"])

    def test_no_chip_for_a_missing_source(self):
        self.assertEqual(ob.chips_for(SOL, None, None, None, None), [])
        self.assertEqual([c["source"] for c in ob.chips_for(SOL, ob.jup_normalise(jup_tok(SOL)), None, set())], ["jupiter"])

    # ---- Jupiter fetch: batching, cap, cache, fallback
    def test_jupiter_batches_caps_and_caches(self):
        ms = [mint(i) for i in range(150)]
        net, c, naps = Net(), self.cache(), []
        out, st = ob.fetch_jupiter(ms, c, net, naps.append)
        self.assertEqual((len(out), st["calls"], st["ok"], len(net.urls)), (150, 2, True, 2))
        self.assertTrue(all(w >= 0 for w in naps))
        out2, st2 = ob.fetch_jupiter(ms, c, net, naps.append)       # same data again: all from cache, zero calls
        self.assertEqual((len(out2), st2["calls"], st2["from_cache"], len(net.urls)), (150, 0, 2, 2))
        net3 = Net()
        out3, st3 = ob.fetch_jupiter([mint(i) for i in range(500)], self.cache(), net3, lambda s: None)
        self.assertEqual((len(net3.urls), len(out3)), (ob.JUP_MAX_CALLS, ob.JUP_BATCH * ob.JUP_MAX_CALLS))

    def test_jupiter_failure_is_quiet_and_stale_is_used(self):
        ms = [mint(i) for i in range(5)]
        clock = Clock()
        c = self.cache(clock=clock)
        ob.fetch_jupiter(ms, c, Net(), lambda s: None)
        clock.t += ob.TTL_S + 10                                     # expired but inside the 7-day stale window
        out, st = ob.fetch_jupiter(ms, c, Net(fail=True), lambda s: None)
        self.assertEqual((len(out), st["stale"], st["ok"]), (5, 1, True))
        clock.t += ob.STALE_OK_S + 10                                # too old: nothing, and no exception
        out, st = ob.fetch_jupiter(ms, c, Net(fail=True), lambda s: None)
        self.assertEqual((out, st["ok"], st["error"]), ({}, False, "OSError"))

    def test_jupiter_rejects_junk_answers(self):
        out, st = ob.fetch_jupiter([mint(1)], self.cache(), lambda u, **k: {"error": "x"}, lambda s: None)
        self.assertEqual((out, st["ok"]), ({}, False))

    # ---- RugCheck fetch: cap, spacing, stop after repeated failures
    def test_rugcheck_cap_and_spacing(self):
        ms = [mint(i) for i in range(40)]
        net, naps = Net(), []
        out, st = ob.fetch_rugcheck(ms, self.cache(), net, naps.append)
        self.assertEqual((len(net.urls), len(out), st["calls"]), (ob.RUG_MAX_TOKENS, ob.RUG_MAX_TOKENS, ob.RUG_MAX_TOKENS))
        self.assertEqual(len(naps), ob.RUG_MAX_TOKENS - 1)            # a pause before every call but the first
        self.assertTrue(all(0 < w <= ob.RUG_GAP_S for w in naps))

    def test_rugcheck_stops_after_consecutive_failures(self):
        net = Net(fail=True)
        out, st = ob.fetch_rugcheck([mint(i) for i in range(20)], self.cache(), net, lambda s: None)
        self.assertEqual((out, len(net.urls), st["ok"]), ({}, ob.RUG_MAX_FAILS, False))

    def test_rugcheck_cache_ttl(self):
        clock, ms = Clock(), [mint(1), mint(2)]
        c, net = self.cache(clock=clock), Net()
        ob.fetch_rugcheck(ms, c, net, lambda s: None)
        ob.fetch_rugcheck(ms, c, net, lambda s: None)
        self.assertEqual(len(net.urls), 2)                            # second pass: cache
        clock.t += ob.TTL_S + 1
        ob.fetch_rugcheck(ms, c, net, lambda s: None)
        self.assertEqual(len(net.urls), 4)                            # expired: refetched

    def test_offline_never_calls(self):
        net = Net()
        out, st = ob.fetch_rugcheck([mint(1)], self.cache(offline=True), net, lambda s: None)
        self.assertEqual((out, net.urls), ({}, []))

    # ---- community reports
    def write(self, data):
        p = os.path.join(tempfile.mkdtemp(), "r.json")
        with open(p, "w") as f:
            json.dump(data, f)
        return p

    def test_repo_reports_file_is_empty_and_valid(self):
        with open(os.path.join(ROOT, "community_reports.json")) as f:
            d = json.load(f)
        self.assertEqual(d["reports"], [])
        self.assertEqual(ob.load_reports(os.path.join(ROOT, "community_reports.json")), ({}, []))

    def test_only_reviewed_entries_make_a_chip(self):
        good = {"mint": FAKE, "imitates": "USDT", "reason": "Look-alike letters.", "links": ["https://example.org/x", "javascript:alert(1)"],
                "reviewed_by": "Sultan", "reviewed": "2026-12-09", "issue": "https://github.com/sl6an2165/paper-vs-pocket/issues/1"}
        unreviewed = dict(good, mint=USDC)
        unreviewed.pop("reviewed_by")
        badmint = dict(good, mint="not a mint")
        rep, skipped = ob.load_reports(self.write({"reports": [good, unreviewed, badmint, "junk"]}))
        self.assertEqual(list(rep), [FAKE])
        self.assertEqual(len(skipped), 2)
        self.assertEqual(rep[FAKE]["links"], ["https://example.org/x"])
        out, meta = ob.build([], [{"address": FAKE}], listed=None, reports_path=self.write({"reports": [good]}), enabled=False, log=lambda *a: None)
        self.assertEqual([c["text"] for c in out[FAKE]["chips"]], ["Community-reported (reviewed)"])
        self.assertIn("not proof", out[FAKE]["chips"][0]["detail"])

    def test_missing_or_broken_reports_file(self):
        self.assertEqual(ob.load_reports("/nonexistent.json"), ({}, []))
        p = os.path.join(tempfile.mkdtemp(), "r.json")
        open(p, "w").write("{broken")
        self.assertEqual(ob.load_reports(p), ({}, []))

    # ---- build(): graceful and capped
    def test_build_never_raises_and_degrades(self):
        rows = [{"address": SOL}, {"address": mint(7)}]
        out, meta = ob.build(rows, [], listed={SOL}, cache_dir=tempfile.mkdtemp(), fetch=Net(fail=True), sleep=lambda s: None, log=lambda *a: None)
        self.assertFalse(meta["sources"]["jupiter"]["ok"])
        self.assertFalse(meta["sources"]["rugcheck"]["ok"])
        self.assertEqual([c["source"] for c in out[SOL]["chips"]], ["coingecko"])       # the free CoinGecko chip survives
        out, meta = ob.build(rows, [], listed={SOL}, cache_dir=tempfile.mkdtemp(), fetch=Net(), sleep=lambda s: None, log=lambda *a: None)
        self.assertEqual([c["source"] for c in out[SOL]["chips"]], ["coingecko", "jupiter", "rugcheck"])

    def test_build_disabled_makes_no_network_call(self):
        net = Net()
        ob.build([{"address": SOL}], [], listed={SOL}, cache_dir=tempfile.mkdtemp(), enabled=False, fetch=net, log=lambda *a: None)
        self.assertEqual(net.urls, [])

    def test_rug_targets_are_capped_and_ordered(self):
        rows = [{"address": mint(i)} for i in range(50)]
        t = ob.pick_rug_targets(rows, [{"address": FAKE}], trust_keys=[mint(3)])
        self.assertEqual(len(t), ob.RUG_MAX_TOKENS)
        self.assertEqual(t[:4], [SOL, USDC, USDT, FAKE])

    def test_demo_snapshot_fixture_loads(self):
        d = os.path.join(ROOT, "fixtures", "outside")
        jup, rug, st = ob.load_snapshot(d)
        self.assertGreaterEqual(len(jup), 50)
        self.assertTrue(jup[SOL]["verified"])
        out, meta = ob.build([{"address": SOL}], [{"address": FAKE}], listed=set(), cache_dir=d, offline=True, log=lambda *a: None)
        self.assertIn("Jupiter: verified", [c["text"] for c in out[SOL]["chips"]])

    # ---- information only: nothing in the scoring path changes
    def test_outside_never_touches_the_score(self):
        for mod in (trustmeter,):
            self.assertNotIn("outside", open(mod.__file__).read())
        with open(os.path.join(ROOT, "worker", "src", "trustmeter.js")) as f:
            self.assertNotIn("outside", f.read())
        rows = [{"address": SOL, "symbol": "SOL"}]
        before = copy.deepcopy(rows)
        ob.build(rows, [], listed={SOL}, cache_dir=tempfile.mkdtemp(), fetch=Net(sus=True, score=9999, verified=False), sleep=lambda s: None, log=lambda *a: None)
        self.assertEqual(rows, before)

    def test_page_payload_is_identical_apart_from_the_new_keys(self):
        import io, contextlib
        outs = []
        for extra in ({}, {"outside": {SOL: {"chips": ob.chips_for(SOL, ob.jup_normalise(jup_tok(SOL, False, True)), None, {FAKE})}}}):
            d = tempfile.mkdtemp()
            with contextlib.redirect_stdout(io.StringIO()):
                pvp.main(["--test", "--out", d, "--no-outside"])
            src = open(os.path.join(d, "index.html")).read()
            payload = json.loads(src.split('type="application/json">')[1].split("</script>")[0])
            payload.update(extra)
            outs.append(payload)
        a, b = outs
        self.assertEqual({k: v for k, v in a.items() if k != "outside"}, {k: v for k, v in b.items() if k != "outside"})
        for r in a["rows"]:
            self.assertEqual(trustmeter.score_for(a, r), trustmeter.score_for(b, r))

    def test_page_renders_chips_and_report_link(self):
        d = tempfile.mkdtemp()
        import io, contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            pvp.main(["--test", "--out", d, "--no-outside"])
        src = open(os.path.join(d, "index.html")).read()
        self.assertIn("template=report-fake-token.yml", src)
        self.assertIn("Report a fake", src)
        self.assertIn("Educational, not investment advice.", src)
        self.assertIn("Community-reported (reviewed)", open(os.path.join(ROOT, "METHODOLOGY.md")).read())


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
