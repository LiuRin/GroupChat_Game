#!/usr/bin/env python
"""骗子酒馆规则与隔离 HTTP 回归：python liar_tests.py"""
import copy
import os
import random
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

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
        self.assertIsNone(L.liar_on_challenge(room, {}, room["players"][1], 102))
        self.assertTrue(room["reveal"]["Honest"])
        self.assertEqual(room["reveal"]["LoserSeat"], 1)
        self.assertEqual(room["reveal"]["Cards"], [0, 18, 19])

    def test_lie_penalizes_owner_and_round_preserves_shots(self):
        room = room_for()
        room["hands"]["t0"] = [0, 6]
        L.liar_on_play(room, room["players"][0], [0, 6], 101)
        L.liar_on_challenge(room, {}, room["players"][1], 102)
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
        self.assertIsNone(L.liar_on_challenge(room, {}, room["players"][2], 102))
        self.assertEqual(room["reveal"]["LoserSeat"], 0)

    def test_nonturn_challenger_takes_own_penalty(self):
        for n in (3, 4):
            for card, honest in ((0, True), (18, True), (6, False)):
                with self.subTest(players=n, card=card):
                    room = room_for(n)
                    room["hands"]["t0"] = [card]
                    L.liar_on_play(room, room["players"][0], [card], 101)
                    self.assertEqual(room["turn"], 1)
                    room["players"][2]["bullet"] = 1
                    self.assertIsNone(L.liar_on_challenge(room, {}, room["players"][2], 102))
                    self.assertEqual(room["reveal"]["CallerSeat"], 2)
                    self.assertEqual(room["reveal"]["OwnerSeat"], 0)
                    self.assertEqual(room["reveal"]["LoserSeat"], 2 if honest else 0)
                    self.assertEqual(room["players"][1]["shots"], 0)
                    self.assertEqual(room["players"][2]["alive"], not honest)
                    self.assertTrue(L.liar_tick(room, {}, 107))
                    self.assertIn(room["turn"], L.liar_alive(room))

    def test_empty_handed_player_can_challenge(self):
        room = room_for(3)
        room["hands"] = {"t0": [0], "t1": [1], "t2": []}
        L.liar_on_play(room, room["players"][0], [0], 101)
        view = L.liar_view(room, "9998", "t2", 102, {"passes": {}})
        self.assertFalse(view["You"]["IsTurn"])
        self.assertTrue(view["You"]["CanChallenge"])
        self.assertIsNone(L.liar_on_challenge(room, {}, room["players"][2], 102))
        self.assertEqual(room["reveal"]["LoserSeat"], 2)

    def test_challenge_eligibility_and_repeated_challenge(self):
        room = room_for(4)
        room["hands"]["t0"] = [0]
        L.liar_on_play(room, room["players"][0], [0], 101)
        room["players"][3]["alive"] = False
        for seat, allowed in ((0, False), (1, True), (2, True), (3, False)):
            view = L.liar_view(room, "9998", "t%d" % seat, 102, {"passes": {}})
            self.assertEqual(view["You"]["CanChallenge"], allowed)
            if not allowed:
                before = copy.deepcopy(room)
                self.assertIsNotNone(L.liar_on_challenge(room, {}, room["players"][seat], 102))
                self.assertEqual(room, before)
        self.assertIsNone(L.liar_on_challenge(room, {}, room["players"][2], 102))
        before = copy.deepcopy(room)
        self.assertIsNotNone(L.liar_on_challenge(room, {}, room["players"][1], 102))
        self.assertEqual(room, before)
        self.assertFalse(L.liar_view(room, "9998", "t1", 102, {"passes": {}})["You"]["CanChallenge"])

    def test_owner_sole_cards_timeout_self_challenge(self):
        """死角（main 侧补丁）：唯一有牌者恰为上一手出牌者，超时必须自我质疑兜底，
        否则 liar_next 自绕回他、play 被 must_challenge 拒、challenge 被 can_challenge 拒，
        桌子冻结到 TTL。自我质疑两种判罚结果都罚自己，能推进。"""
        room = room_for(3)
        room["hands"] = {"t0": [1, 2], "t1": [], "t2": []}
        room["last"] = {"seat": 0, "cards": [3]}       # t0 刚出的 A，真牌
        room["turn"] = 0                                # liar_next 自绕回 t0
        rev0 = room["revision"]
        self.assertTrue(L.liar_view(room, "9998", "t0", 102, {"passes": {}})["You"]["CanChallenge"])
        self.assertTrue(L.liar_tick(room, {}, 131))     # 超时 → 自动强制质疑
        self.assertEqual(room["revision"], rev0 + 1)
        self.assertEqual(room["phase"], "reveal")
        self.assertEqual(room["reveal"]["CallerSeat"], 0)
        self.assertEqual(room["reveal"]["LoserSeat"], 0)   # 自我质疑必自罚
        self.assertEqual(room["players"][0]["shots"], 1)
        self.assertTrue(room["players"][0]["alive"])
        # 正常状态（他人有牌）出牌者本人依旧不能自我质疑
        room2 = room_for()
        room2["hands"]["t0"] = [0, 6]
        L.liar_on_play(room2, room2["players"][0], [0, 6], 101)
        self.assertFalse(L.liar_view(room2, "9998", "t0", 102, {"passes": {}})["You"]["CanChallenge"])
        self.assertTrue(L.liar_view(room2, "9998", "t1", 102, {"passes": {}})["You"]["CanChallenge"])

    def test_away_player_mandatory_challenge_still_times_out(self):
        room = room_for(3)
        room["hands"] = {"t0": [0], "t1": [1], "t2": []}
        L.liar_on_play(room, room["players"][0], [0], 101)
        room["players"][1]["left"] = True
        self.assertTrue(L.liar_tick(room, {}, 131))
        self.assertEqual(room["phase"], "reveal")
        self.assertEqual(room["reveal"]["CallerSeat"], 1)

    def test_invalid_actions_do_not_mutate(self):
        room = room_for()
        room["hands"]["t0"] = [0, 1, 2, 3, 4]
        for cards in (None, [], [0, 1, 2, 3], [0, 0], [True], ["0"], [19], [{}]):
            before = copy.deepcopy(room)
            self.assertIsNotNone(L.liar_on_play(room, room["players"][0], cards, 101))
            self.assertEqual(room, before)
        self.assertIsNotNone(L.liar_on_play(room, room["players"][1], [0], 101))
        self.assertIsNotNone(L.liar_on_challenge(room, {}, room["players"][0], 101))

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
        L.liar_on_challenge(room, {}, room["players"][1], 102)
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
                            caller = random.choice([p for p in room["players"] if L.liar_can_challenge(room, p)])
                            self.assertIsNone(L.liar_on_challenge(room, {},caller, 100 + count))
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


