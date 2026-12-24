"""DP51 (S124): the helper reads maps, scripts and pictures on several threads, and hands over the same as with one."""

import _repo  # noqa: F401

import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from unittest import mock

import reader_standin
from datapiler import devkit_helper as helper

MAPS = [12000000 + 100 * k for k in range(700)]
THERE = {str(n): {"answer": 4 if k % 9 == 8 else 0, "places": [] if k % 9 == 8 else [
    [2, 1230, n + j, 9101 + j, None, float(j), 0.5, -1.0] for j in range(k % 5)]} for k, n in enumerate(MAPS) if k % 3 == 0}
BODIES = {str(n): {"bodies": [[1000 + k, 9101, 2, [5000, 0, 0, 0, 0, 0, 0, 0]]], "characters": 3}
          for k, n in enumerate(MAPS) if k % 50 == 0}
SWITCH = [0, 700, 1, 0, 1, 1, [3443, *[0] * 7], [1, *[0] * 7], [0] * 8]
SCRIPTS = {str(n): {"switches": [[body, *SWITCH[1:]] for body in (1000 + k, 5000, 99)],
                    "flags": [[3443, 700, 1, 0, 5, 3443, 3443]], "fights": [[1, 3, 700, n % 1000, 5, 0]]}
           for k, n in enumerate(MAPS) if k % 7 == 0}
TALKS = {str(n): {"steps": [[712000000 + k, *([0] * 8)], [712000000 + k, 1, 3443, 1, 1, 1, 3463, 1, 0]]}
         for k, n in enumerate(MAPS) if k % 11 == 0}
PLAN = {"tables": {}, "maps": THERE, "bodies": BODIES, "scripts": SCRIPTS, "talks": TALKS, "side": 4,
        "masks": [[0, 1, x, y, 1, 3] for x in range(9) for y in range(7)],
        "tiles": {"0/1/%d/%d/3" % (x, y): [x, y, 9, 255] if (x + y) % 6 else 4 for x in range(9) for y in range(7)}}
ASKS = {"maps": {"maps": MAPS, "types": 4}, "fights": {"scripts": MAPS}, "flags": {"scripts": MAPS, "flags": [3443]},
        "talks": {"talks": MAPS, "flags": [3443]},
        "switches": {"scripts": [helper.NO_MAP, *MAPS], "characters": [9101]},
        "pictures": {"sheet": 0, "level": 1, "shrink": 1, "pieces": "all", "whole": True}}


class HelperThreadsTest(unittest.TestCase):
    def setUp(self):
        self.old = helper._load
        self.addCleanup(lambda: setattr(helper, "_load", self.old))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.exe = Path(folder.name, "eldenring.exe")
        self.exe.write_bytes(b"MZ")

    def read(self, ask: dict, plan: dict = PLAN, **more) -> tuple[bytes, dict]:
        """What goes out, less how many threads there were, and the step that says so."""
        reader_standin.play(helper, plan)
        stream = io.BytesIO()
        helper.read(dict(ask, library="x", executable=str(self.exe), **more), helper._Out(stream))
        data, out, opened = stream.getvalue(), b"", {}
        while data:
            kind, size = helper.HEAD.unpack_from(data)
            frame, data = data[helper.HEAD.size:helper.HEAD.size + size], data[helper.HEAD.size + size:]
            if kind == b"J" and json.loads(frame)["step"] == "open":
                opened = json.loads(frame)
                continue
            out += helper.HEAD.pack(kind, size) + frame
        return out, opened

    def test_the_same_goes_out_in_the_same_order(self):
        for name, ask in ASKS.items():
            with self.subTest(name):
                one, opened = self.read(ask)
                self.assertEqual(opened["threads"], 1)
                self.assertGreater(len(one), 2000)
                for workers in (2, 7, 16):
                    many, opened = self.read(ask, workers=workers)
                    self.assertEqual(opened["threads"], workers)
                    self.assertEqual(many, one)

    def test_the_games_are_opened_and_closed_as_many_times(self):
        calls = []

        class Counted(reader_standin.Library):
            def en_dk_open_again(self, game, again):
                calls.append("again")
                return super().en_dk_open_again(game, again)

            def en_dk_close(self, game):
                calls.append("closed")
                return super().en_dk_close(game)

        reader_standin.play(helper, PLAN)
        helper._load = lambda path: Counted(dict(PLAN, games=5))        # the library gives no more than five
        out = helper._Out(io.BytesIO())
        helper.read(dict(ASKS["maps"], library="x", executable=str(self.exe), workers=9), out)
        self.assertEqual((calls.count("again"), calls.count("closed")), (5, 5))
        self.assertIn(b'"threads": 5', out.stream.getvalue())
        calls.clear()                                                   # and one is enough for what is read whole
        helper.read({"language": "engus", "library": "x", "executable": str(self.exe), "workers": 9}, out)
        self.assertEqual(calls, ["closed"])

    def test_threads_read_at_the_same_time_and_none_runs_far_ahead(self):
        lock, now, most, begun, handed = threading.Lock(), [0], [0], [0], [0]
        ahead = []

        def made(game):
            def one(things):
                with lock:
                    now[0] += 1
                    begun[0] += len(things)
                    most[0] = max(most[0], now[0])
                    ahead.append(begun[0] - handed[0])
                time.sleep(0.0005)
                with lock:
                    now[0] -= 1
                return [(game, thing) for thing in things]
            return one

        got = []

        def hand(x):
            handed[0] += 1
            got.append(x)

        helper._each([1, 2, 3, 4], range(400), 3, made, hand)
        self.assertEqual([thing for _, thing in got], list(range(400)))
        self.assertEqual({game for game, _ in got}, {1, 2, 3, 4})
        self.assertEqual(most[0], 4)
        self.assertLessEqual(max(ahead), (helper.AHEAD * 4 + 1) * 3)

    def test_a_fault_in_one_thread_ends_the_reading(self):
        done = []

        def made(game):
            def one(things):
                if 50 in things:
                    raise MemoryError
                done.extend(things)
                return things
            return one

        got = []
        with self.assertRaises(MemoryError):
            helper._each([1, 2, 3], range(10_000), 2, made, got.append)
        self.assertEqual(got, list(range(50)))
        self.assertLess(len(done), 1000)                                # what nobody waits for isn't read

    def test_what_a_callback_raises_is_not_lost(self):
        for workers in (1, 4):
            with mock.patch.object(helper.ctypes, "string_at", side_effect=RecursionError):
                with self.assertRaises(RecursionError):
                    self.read(ASKS["maps"], workers=workers)

    def test_a_number_of_threads_is_bounded(self):
        _, opened = self.read(ASKS["pictures"], plan=dict(PLAN, games=10_000), workers=10_000)
        self.assertEqual(opened["threads"], helper.WORKERS_MOST)


if __name__ == "__main__":
    unittest.main()
