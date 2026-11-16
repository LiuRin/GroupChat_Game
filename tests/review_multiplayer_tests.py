#!/usr/bin/env python
"""R09～R12 多人房间、画猜与麻将回归，状态及日志仅用隔离数据

用法：python tests/review_multiplayer_tests.py
"""
import json
import os
import random
import sys
import time
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scenario_tests import Alloc, H, Srv, _acc, _edit_state, base_room
from gq import playlog, rooms
from gq.auth import sign as pass_sign
from gq.games import mj as MJ
from gq.registry import GAMES


class SharedSeats(unittest.TestCase):
    def test_http_same_account_resumes_lobby_full_room_and_live_hand(self):
        sv = Srv()
        try:
            accounts = [_acc(sv, "review_seat%d" % i, "Seat%d" % i) for i in range(4)]
            for game, count in (("ddz", 3), ("mj", 4), ("liar", 4)):
                with self.subTest(game=game):
                    owner = accounts[0]
                    auth = {"pass": owner["pass"], "sig": owner["sig"], "name": owner["name"]}
                    status, created = sv.post("/api/%s/create" % game, auth)
                    self.assertEqual(status, 200, created)
                    code, token = created["room"], created["token"]
                    status, back = sv.post("/api/%s/join" % game, dict(auth, room=code))
                    self.assertEqual((status, back.get("token")), (200, token), back)
                    self.assertEqual(len(sv.read_state()[game]["rooms"][code]["players"]), 1)
                    for acc in accounts[1:count]:
                        status, joined = sv.post("/api/%s/join" % game, {
                            "room": code, "name": acc["name"], "pass": acc["pass"], "sig": acc["sig"]})
                        self.assertEqual(status, 200, joined)
                    status, back = sv.post("/api/%s/join" % game, dict(auth, room=code))
                    self.assertEqual((status, back.get("token")), (200, token), back)
                    self.assertNotIn("spectator", back)
                    status, started = sv.post("/api/%s/start" % game, {"room": code, "token": token})
                    self.assertEqual(status, 200, started)
                    before = sv.read_state()[game]["rooms"][code]
                    status, back = sv.post("/api/%s/join" % game, dict(auth, room=code))
                    self.assertEqual((status, back.get("token")), (200, token), back)
                    after = sv.read_state()[game]["rooms"][code]
                    self.assertEqual(after["hands"], before["hands"])
                    self.assertEqual(after["players"], before["players"])
        finally:
            sv.close()

    def test_http_finished_same_account_reseats_own_vacancy(self):
        sv = Srv()
        try:
            accounts = [_acc(sv, "review_end%d" % i, "End%d" % i) for i in range(4)]
            for game, count in (("ddz", 3), ("mj", 4), ("liar", 4)):
                with self.subTest(game=game):
                    owner = accounts[1]
                    auth = {"pass": owner["pass"], "sig": owner["sig"], "name": owner["name"]}
                    host = accounts[0]
                    status, created = sv.post("/api/%s/create" % game, {
                        "pass": host["pass"], "sig": host["sig"], "name": host["name"]})
                    self.assertEqual(status, 200, created)
                    code = created["room"]
                    tokens = [created["token"]]
                    for acc in accounts[1:count]:
                        status, joined = sv.post("/api/%s/join" % game, {
                            "room": code, "pass": acc["pass"], "sig": acc["sig"], "name": acc["name"]})
                        self.assertEqual(status, 200, joined)
                        tokens.append(joined["token"])
                    self.assertEqual(sv.post("/api/%s/start" % game, {
                        "room": code, "token": tokens[0]})[0], 200)
                    _edit_state(sv, lambda data: data[game]["rooms"][code].update(phase="over"))
                    for token in tokens[:2]:
                        self.assertEqual(sv.post("/api/room/leave", {
                            "game": game, "room": code, "token": token})[0], 200)
                    status, back = sv.post("/api/%s/join" % game, dict(auth, room=code))
                    self.assertEqual(status, 200, back)
                    self.assertNotIn("spectator", back)
                    new_token = back["token"]
                    self.assertNotEqual(new_token, tokens[1])
                    after = sv.read_state()[game]["rooms"][code]
                    self.assertEqual(len(after["players"]), count)
                    self.assertTrue(after["players"][0]["left"])
                    self.assertEqual(after["players"][1]["token"], new_token)
                    self.assertFalse(after["players"][1].get("left"))
                    self.assertEqual(sum(p.get("pass") == owner["pass"] for p in after["players"]), 1)
                    self.assertEqual(sv.post("/api/room/leave", {
                        "game": game, "room": code, "token": new_token})[0], 200)
                    status, back = sv.post("/api/%s/join" % game, {
                        "name": owner["name"], "room": code, "token": new_token})
                    self.assertEqual(status, 200, back)
                    self.assertNotIn("spectator", back)
                    self.assertNotEqual(back["token"], new_token)
                    after = sv.read_state()[game]["rooms"][code]
                    self.assertEqual(after["players"][1]["pass"], owner["pass"])
        finally:
            sv.close()

    def test_expired_lobby_pass_resumes_in_place_and_rejects_bad_signature(self):
        pid = "review-seat-owner"
        token = "old-seat"
        room = MJ.mj_room("9998", token, "Owner", pid)
        room["players"].append({"token": "other", "pass": "other", "name": "Other", "score": 0})
        room["players"][0].update(left=True, grace_until=time.time() - 1, was_host=True)
        data = {"mj": {"rooms": {"9998": room}}, "passes": {}}
        with patch.multiple(rooms, load_state=lambda: data, save_state=lambda d: None):
            bad = H()
            GAMES["mj"]["routes"]["join"](bad, {
                "room": "9998", "name": "Impostor", "pass": pid, "sig": "bad"})
            self.assertNotEqual(bad.resp[1].get("token"), token)
            self.assertTrue(room["players"][0]["left"])
            before = len(room["players"])
            good = H()
            GAMES["mj"]["routes"]["join"](good, {
                "room": "9998", "name": "Owner", "pass": pid, "sig": pass_sign(pid)})
        self.assertEqual(good.resp[0], 200)
        new_token = good.resp[1]["token"]
        self.assertNotEqual(new_token, token)
        self.assertEqual(len(room["players"]), before)
        self.assertEqual(room["players"][0]["token"], new_token)
        self.assertEqual(room["host"], new_token)
        self.assertFalse(room["players"][0].get("left"))

    def test_expired_live_pass_resumes_original_hand_and_token(self):
        pid = "review-live-owner"
        room = base_room(("t0", "t1", "t2", "t3"), "9997")
        room["players"][0].update({"pass": pid, "left": True, "grace_until": time.time() - 1})
        room["hands"]["t0"] = list(range(13))
        data = {"mj": {"rooms": {"9997": room}}, "passes": {}}
        h = H()
        with patch.multiple(rooms, load_state=lambda: data, save_state=lambda d: None):
            GAMES["mj"]["routes"]["join"](h, {
                "room": "9997", "name": "Owner", "pass": pid, "sig": pass_sign(pid)})
        self.assertEqual((h.resp[0], h.resp[1].get("token")), (200, "t0"))
        self.assertEqual(room["hands"]["t0"], list(range(13)))
        self.assertEqual(len(room["players"]), 4)
        self.assertFalse(room["players"][0].get("left"))


