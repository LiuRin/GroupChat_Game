#!/usr/bin/env python
"""骗子酒馆规则与隔离 HTTP 回归：python liar_tests.py"""
import copy
import random
import unittest
from unittest.mock import patch

from gq.games import liar as L
from scenario_tests import Srv, _acc


def room_for(n=2):
    room = L.liar_room("9998", "t0", "P0", None)
    room["players"].extend({"token": "t%d" % i, "name": "P%d" % i, "pass": None, "score": 0}
                           for i in range(1, n))
    L.liar_start(room, 100)
    room["turn"] = 0
    room["tableRank"] = "A"
    for p in room["players"]:
        p["bullet"] = 6
    return room


class Rules(unittest.TestCase):
    def test_deal_and_private_view(self):
        for n in (2, 3, 4):
            room = room_for(n)
            cards = sum(room["hands"].values(), [])
            self.assertEqual(len(cards), 5 * n)
            self.assertEqual(len(set(cards)), 5 * n)
            for token in (None, "outsider", "t0", "t1"):
                view = L.liar_view(room, room["code"], token, 101, {"passes": {}})
                self.assertNotIn("bullet", str(view))
                self.assertNotIn("token", str(view))
                if token in ("t0", "t1"):
                    self.assertEqual(view["You"]["Hand"], room["hands"][token])
                else:
                    self.assertIsNone(view["You"])
                self.assertTrue(all("Hand" not in p for p in view["Players"]))
                self.assertTrue(all(k[0].isupper() for k in view))

    def test_honest_and_joker(self):
        room = room_for()
        room["hands"]["t0"] = [0, 18, 19]
        self.assertIsNone(L.liar_on_play(room, room["players"][0], [0, 18, 19], 101))
        hidden = L.liar_view(room, "9998", "t1", 101, {"passes": {}})
        self.assertEqual(hidden["Last"], {"Seat": 0, "Count": 3})
        self.assertIsNone(L.liar_on_challenge(room, room["players"][1], 102))
        self.assertTrue(room["reveal"]["Honest"])
        self.assertEqual(room["reveal"]["LoserSeat"], 1)
        self.assertEqual(room["reveal"]["Cards"], [0, 18, 19])

    def test_lie_penalizes_owner_and_round_preserves_shots(self):
        room = room_for()
        room["hands"]["t0"] = [0, 6]
        L.liar_on_play(room, room["players"][0], [0, 6], 101)
        L.liar_on_challenge(room, room["players"][1], 102)
        self.assertFalse(room["reveal"]["Honest"])
        self.assertEqual(room["reveal"]["LoserSeat"], 0)
        self.assertFalse(L.liar_tick(room, {}, 106))
        self.assertTrue(L.liar_tick(room, {}, 107))
        self.assertEqual(room["round"], 2)
        self.assertEqual(room["players"][0]["shots"], 1)
        self.assertEqual(room["players"][0]["bullet"], 6)
        self.assertIsNone(room["last"])
        self.assertIsNone(room["reveal"])

    def test_empty_hands_skip_and_force_challenge(self):
        room = room_for(3)
        room["hands"] = {"t0": [6], "t1": [], "t2": [1]}
        L.liar_on_play(room, room["players"][0], [6], 101)
        self.assertEqual(room["turn"], 2)
        self.assertTrue(L.liar_must_challenge(room))
        self.assertIsNotNone(L.liar_on_play(room, room["players"][2], [1], 102))
        self.assertIsNone(L.liar_on_challenge(room, room["players"][2], 102))
        self.assertEqual(room["reveal"]["LoserSeat"], 0)

    def test_invalid_actions_do_not_mutate(self):
        room = room_for()
        room["hands"]["t0"] = [0, 1, 2, 3, 4]
        for cards in (None, [], [0, 1, 2, 3], [0, 0], [True], ["0"], [19], [{}]):
            before = copy.deepcopy(room)
            self.assertIsNotNone(L.liar_on_play(room, room["players"][0], cards, 101))
            self.assertEqual(room, before)
        self.assertIsNotNone(L.liar_on_play(room, room["players"][1], [0], 101))
        self.assertIsNotNone(L.liar_on_challenge(room, room["players"][0], 101))

    def test_timeout_and_elimination(self):
        room = room_for()
        room["hands"] = {"t0": [6], "t1": [1]}
        room["players"][0]["bullet"] = 1
        self.assertTrue(L.liar_tick(room, {}, 131))
        self.assertEqual(room["turn"], 1)
        self.assertTrue(L.liar_tick(room, {}, 162))
        self.assertEqual(room["phase"], "over")
        self.assertEqual(room["winner"], 1)
        self.assertFalse(room["players"][0]["alive"])
        self.assertFalse(L.liar_tick(room, {}, 500))

    def test_sixth_shot_cannot_survive(self):
        room = room_for()
        room["hands"]["t0"] = [6]
        room["players"][0]["shots"] = 5
        L.liar_on_play(room, room["players"][0], [6], 101)
        L.liar_on_challenge(room, room["players"][1], 102)
        self.assertTrue(room["reveal"]["Dead"])
        self.assertEqual(room["players"][0]["shots"], 6)

    def test_complete_matches_for_all_table_sizes(self):
        for n in (2, 3, 4):
            for seed in range(20):
                random.seed(seed)
                room = room_for(n)
                count = 0
                while room["phase"] != "over" and count < 1500:
                    count += 1
                    if room["phase"] == "reveal":
                        L.liar_tick(room, {}, room["revealEndsAt"])
                    else:
                        me = room["players"][room["turn"]]
                        if room["last"] and (L.liar_must_challenge(room) or random.random() < .35):
                            self.assertIsNone(L.liar_on_challenge(room, me, 100 + count))
                        else:
                            self.assertIsNone(L.liar_on_play(room, me, room["hands"][me["token"]][:1], 100 + count))
                self.assertEqual(room["phase"], "over", (n, seed))
                self.assertEqual(len(L.liar_alive(room)), 1)
                self.assertTrue(all(p["shots"] <= 6 for p in room["players"]))

    def test_finished_vacancy_still_requires_registration(self):
        import app
        room = room_for()
        room['phase'] = 'over'
        room['players'][1].update(left=True, left_at=1)
        data = {'liar': {'rooms': {'9998': room}}}
        self.assertTrue(app._needs_registration('/api/liar/join', {'room': '9998'}, data))
        room['players'][1].pop('left')
        self.assertFalse(app._needs_registration('/api/liar/join', {'room': '9998'}, data))

    def test_stale_revision_and_nonmember_rejected(self):
        room = room_for()
        data = {"liar": {"rooms": {"9998": room}}, "passes": {}}
        room["activity"] = 100
        class H:
            def _json(self, obj, status=200):
                self.body, self.status = obj, status
        with patch.object(L, "load_state", return_value=data), patch.object(L, "save_state"), patch.object(L, "live_shared_room", return_value=room), patch.object(L.time, "time", return_value=101):
            h = H()
            before = copy.deepcopy(room)
            L.liar_play(h, {"room": "9998", "token": "t0", "Revision": -1, "Cards": room["hands"]["t0"][:1]})
            self.assertEqual(h.status, 400)
            self.assertEqual(room, before)
            L.liar_play(h, {"room": "9998", "token": "outsider", "Revision": room["revision"], "Cards": [0]})
            self.assertEqual(h.status, 404)


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sv = Srv()
        cls.accounts = [_acc(cls.sv, "liar%d" % i, "玩家%d" % i) for i in range(4)]

    @classmethod
    def tearDownClass(cls):
        cls.sv.close()

    def test_two_and_three_players_can_start(self):
        sv = self.sv
        for n in (2, 3):
            a = self.accounts[0]
            _, d = sv.post('/api/liar/create', {'name': a['name'], 'pass': a['pass'], 'sig': a['sig']})
            code, host = d['room'], d['token']
            for a in self.accounts[1:n]:
                status, joined = sv.post('/api/liar/join', {'room': code, 'name': a['name'], 'pass': a['pass'], 'sig': a['sig']})
                self.assertEqual(status, 200, joined)
            status, started = sv.post('/api/liar/start', {'room': code, 'token': host})
            self.assertEqual(status, 200, started)
            self.assertEqual(len(started['state']['Players']), n)
            self.assertEqual(len(started['state']['You']['Hand']), 5)

    def test_room_lifecycle(self):
        sv = self.sv
        self.assertEqual(sv.post("/api/liar/create", {"name": "游客"})[0], 403)
        players = []
        for i, a in enumerate(self.accounts):
            payload = {"name": a["name"], "pass": a["pass"], "sig": a["sig"]}
            if i:
                payload["room"] = code
            status, d = sv.post("/api/liar/" + ("join" if i else "create"), payload)
            self.assertEqual(status, 200, d)
            code = d["room"]
            players.append(d["token"])
            if i == 0:
                self.assertEqual(sv.post("/api/liar/start", {"room": code, "token": players[0]})[0], 400)
        self.assertEqual(sv.post("/api/liar/start", {"room": code, "token": players[1]})[0], 403)
        _, result = sv.post("/api/liar/start", {"room": code, "token": players[0]})
        st = result["state"]
        self.assertEqual(len(st["You"]["Hand"]), 5)
        self.assertTrue(any(r["game"] == "liar" for r in sv.get("/api/rooms")[1]["rooms"]))
        _, spec = sv.post("/api/liar/join", {"room": code, "name": "看戏"})
        self.assertTrue(spec["spectator"])
        self.assertIsNone(spec["state"]["You"])
        seat = st["TurnSeat"]
        _, player_state = sv.get("/api/liar/state?room=%s&token=%s" % (code, players[seat]))
        own = player_state["state"]
        card = own["You"]["Hand"][:1]
        payload = {"room": code, "token": players[seat], "Revision": own["Revision"], "Cards": card}
        status, played = sv.post("/api/liar/play", payload)
        self.assertEqual(status, 200, played)
        self.assertEqual(sv.post("/api/liar/play", payload)[0], 400)
        next_seat = played["state"]["TurnSeat"]
        status, challenged = sv.post("/api/liar/challenge", {"room": code, "token": players[next_seat], "Revision": played["state"]["Revision"]})
        self.assertEqual(status, 200, challenged)
        self.assertEqual(challenged["state"]["Reveal"]["Cards"], card)
        sv.post("/api/room/leave", {"game": "liar", "room": code, "token": players[0], "mode": "passive"})
        a = self.accounts[0]
        status, resumed = sv.post("/api/liar/join", {"room": code, "token": players[0], "name": a["name"], "pass": a["pass"], "sig": a["sig"]})
        self.assertEqual(status, 200, resumed)
        self.assertEqual(resumed["token"], players[0])
        self.assertFalse(resumed["state"]["Players"][0]["Left"])
        self.assertEqual(resumed["state"]["You"]["Seat"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