class Economy(unittest.TestCase):
    def setUp(self):
        self.room = room_for(3)
        self.data = {"passes": {}, "users": {}}
        for i, p in enumerate(self.room["players"]):
            p["pass"] = "pid%d" % i
            self.data["users"]["user%d" % i] = {"pass": p["pass"]}
            L.pass_record(self.data, p["pass"])["name"] = p["name"]
        logger = patch.object(L, "log_play")
        self.logger = logger.start()
        self.addCleanup(logger.stop)
        self.now = 101

    def challenge(self, caller=1, card=0):
        room = self.room
        if room["phase"] == "reveal":
            self.now = room["revealEndsAt"]
            L.liar_tick(room, self.data, self.now)
        room["tableRank"] = "A"
        room["turn"] = 0
        room["hands"]["t0"] = [card]
        self.assertIsNone(L.liar_on_play(room, room["players"][0], [card], self.now))
        self.now += 1
        self.assertIsNone(L.liar_on_challenge(room, self.data, room["players"][caller], self.now))

    def test_winner_rewards_reports_and_no_repeated_settlement(self):
        self.room["players"][2]["alive"] = False
        self.room["players"][0]["bullet"] = 1
        self.challenge(card=6)
        self.assertEqual(self.room["phase"], "over")
        for i, p in enumerate(self.room["players"]):
            rec = self.data["passes"][p["pass"]]
            self.assertEqual(rec["pts"], 8 if i == 1 else 0)
            self.assertEqual(rec["st"]["liar_n"], 1)
            self.assertEqual(rec["st"].get("liar_w", 0), int(i == 1))
            self.assertEqual(p["gain"], rec["pts"])
        self.assertIn("liar_first", self.data["passes"]["pid1"]["ach"])
        self.assertEqual(self.logger.call_count, 3)
        self.assertEqual(sum("活到了最后" in r["txt"] for r in self.data["reports"]), 1)
        before = copy.deepcopy(self.data)
        self.assertIsNotNone(L.liar_on_challenge(self.room, self.data, self.room["players"][1], self.now))
        self.assertFalse(L.liar_tick(self.room, self.data, self.now + 60))
        self.assertEqual(self.data, before)
        self.assertEqual(self.logger.call_count, 3)
        view = L.liar_view(self.room, "9998", "t1", self.now, self.data)
        self.assertEqual(view["You"]["Gain"], 8)
        L.liar_start(self.room, self.now + 1)
        self.assertEqual(self.room["players"][1]["gain"], 0)
        self.assertEqual(self.room["challengeStreak"], 0)

    def test_reward_threshold_and_daily_reset(self):
        for _ in range(11):
            L.liar_start(self.room, self.now)
            self.room["players"][2]["alive"] = False
            self.room["players"][0]["bullet"] = 1
            self.challenge(card=6)
        rec = self.data["passes"]["pid1"]
        self.assertEqual(rec["liar"], 11)
        self.assertEqual(rec["pts"], 82)
        self.assertEqual(self.room["players"][1]["gain"], 2)
        self.assertTrue(self.room["players"][1]["hardship"])
        rec["day"] = "2000-01-01"
        old_stats, old_ach = copy.deepcopy(rec["st"]), rec["ach"][:]
        self.assertEqual(L.grant_daily(self.data, "pid1", "liar", 10, 8), 8)
        self.assertEqual(rec["liar"], 1)
        self.assertEqual(rec["st"], old_stats)
        self.assertEqual(rec["ach"], old_ach)
        self.data["users"] = {}
        before = rec["pts"]
        self.assertEqual(L.grant_daily(self.data, "pid1", "liar", 10, 8), 0)
        self.assertEqual(rec["pts"], before)

    def test_reward_uses_existing_global_curve(self):
        for nominal, wins, expected in ((150, 0, 6), (750, 0, 1), (750, 10, 0)):
            with self.subTest(nominal=nominal, wins=wins):
                L.liar_start(self.room, self.now)
                rec = self.data["passes"]["pid1"]
                rec.update(earn_day=rec["day"], earn_nominal=nominal, liar=wins, pts=0)
                self.room["players"][2]["alive"] = False
                self.room["players"][0]["bullet"] = 1
                self.challenge(card=6)
                self.assertEqual(rec["pts"], expected)
                self.assertEqual(self.room["players"][1]["gain"], expected)
                self.assertEqual(self.room["players"][1]["hardship"], wins >= 10)

    def test_three_consecutive_challenges_without_success(self):
        for _ in range(3):
            self.challenge()
        rec = self.data["passes"]["pid1"]
        self.assertEqual(rec["st"]["liar_challenge_streak"], 3)
        self.assertIn("liar_triple", rec["ach"])
        self.assertNotIn("liar_detective", rec["ach"])
        self.assertEqual(rec["pts"], 0)
        count = len(self.data["reports"])
        self.challenge()
        self.assertEqual(len(self.data["reports"]), count)

    def test_other_caller_and_new_match_break_streak(self):
        for caller in (1, 1, 2, 1):
            self.challenge(caller)
        rec = self.data["passes"]["pid1"]
        self.assertEqual(rec["st"]["liar_challenge_streak"], 2)
        self.assertNotIn("liar_triple", rec["ach"])
        L.liar_start(self.room, self.now)
        for p in self.room["players"]:
            p["bullet"] = 6
        for _ in range(2):
            self.challenge()
        self.assertNotIn("liar_triple", rec["ach"])
        self.challenge()
        self.assertIn("liar_triple", rec["ach"])

    def test_detective_counts_only_successful_challenges(self):
        self.challenge()
        for _ in range(3):
            self.challenge(card=6)
        rec = self.data["passes"]["pid1"]
        self.assertEqual(rec["st"]["liar_caught"], 3)
        self.assertIn("liar_detective", rec["ach"])
        self.assertNotIn("liar_detective", self.data["passes"]["pid0"]["ach"])

    def test_survive_five_requires_alive_and_is_awarded_immediately(self):
        for shots, bullet, unlocked in ((3, 6, False), (4, 5, False), (4, 6, True), (5, 6, False)):
            with self.subTest(shots=shots, bullet=bullet):
                room, data = copy.deepcopy(self.room), copy.deepcopy(self.data)
                room["hands"]["t0"] = [6]
                room["players"][0].update(shots=shots, bullet=bullet)
                L.liar_on_play(room, room["players"][0], [6], 101)
                L.liar_on_challenge(room, data, room["players"][1], 102)
                self.assertEqual("liar_survive5" in data["passes"]["pid0"]["ach"], unlocked)
                self.assertEqual(room["phase"], "reveal")
                if unlocked:
                    self.assertTrue(any("耐活王" in r["txt"] for r in data["reports"]))
                    self.assertEqual(data["passes"]["pid0"]["pts"], 0)
                    L.liar_tick(room, data, 107)
                    room["turn"] = 0
                    room["tableRank"] = "A"
                    room["hands"]["t0"] = [6]
                    L.liar_on_play(room, room["players"][0], [6], 108)
                    L.liar_on_challenge(room, data, room["players"][1], 109)
                    self.assertFalse(room["players"][0]["alive"])
                    self.assertIn("liar_survive5", data["passes"]["pid0"]["ach"])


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

    def test_concurrent_nonturn_challenges_resolve_once(self):
        sv = self.sv
        tokens = []
        for i, a in enumerate(self.accounts):
            payload = {"name": a["name"], "pass": a["pass"], "sig": a["sig"]}
            if i:
                payload["room"] = code
            status, joined = sv.post("/api/liar/" + ("join" if i else "create"), payload)
            self.assertEqual(status, 200, joined)
            code = joined["room"]
            tokens.append(joined["token"])
        _, started = sv.post("/api/liar/start", {"room": code, "token": tokens[0]})
        seat = started["state"]["TurnSeat"]
        _, own = sv.get("/api/liar/state?room=%s&token=%s" % (code, tokens[seat]))
        card = own["state"]["You"]["Hand"][:1]
        _, played = sv.post("/api/liar/play", {"room": code, "token": tokens[seat],
                                               "Revision": own["state"]["Revision"], "Cards": card})
        st = played["state"]
        before = copy.deepcopy(st)
        for token in (tokens[seat], "outsider"):
            status, _ = sv.post("/api/liar/challenge", {"room": code, "token": token, "Revision": st["Revision"]})
            self.assertIn(status, (400, 404))
        callers = [i for i in range(4) if i not in (seat, st["TurnSeat"])]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(sv.post, "/api/liar/challenge",
                                   {"room": code, "token": tokens[i], "Revision": st["Revision"]}) for i in callers]
            results = [f.result() for f in futures]
        self.assertEqual(sorted(status for status, _ in results), [200, 400])
        accepted = next(d["state"] for status, d in results if status == 200)
        rejected = next(d["state"] for status, d in results if status == 400)
        reveal = accepted["Reveal"]
        self.assertIn(reveal["CallerSeat"], callers)
        honest = L.card_rank(card[0]) in (st["TableRank"], "Joker")
        self.assertEqual(reveal["LoserSeat"], reveal["CallerSeat"] if honest else seat)
        self.assertEqual(accepted["Revision"], before["Revision"] + 1)
        self.assertEqual(rejected["Reveal"], reveal)
        self.assertEqual(sum(p["Shots"] for p in rejected["Players"]), 1)

    def test_old_challenge_cannot_reveal_new_play(self):
        room = room_for(3)
        room["hands"] = {"t0": [0, 1], "t1": [6, 7], "t2": [12]}
        L.liar_on_play(room, room["players"][0], [0], 101)
        revision = room["revision"]
        L.liar_on_play(room, room["players"][1], [6], 102)
        before = copy.deepcopy(room)
        data = {"liar": {"rooms": {"9998": room}}, "passes": {}}
        class H:
            def _json(self, obj, status=200):
                self.body, self.status = obj, status
        with patch.object(L, "load_state", return_value=data), patch.object(L, "save_state"), patch.object(L, "live_shared_room", return_value=room), patch.object(L.time, "time", return_value=103):
            h = H()
            L.liar_challenge(h, {"room": "9998", "token": "t2", "Revision": revision})
            self.assertEqual(h.status, 400)
            self.assertEqual(room, before)
            self.assertEqual(h.body["state"]["Last"]["Seat"], 1)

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