class DrawRound(unittest.TestCase):
    def test_http_departed_hit_does_not_replace_active_guesser(self):
        sv = Srv()
        try:
            accounts = [_acc(sv, "review_draw%d" % i, "Draw%d" % i) for i in range(4)]
            status, created = sv.post("/api/draw/create", {
                "name": accounts[0]["name"], "pass": accounts[0]["pass"], "sig": accounts[0]["sig"]})
            self.assertEqual(status, 200)
            code, tokens = created["room"], [created["token"]]
            for acc in accounts[1:]:
                status, joined = sv.post("/api/draw/join", {
                    "room": code, "name": acc["name"], "pass": acc["pass"], "sig": acc["sig"]})
                self.assertEqual(status, 200, joined)
                tokens.append(joined["token"])
            self.assertEqual(sv.post("/api/draw/start", {"room": code, "token": tokens[0]})[0], 200)
            self.assertEqual(sv.post("/api/draw/word", {"room": code, "token": tokens[0], "word": "猫"})[0], 200)
            self.assertEqual(sv.post("/api/draw/guess", {"room": code, "token": tokens[1], "text": "猫"})[0], 200)
            self.assertEqual(sv.post("/api/room/leave", {"game": "draw", "room": code, "token": tokens[1]})[0], 200)
            self.assertEqual(sv.post("/api/draw/guess", {"room": code, "token": tokens[2], "text": "猫"})[0], 200)
            room = sv.read_state()["draw"]["rooms"][code]
            self.assertEqual(room["phase"], "draw")
            status, view = sv.get("/api/draw/state?room=%s&token=%s" % (code, tokens[3]))
            self.assertEqual(status, 200)
            self.assertFalse(view["state"].get("word"))
            self.assertEqual(sv.post("/api/draw/guess", {"room": code, "token": tokens[3], "text": "猫"})[0], 200)
            self.assertEqual(sv.read_state()["draw"]["rooms"][code]["phase"], "reveal")
        finally:
            sv.close()


