"""Unit tests for the TCP model and the referee.  Run:  python -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from referee import Referee  # noqa: E402
from tcpmodel import Packet  # noqa: E402

P = Packet


def play(ref, moves):
    """moves: list of (side, (seq, ack, rwnd, len)) or (side, 'ERROR')."""
    out = []
    for side, mv in moves:
        if mv == "ERROR":
            out.append(ref.error(side))
        else:
            out.append(ref.packet(side, P(*mv)))
    return out


class ExampleFromDocument(unittest.TestCase):
    """The 10-packet example of the project document must be all valid."""

    MOVES = [("A", (0, 0, 100, 10)), ("B", (0, 10, 100, 20)), ("A", (10, 20, 100, 10)),
             ("B", (20, 10, 100, 5)), ("A", (20, 25, 100, 10)), ("B", (25, 10, 100, 5)),
             ("A", (30, 30, 100, 10)), ("B", (30, 10, 100, 5)), ("A", (10, 35, 100, 10)),
             ("B", (35, 20, 100, 5))]

    def test_all_valid(self):
        ref = Referee()
        play(ref, self.MOVES)
        self.assertTrue(all(e["status"] == "ok" for e in ref.events))
        self.assertEqual(ref.score, {"A": 0, "B": 0})
        # Go-Back-N: next A packet must resend the data of packet 5
        self.assertEqual(ref.model.expected_seq("A"), 20)
        self.assertEqual(ref.check("A", P(20, 40, 100, 10)), [])
        self.assertTrue(ref.check("A", P(40, 40, 100, 10)))

    def test_retransmit_not_earlier(self):
        ref = Referee()
        play(ref, self.MOVES[:6])            # only two duplicate ACKs so far
        self.assertTrue(ref.check("A", P(10, 30, 100, 10)))   # too early
        self.assertEqual(ref.check("A", P(30, 30, 100, 10)), [])

    def test_retransmit_not_later(self):
        ref = Referee()
        play(ref, self.MOVES[:8])            # third duplicate received
        self.assertTrue(ref.check("A", P(40, 35, 100, 10)))   # new data: too late
        self.assertEqual(ref.check("A", P(10, 35, 100, 10)), [])


class Rules(unittest.TestCase):
    def test_rwnd_shrink(self):
        ref = Referee()
        play(ref, [("A", (0, 0, 100, 10)), ("B", (0, 10, 100, 20))])
        self.assertTrue(ref.check("A", P(10, 20, 50, 10)))    # slide 11 example
        self.assertEqual(ref.check("A", P(10, 20, 80, 10)), [])

    def test_length(self):
        ref = Referee()
        self.assertTrue(ref.check("A", P(0, 0, 100, 0)))

    def test_ack_beyond_sent(self):
        ref = Referee()
        play(ref, [("A", (0, 0, 100, 10))])
        self.assertTrue(ref.check("B", P(0, 11, 100, 5)))
        self.assertEqual(ref.check("B", P(0, 0, 100, 5)), [])   # pretend loss is valid

    def test_window(self):
        ref = Referee()
        play(ref, [("A", (0, 0, 100, 10)), ("B", (0, 10, 20, 5))])
        self.assertTrue(ref.check("A", P(10, 5, 100, 21)))     # 10+21 > 10+20
        self.assertEqual(ref.check("A", P(10, 5, 100, 20)), [])

    def test_zero_window_turn_and_penalty_side(self):
        ref = Referee()
        play(ref, [("A", (0, 0, 100, 60)), ("B", (0, 60, 40, 5)), ("A", (60, 5, 100, 40))])
        r = play(ref, [("B", (5, 100, 0, 5))])[0]            # B closes the window
        self.assertEqual(ref.turn, "B")                         # A cannot send -> B again
        self.assertIsNotNone(r.turn_note)
        ref.timeout("B", 60)
        self.assertEqual(ref.score, {"A": 0, "B": -1})
        self.assertTrue(ref.check("B", P(10, 100, 0, 5)) == [])  # rwnd may stay 0
        play(ref, [("B", (10, 100, 30, 5))])                  # window update
        self.assertEqual(ref.turn, "A")
        self.assertEqual(ref.check("A", P(100, 15, 100, 30)), [])
        self.assertTrue(ref.check("A", P(100, 15, 100, 31)))

    def test_window_update_not_dup_ack(self):
        ref = Referee()
        play(ref, [("A", (0, 0, 100, 10)), ("B", (0, 0, 0, 5)), ("B", (5, 0, 50, 5))])
        self.assertEqual(ref.model.s["A"].dup_count, 0)

    def test_probe_when_both_blocked(self):
        ref = Referee()
        # B fills A's window and closes its own window in the same packet
        play(ref, [("A", (0, 0, 100, 50)), ("B", (0, 50, 50, 50)), ("A", (50, 50, 50, 50)),
                   ("B", (50, 100, 0, 50))])
        self.assertEqual(ref.turn, "B")                         # A is blocked, B too
        self.assertTrue(ref.check("B", P(100, 100, 10, 2)))     # 2 bytes: not a probe
        self.assertEqual(ref.check("B", P(100, 100, 10, 1)), [])  # 1-byte probe + update


class Scenarios(unittest.TestCase):
    START = [("A", (0, 0, 100, 10)), ("B", (0, 10, 100, 20))]

    def test_scenario1(self):
        ref = Referee()
        play(ref, self.START + [("A", (10, 20, 50, 10)), ("B", "ERROR")])
        self.assertEqual(ref.score, {"A": 0, "B": 1})
        self.assertEqual(ref.turn, "A")
        self.assertEqual(ref.events[2]["status"], "impossible")
        self.assertEqual(ref.check("A", P(10, 20, 80, 10)), [])

    def test_scenario2(self):
        ref = Referee()
        play(ref, self.START + [("A", (10, 20, 50, 10)), ("B", (20, 20, 100, 5)), ("A", "ERROR")])
        self.assertEqual(ref.score, {"A": 1, "B": 0})
        self.assertEqual(ref.events[3]["status"], "cancelled")
        self.assertEqual(ref.model.expected_seq("B"), 20)       # B's packet was cancelled

    def test_scenario3(self):
        ref = Referee()
        play(ref, self.START + [("A", (10, 20, 50, 10)), ("B", (20, 20, 100, 5)),
                                ("A", (20, 25, 100, 10))])
        self.assertEqual(ref.score, {"A": -1, "B": -1})
        self.assertEqual(ref.turn, "A")
        self.assertEqual(ref.model.expected_seq("A"), 10)

    def test_wrong_error(self):
        ref = Referee()
        play(ref, self.START + [("A", "ERROR")])
        self.assertEqual(ref.score, {"A": -1, "B": 0})
        self.assertEqual(ref.turn, "A")


class ScoreAgreement(unittest.TestCase):
    def test_two_referees_agree_bot_vs_bot(self):
        import random
        from bot import Bot
        for seed in range(30):
            ra, rb = Referee(), Referee()
            bots = {"A": Bot("A", ra, rng=random.Random(seed)),
                    "B": Bot("B", rb, rng=random.Random(seed + 1000))}
            refs = {"A": ra, "B": rb}
            for _ in range(200):
                side = ra.turn
                self.assertEqual(side, rb.turn)
                act = bots[side].decide()
                for r in (ra, rb):
                    if act[0] == "ERROR":
                        r.error(side)
                    else:
                        r.packet(side, act[1])
                self.assertEqual(ra.score, rb.score)
            # the machine never makes a wrong ERROR and never misses its own traps
            for ev in ra.events:
                self.assertNotEqual(ev["status"], "wrong")
            self.assertNotIn(None, [e["status"] for e in ra.events])
            del refs

    def test_bot_switches_off_always_valid(self):
        import random
        from bot import Bot
        ref = Referee()
        a = Bot("A", ref, traps=False, pretend=False, rng=random.Random(1))
        b = Bot("B", ref, traps=False, pretend=False, rng=random.Random(2))
        for _ in range(300):
            act = (a if ref.turn == "A" else b).decide()
            self.assertEqual(act[0], "PKT")
            self.assertEqual(ref.check(ref.turn, act[1]), [])
            ref.packet(ref.turn, act[1])
        self.assertEqual(ref.score, {"A": 0, "B": 0})


if __name__ == "__main__":
    unittest.main()
