"""Caches on disk (kvstore.py)."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path

from kopernikus import config, kvstore

HAS_MLX = importlib.util.find_spec("mlx") is not None and importlib.util.find_spec("mlx_lm") is not None


def make_cache(n_tokens: int, seed: int = 0):
    """A two-layer cache like Qwen3.5's: one attention layer, one linear-attention layer."""
    import mlx.core as mx
    from mlx_lm.models.cache import ArraysCache, KVCache
    mx.random.seed(seed)
    kv = KVCache()
    kv.update_and_fetch(mx.random.normal((1, 2, n_tokens, 16)), mx.random.normal((1, 2, n_tokens, 16)))
    lin = ArraysCache(size=2)
    lin[0] = mx.random.normal((1, 3, 32))
    lin[1] = mx.random.normal((1, 4, 8, 8))
    return [kv, lin]


@unittest.skipUnless(HAS_MLX, "needs MLX")
class KVStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._home = config.HOME
        config.HOME = Path(self.tmp.name)
        self.cfg = {"disk_cache_gb": 4}
        self.kv = kvstore.KVStore(self.cfg)
        self.key = "testmodel"

    def tearDown(self):
        config.HOME = self._home
        self.tmp.cleanup()

    def same(self, a, b):
        import mlx.core as mx
        from mlx.utils import tree_flatten
        fa = tree_flatten([c.state for c in a])
        fb = tree_flatten([c.state for c in b])
        self.assertEqual([k for k, _ in fa], [k for k, _ in fb])
        for (_, x), (_, y) in zip(fa, fb):
            if isinstance(x, mx.array):
                self.assertTrue(mx.array_equal(x, y))
            else:
                self.assertEqual(x, y)

    def test_a_saved_cache_comes_back_exactly(self):
        tokens = list(range(100, 164))
        cache = make_cache(len(tokens))
        self.assertTrue(self.kv.save(self.key, "chat1", tokens, cache))
        hit = self.kv.load(self.key, "chat1", tokens + [7, 8, 9])
        self.assertIsNotNone(hit)
        loaded, n = hit
        self.assertEqual(n, len(tokens))
        self.same(cache, loaded)
        self.assertEqual(kvstore.read_meta(self.kv.path(self.key, "chat1"))["0.format"], kvstore.FORMAT)

    def test_only_a_matching_start_counts(self):
        tokens = list(range(1, 65))
        self.kv.save(self.key, "chat1", tokens, make_cache(64))
        # the same tokens only: nothing left to read, so the file is no use (kept, though)
        self.assertIsNone(self.kv.load(self.key, "chat1", tokens, delete_stale=False))
        self.assertTrue(self.kv.path(self.key, "chat1").exists())
        # a different start: deleted
        self.assertIsNone(self.kv.load(self.key, "chat1", [0] + tokens))
        self.assertFalse(self.kv.path(self.key, "chat1").exists())

    def test_exact_match_for_the_shared_prefix(self):
        prefix = list(range(10, 42))
        name = kvstore.base_name(prefix)
        self.kv.save(self.key, name, prefix, make_cache(32))
        self.assertIsNotNone(self.kv.load(self.key, name, prefix, exact=True))
        self.assertNotEqual(name, kvstore.base_name(prefix[:-1]))

    def test_a_shorter_file_than_what_we_have_is_left_alone(self):
        tokens = list(range(1, 65))
        self.kv.save(self.key, "chat1", tokens, make_cache(64))
        self.assertIsNone(self.kv.load(self.key, "chat1", tokens + [1], longer_than=64))
        self.assertTrue(self.kv.path(self.key, "chat1").exists())

    def test_a_damaged_file_is_a_miss_and_is_deleted(self):
        path = self.kv.path(self.key, "chat1")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\x10\x00\x00\x00\x00\x00\x00\x00not json at all!")
        self.assertIsNone(self.kv.load(self.key, "chat1", [1, 2, 3]))
        self.assertFalse(path.exists())

    def test_files_stay_within_the_budget(self):
        sizes = []
        for i in range(4):
            self.kv.save(self.key, f"chat{i}", list(range(1, 2049)), make_cache(2048, seed=i))
            sizes.append(self.kv.path(self.key, f"chat{i}").stat().st_size)
            t = time.time() - 100 + i * 10
            os.utime(self.kv.path(self.key, f"chat{i}"), (t, t))
        self.cfg["disk_cache_gb"] = (sizes[0] * 2.5) / 2**30     # room for two files
        self.kv.trim()
        left = sorted(p.stem for _, _, p in self.kv.files())
        self.assertEqual(left, ["chat2", "chat3"])               # the newest stay

    def test_off_means_no_files(self):
        self.cfg["disk_cache_gb"] = 0
        self.assertFalse(self.kv.save(self.key, "chat1", [1, 2], make_cache(2)))
        self.assertEqual(self.kv.usage(), {"bytes": 0, "files": 0})

    def test_forget_and_clear(self):
        self.kv.save(self.key, "chat1", [1, 2, 3], make_cache(3))
        self.kv.save("othermodel", "chat1", [1, 2, 3], make_cache(3))
        self.kv.save(self.key, "chat2", [1, 2, 3], make_cache(3))
        self.kv.forget("chat1")
        self.assertEqual([p.stem for _, _, p in self.kv.files()], ["chat2"])
        self.assertGreater(self.kv.clear(), 0)
        self.assertEqual(self.kv.usage()["files"], 0)
        self.assertFalse(any(Path(kvstore.root()).iterdir()))

    def test_leftover_temp_files_are_removed(self):
        folder = kvstore.root() / self.key
        folder.mkdir(parents=True)
        tmp = folder / f".chat1.123.tmp{kvstore.SUFFIX}"
        tmp.write_bytes(b"x")
        old = time.time() - 7200
        os.utime(tmp, (old, old))
        self.kv.files()
        self.assertFalse(tmp.exists())