class MahjongRules(unittest.TestCase):
    def setUp(self):
        self.log_db = playlog.DB
        playlog.DB = ":memory:"

    def tearDown(self):
        playlog.DB = self.log_db

    def called_wait(self, kind):
        al = Alloc()
        room = base_room(("t0", "t1", "t2", "t3"))
        tile = al.take(2)[0]
        room["hands"]["t0"] = al.hand([3, 4, 9, 10, 11, 12, 13, 14, 15, 16, 17, 28, 28])
        types = [0, 1] if kind == "chi" else [2] * (3 if kind == "kan" else 2)
        taken = al.hand(types)
        room["hands"]["t1"] = taken + al.hand([20, 21, 23, 24, 26, 27, 30])
        room["rivers"]["t0"] = [{"t": tile, "riichi": False}]
        room["deadwall"] = al.free(14)
        room["wall"] = al.free(136 - len(al.used))
        room["phase"] = "call"
        room["pending"] = {"tile": tile, "from": 0, "offers": {1: [kind]}, "deadline": time.time() + 8}
        return room, tile, taken

    def test_called_discard_stays_furiten_and_physical_tiles_do_not_duplicate(self):
        for kind in ("chi", "pon", "kan"):
            with self.subTest(kind=kind):
                room, tile, taken = self.called_wait(kind)
                self.assertTrue(MJ.mj_furiten_block(room, "t0", 0))
                before = self.physical_tiles(room)
                self.assertEqual(len(before), 136)
                self.assertIsNone(MJ.mj_do_call(room, {}, room["players"][1], kind, taken, time.time()))
                self.assertEqual(room["rivers"]["t0"], [])
                self.assertEqual(room["melds"]["t1"][0]["called"], tile)
                self.assertCountEqual(self.physical_tiles(room), before)
                self.assertEqual(len(set(self.physical_tiles(room))), len(before))
                room = json.loads(json.dumps(room))
                self.assertTrue(MJ.mj_furiten_block(room, "t0", 0))
                self.assertNotIn("ron", MJ.mj_claims_for(room, tile + 1, 2).get(0, []))
                view = MJ.mj_view(room, room["code"], "t0", time.time(), data={"passes": {}})
                self.assertEqual(view["seats"][0]["river"], [])
                self.assertNotIn("called", view["seats"][1]["melds"][0])
                MJ.mj_deal_hand(room, time.time(), random.Random(1))
                self.assertFalse(MJ.mj_furiten_block(room, "t0", 0))

    @staticmethod
    def physical_tiles(room):
        return (sum(room["hands"].values(), []) + room["wall"] + room["deadwall"]
                + [r["t"] for river in room["rivers"].values() for r in river]
                + [t for melds in room["melds"].values() for m in melds for t in m["tiles"]]
                + ([room["drawn"]] if room["drawn"] is not None else []))

    def test_legacy_triplet_meld_restores_discard_type(self):
        for kind in ("pon", "kan", "shouminkan"):
            room, tile, taken = self.called_wait("kan" if kind != "pon" else "pon")
            self.assertIsNone(MJ.mj_do_call(room, {}, room["players"][1],
                                         "kan" if kind != "pon" else "pon", taken, time.time()))
            room["melds"]["t1"][0].pop("called")
            room["melds"]["t1"][0]["type"] = kind
            self.assertTrue(MJ.mj_furiten_block(json.loads(json.dumps(room)), "t0", 0))

    def chankan_room(self):
        al = Alloc()
        room = base_room(("t0", "t1", "t2", "t3"))
        tile = al.take(3)[0]
        room["melds"]["t0"] = [{"type": "pon", "tiles": al.take(3, 3), "opened": True, "from": 2}]
        room["hands"]["t0"] = al.hand([4, 5, 9, 10, 11, 18, 19, 20, 30, 30])
        room["drawn"] = tile
        room["melds"]["t1"] = [{"type": "pon", "tiles": al.take(0, 3), "opened": True, "from": 2}]
        room["hands"]["t1"] = al.hand([1, 2, 12, 13, 14, 24, 25, 26, 29, 29])
        room["hands"]["t2"] = al.free(13)
        room["hands"]["t3"] = al.free(13)
        room["deadwall"] = al.free(14)
        room["wall"] = al.free(10)
        return room, tile

    def test_chankan_only_yaku_opens_window_and_settles_after_json(self):
        room, tile = self.chankan_room()
        self.assertIsNone(MJ.mj_eval(room, 1, tile, False))
        self.assertIsNotNone(MJ.mj_eval(room, 1, tile, False, is_chankan=True))
        self.assertIsNone(MJ.mj_kakan(room, {}, room["players"][0], tile, time.time()))
        self.assertEqual(room["phase"], "call")
        self.assertEqual(room["pending"]["offers"][1], ["ron"])
        self.assertTrue(room["pending"]["chankan"])
        self.assertFalse(room["pending"]["houtei"])
        room = json.loads(json.dumps(room))
        self.assertIsNone(MJ.mj_act(room, {}, room["players"][1], {"kind": "ron"}, time.time()))
        self.assertEqual(room["phase"], "result")
        self.assertEqual(sum(room["points"]), 100000)
        self.assertTrue(any(y["n"] == "抢杠" for row in room["_result"]["rows"] for y in (row.get("yakus") or [])))

    def test_chankan_respects_temporary_and_shape_furiten(self):
        for permanent in (False, True):
            room, tile = self.chankan_room()
            if permanent:
                # 同听型另一端 1m：普通荣和无役，仍属于舍牌振听
                room["rivers"]["t1"] = [{"t": 3, "riichi": False}]
            else:
                room["furiten"]["t1"] = True
            self.assertTrue(MJ.mj_furiten_block(room, "t1", 1))
            self.assertNotIn(1, MJ.mj_claims_for(room, tile, 0, is_chankan=True))

    def test_chankan_pass_completes_kan_and_marks_temporary_furiten(self):
        room, tile = self.chankan_room()
        self.assertIsNone(MJ.mj_kakan(room, {}, room["players"][0], tile, time.time()))
        for seat in list(room["pending"]["offers"]):
            self.assertIsNone(MJ.mj_act(room, {}, room["players"][seat], {"kind": "pass"}, time.time()))
        self.assertEqual(room["phase"], "discard")
        self.assertTrue(room["furiten"]["t1"])
        self.assertEqual(room["melds"]["t0"][0]["type"], "shouminkan")
        self.assertEqual(len(room["hands"]["t0"])
                         + sum(len(m["tiles"]) for m in room["melds"]["t0"]) + 1, 15)


if __name__ == "__main__":
    unittest.main()
