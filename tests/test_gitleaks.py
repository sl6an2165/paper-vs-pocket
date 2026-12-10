"""The gitleaks allowlist (.gitleaks.toml) only lets Solana addresses in pubkey JSON fields through; real secrets are still caught.
Run: python3 tests/test_gitleaks.py   (the scan test needs a gitleaks binary: $GITLEAKS or `gitleaks` on PATH; it is skipped otherwise)"""
import json, os, random, re, shutil, string, subprocess, sys, tempfile, tomllib, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def cfg():
    with open(os.path.join(ROOT, ".gitleaks.toml"), "rb") as f:
        return tomllib.load(f)


def fakes(seed=7):
    """Made-up values in the shape of real secrets (never real keys), built at run time so nothing secret-shaped is committed."""
    r = random.Random(seed)
    pick = lambda chars, n: "".join(r.choice(chars) for _ in range(n))  # noqa: E731
    uuid = "-".join(pick(string.ascii_lowercase + string.digits, n) for n in (8, 4, 4, 4, 12))
    return {"address": pick(B58, 44), "ghp": "ghp_" + pick(string.ascii_letters + string.digits, 36), "uuid": uuid,
            "b58key": pick(B58, 40), "solsecret": pick(B58, 88)}


class Config(unittest.TestCase):
    def test_every_default_rule_stays_on(self):
        c = cfg()
        self.assertTrue(c["extend"]["useDefault"])
        # The only added rule is the URL-query API key one (11 Dec 2026); no default rule is redefined or switched off.
        self.assertEqual([r["id"] for r in c.get("rules", [])], ["url-query-api-key"])
        self.assertNotIn("paths", c["allowlist"])           # no file is skipped as a whole
        self.assertEqual(c["allowlist"]["regexTarget"], "match")
        self.assertEqual(len(c["allowlist"]["regexes"]), 1)  # the one Solana-address entry, nothing added to hide keys

    def test_every_spelling_the_regex_matches_is_a_keyword(self):
        # gitleaks runs a rule only on text that contains one of its keywords, so a spelling missing here is never checked (f11: apikey=)
        (rule,) = [r for r in cfg()["rules"] if r["id"] == "url-query-api-key"]
        self.assertEqual(sorted(rule["keywords"]), sorted("api" + sep + "key=" for sep in ("-", "_", "")))

    def test_the_url_query_api_key_rule_catches_helius_style_urls_and_not_placeholders(self):
        rx = re.compile([r for r in cfg()["rules"] if r["id"] == "url-query-api-key"][0]["regex"])
        key = "".join(["01234567", "89abcdef", "0123"])          # made up, assembled at run time
        q = "?" + "-".join(["api", "key"]) + "="
        self.assertTrue(rx.search("https://mainnet.helius-rpc.com/" + q + key))
        self.assertTrue(rx.search("https://x.example/" + q.replace("?", "&") + key))
        self.assertTrue(rx.search("https://x.example/" + q.replace("-", "") + key))   # ?apikey=
        for ok_text in ("https://x.example/" + q + "<your key>", "https://x.example/" + q + "abc", "x-cg-demo-api-key: something", "api-key"):
            self.assertIsNone(rx.search(ok_text), ok_text)

    def test_the_pattern_only_allows_address_fields(self):
        (rx,) = [re.compile(x) for x in cfg()["allowlist"]["regexes"]]
        f = fakes()
        self.assertTrue(rx.search('pubkey":"%s"' % f["address"]))
        self.assertTrue(rx.search('key":"%s' % f["address"][:17]))            # a match cut short by the scanner
        for bad in ('api_key":"%s"' % f["b58key"], 'secret_key":"%s"' % f["solsecret"], 'pubkey":"%s"' % f["solsecret"],
                    'pubkey":"%s"' % f["uuid"], 'pubkey":"%s"' % f["ghp"], 'api_key = "%s"' % f["address"]):
            self.assertIsNone(rx.search(bad), bad[:12])