if __name__ == "__main__":
    unittest.main()


class ChatFileTest(unittest.TestCase):
    """Compact chat files (store.py) and how the hub lists, converts and deletes them."""

    def setUp(self):
        import json as _json
        from tests.test_features import FakeEngine
        from kopernikus import agent as agent_mod
        from kopernikus.agents import AgentStore
        self.json = _json
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = (config.SESSIONS_DIR, config.ATTACH_DIR)
        config.SESSIONS_DIR, config.ATTACH_DIR = base / "sessions", base / "att"
        self.ws = base / "project"
        self.ws.mkdir()
        self.engine = FakeEngine(["Hello there. " * 50] * 4)
        self.dropped = []
        self.engine.drop_session = self.dropped.append
        cfg = dict(config.DEFAULTS, notify=False, auto_title=False)
        self.hub_cls = lambda: agent_mod.Hub(self.engine, cfg, AgentStore(base / "agents.json"))
        self.hub = self.hub_cls()

    def tearDown(self):
        config.SESSIONS_DIR, config.ATTACH_DIR = self._old
        self.tmp.cleanup()

    def chat(self, text="hi"):
        s = self.hub.create(str(self.ws))
        self.hub.send(s.id, text)
        t0 = time.time()
        while s.id in self.hub._runs and time.time() - t0 < 5:
            time.sleep(0.02)
        return s

    def test_chats_are_stored_compressed(self):
        from kopernikus import store
        s = self.chat()
        self.assertTrue(s.path.name.endswith(".jsonl.xz"))
        raw = self.json.dumps(s.to_json()).encode()
        self.assertEqual(s.path.read_bytes()[:6], b"\xfd7zXZ\x00")
        self.assertLess(s.path.stat().st_size, len(raw) / 2)
        self.assertEqual(store.read_meta(s.path)["raw_bytes"], len(self.json.dumps(s.to_json(), ensure_ascii=False).encode()))
        self.assertEqual(store.read(s.path)["items"], s.to_json()["items"])
        self.assertEqual(store.read_meta(s.path)["title"], s.title)

    def test_the_list_does_not_load_every_chat(self):
        ids = {self.chat(f"chat {i}").id for i in range(3)}
        fresh = self.hub_cls()                      # as after a restart
        listed = fresh.list_sessions()
        self.assertEqual({m["id"] for m in listed}, ids)
        self.assertEqual(fresh._sessions, {})       # nothing loaded just for the list
        self.assertTrue(all(m["bytes"] > 0 for m in listed))
        self.assertEqual(fresh.get(listed[0]["id"]).title, listed[0]["title"])

    def test_old_plain_json_chats_are_converted(self):
        s = self.chat("an old chat")
        data = s.to_json()
        s.path.unlink()
        legacy = config.SESSIONS_DIR / f"{s.id}.json"
        legacy.write_text(self.json.dumps(data))
        fresh = self.hub_cls()
        listed = fresh.list_sessions()
        self.assertEqual([m["title"] for m in listed], [s.title])
        self.assertFalse(legacy.exists())
        self.assertTrue((config.SESSIONS_DIR / f"{s.id}.jsonl.xz").exists())
        self.assertEqual(fresh.get(s.id).to_json()["items"], data["items"])

    def test_a_damaged_file_hides_only_that_chat_and_is_kept(self):
        good = self.chat("good")
        bad = config.SESSIONS_DIR / "abc123.jsonl.xz"
        bad.write_bytes(b"not xz at all")
        fresh = self.hub_cls()
        self.assertEqual([m["id"] for m in fresh.list_sessions()], [good.id])
        self.assertTrue(bad.exists())               # never deleted behind the user's back

    def test_rename_and_delete(self):
        from kopernikus import store
        s = self.chat()
        self.hub.update(s.id, title="Renamed chat")
        self.assertEqual(store.read_meta(s.path)["title"], "Renamed chat")
        self.assertEqual(self.hub_cls().list_sessions()[0]["title"], "Renamed chat")
        folder = config.ATTACH_DIR / s.id
        folder.mkdir(parents=True)
        (folder / "a1.png").write_bytes(b"x")
        self.hub.delete(s.id)
        self.assertFalse(s.path.exists())
        self.assertFalse(folder.exists())
        self.assertIn(s.id, self.dropped)           # its model cache (memory and disk) too
        self.assertEqual(self.hub_cls().list_sessions(), [])


class LogTest(unittest.TestCase):
    def test_a_long_log_keeps_its_end(self):
        from kopernikus.server import trim_log
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "kopernikus.log"
            log.write_bytes(b"".join(b"line %d\n" % i for i in range(200000)))
            trim_log(log, limit=100_000, keep=10_000)
            data = log.read_bytes()
            self.assertLessEqual(len(data), 10_000)
            self.assertTrue(data.endswith(b"line 199999\n"))
            self.assertTrue(data.startswith(b"line "))
            trim_log(log, limit=100_000, keep=10_000)       # small now: unchanged
            self.assertEqual(log.read_bytes(), data)

    def test_dropped_connections_stay_out_of_the_log(self):
        from kopernikus.server import Server
        for error in (ConnectionResetError(54, "Connection reset by peer"), BrokenPipeError()):
            with self.assertNoLogs("kopernikus.server", level="ERROR"):
                try:
                    raise error
                except OSError:
                    Server.handle_error(None, None, ("127.0.0.1", 5000))
        with self.assertLogs("kopernikus.server", level="ERROR") as logged:
            try:
                raise ValueError("boom")
            except ValueError:
                Server.handle_error(None, None, ("127.0.0.1", 5000))
        self.assertIn("boom", "\n".join(logged.output))