def gitleaks():
    g = os.environ.get("GITLEAKS") or shutil.which("gitleaks")
    return g if g and os.path.exists(g) else None


@unittest.skipUnless(gitleaks(), "no gitleaks binary (set GITLEAKS=/path/to/gitleaks)")
class Scan(unittest.TestCase):
    def scan(self, src):
        rep = os.path.join(tempfile.mkdtemp(), "r.json")
        subprocess.run([gitleaks(), "detect", "--no-git", "--source", src, "--config", os.path.join(ROOT, ".gitleaks.toml"),
                        "--redact", "--no-banner", "--exit-code", "0", "-r", rep], capture_output=True, check=True)
        with open(rep) as fh:
            return sorted((os.path.basename(x["File"]), x["RuleID"]) for x in json.load(fh))

    def test_fake_keys_are_still_caught(self):
        f, d = fakes(), tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "fixtures", "recorded"))
        os.makedirs(os.path.join(d, "src"))
        r = random.Random(3)
        with open(os.path.join(d, "fixtures", "recorded", "rpc_aaaa.json"), "w") as fh:       # addresses only: allowed
            json.dump({"result": {"value": [{"pubkey": "".join(r.choice(B58) for _ in range(44))} for _ in range(30)]}}, fh, separators=(",", ":"))
        with open(os.path.join(d, "fixtures", "recorded", "rpc_bbbb.json"), "w") as fh:       # secrets hidden in an RPC fixture: caught
            json.dump({"result": {"value": [{"pubkey": f["address"]}]}, "note": "token " + f["ghp"], "api_key": f["uuid"]}, fh, separators=(",", ":"))
        with open(os.path.join(d, "src", "settings.py"), "w") as fh:
            fh.write('api_key = "%s"\nhelius_api_key = "%s"\n' % (f["address"], f["uuid"]))
        with open(os.path.join(d, "src", "cfg.json"), "w") as fh:
            json.dump({"api_key": f["b58key"]}, fh, separators=(",", ":"))
        with open(os.path.join(d, "src", "wallet.json"), "w") as fh:
            json.dump({"secret_key": f["solsecret"]}, fh, separators=(",", ":"))
        got = self.scan(d)
        self.assertNotIn(("rpc_aaaa.json", "generic-api-key"), got)
        self.assertIn(("rpc_bbbb.json", "github-pat"), got)
        self.assertIn(("rpc_bbbb.json", "generic-api-key"), got)
        self.assertEqual(got.count(("settings.py", "generic-api-key")), 2)
        self.assertIn(("cfg.json", "generic-api-key"), got)
        self.assertIn(("wallet.json", "generic-api-key"), got)

    def test_url_query_keys_are_caught_in_every_spelling(self):
        d = tempfile.mkdtemp()
        key = "".join(["01234567", "89abcdef", "0123"])          # made up, assembled at run time
        for i, sep in enumerate(("-", "_", "")):
            with open(os.path.join(d, "rpc%d.txt" % i), "w") as fh:
                fh.write("RPC=https://rpc.example/?api" + sep + "key=" + key + "\n")
        got = self.scan(d)
        for i in range(3):
            self.assertIn(("rpc%d.txt" % i, "url-query-api-key"), got)

    def test_the_repo_scans_clean(self):
        # what git would commit: tracked files plus new files not ignored. Ignored local files (cache_data/ with a saved CoinGecko coins
        # list after `make live`, node_modules/, reports) are not the repo, and a plain directory scan would flag them.
        files = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                               capture_output=True, check=True).stdout.decode("utf-8").split("\0")
        d = tempfile.mkdtemp()
        for f in filter(None, files):
            src = os.path.join(ROOT, f)
            if os.path.isfile(src):
                os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
                shutil.copyfile(src, os.path.join(d, f))
        self.assertGreater(len(os.listdir(d)), 10)
        self.assertEqual(self.scan(d), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
