"""
referee.py - the game part: turns, scenarios, ERROR handling and the score.

Both programs run their own Referee and feed it exactly the same ordered
stream of events (only the side whose turn it is may produce an event), so
both always compute the same verdicts and the same score.  The verdicts are
kept secret until a scenario is finished.

Events:
    packet(side, Packet)   a normal packet
    error(side)            an ERROR notification
    timeout(side)          the side that must send did not respond in time
"""
import copy
from typing import List, Optional

from tcpmodel import ConnectionModel, Packet, other

ROLE = {"A": "server", "B": "client"}


class Result:
    """What happened after one event; used by the user interface."""

    def __init__(self):
        self.lines: List[str] = []      # announcements to show to both players
        self.resolved = False           # a scenario (or wrong ERROR) was decided
        self.score_changed = False
        self.turn_note: Optional[str] = None


class Referee:
    def __init__(self, first: str = "A"):
        self.model = ConnectionModel()
        self.turn = first
        self.first = first
        self.score = {"A": 0, "B": 0}
        self.events: List[dict] = []
        self.pending: Optional[dict] = None   # open scenario (impossible packet sent)

    # ------------------------------------------------------------------
    def _new_event(self, kind: str, side: str, pkt: Optional[Packet] = None) -> dict:
        ev = {"n": len(self.events) + 1, "kind": kind, "side": side,
              "pkt": pkt.as_tuple() if pkt else None,
              "status": None, "notes": [], "reasons": [], "result": None}
        self.events.append(ev)
        return ev

    def score_text(self) -> str:
        return f"A {self.score['A']} : {self.score['B']} B"

    def _next_turn(self, x: str, res: Result) -> None:
        """After a packet from x the other side normally sends.  If the
        other side cannot send a single byte because x's advertised window
        is full (e.g. x advertised rwnd=0), x must send again (a window
        update), and x is the side that is penalised by the time limit."""
        y = other(x)
        if self.model.usable_window(y) <= 0:
            self.turn = x
            m = self.model.s[y]
            res.turn_note = (f"{y} cannot send: {x}'s window is closed (ack {m.peer_ack} + rwnd "
                             f"{m.peer_rwnd}, next byte of {y} is {self.model.expected_seq(y)}). "
                             f"{x} must send again (window update); the time limit now applies to {x}.")
        else:
            self.turn = y

    def _resolve(self, res: Result, title: str, delta: dict) -> None:
        pend = self.pending
        by = pend["by"]
        for side, d in delta.items():
            self.score[side] += d
        first = pend["events"][0]
        first["status"] = "impossible"
        for ev in pend["events"][1:]:
            ev["status"] = "cancelled"
        cancelled = [ev["n"] for ev in pend["events"]]
        self.model = pend["snapshot"]
        self.turn = by
        self.pending = None
        pts = ", ".join(f"{s} {'+' if d > 0 else ''}{d}" for s, d in delta.items() if d) or "no points"
        res.lines.append(f"{title}: {pts}.")
        res.lines.append(f"Impossible packet #{first['n']} from {by}: " + "; ".join(first["reasons"]))
        res.lines.append(f"Cancelled packet(s): {', '.join('#' + str(n) for n in cancelled)}. "
                         f"{by} sends again from the last valid state.")
        res.lines.append(f"Score: {self.score_text()}")
        res.resolved = True
        res.score_changed = any(delta.values())
        self.events[-1]["result"] = f"{title}: {pts}"

    # ------------------------------------------------------------------
    def check(self, side: str, pkt: Packet) -> List[str]:
        """Validity of a packet against the committed (valid) history."""
        return self.model.check(side, pkt)

    def packet(self, x: str, pkt: Packet) -> Result:
        if x != self.turn:
            raise ValueError(f"not {x}'s turn")
        res = Result()
        ev = self._new_event("PKT", x, pkt)
        if self.pending is None:
            reasons = self.model.check(x, pkt)
            if reasons:
                # start of a scenario; nobody is told anything yet
                self.pending = {"by": x, "snapshot": copy.deepcopy(self.model),
                                "events": [ev], "replied": False}
                ev["status"], ev["reasons"] = "hidden", reasons
                self.model.apply(x, pkt)
            else:
                ev["status"] = "ok"
                ev["notes"] = self.model.apply(x, pkt)
            self._next_turn(x, res)
            return res

        # a scenario is open
        pend = self.pending
        ev["status"] = "hidden"
        pend["events"].append(ev)
        if x != pend["by"]:
            pend["replied"] = True                   # the receiver did not notice
            self.model.apply(x, pkt)
            self._next_turn(x, res)
        elif pend["replied"]:
            # Scenario 3: the sender of the impossible packet did not report it either
            self._resolve(res, "Scenario 3 - nobody noticed the impossible packet",
                          {pend["by"]: -1, other(pend["by"]): -1})
        else:
            # the receiver could not reply (closed window) and the sender sent again
            self.model.apply(x, pkt)
            self._next_turn(x, res)
        return res

    def error(self, x: str) -> Result:
        if x != self.turn:
            raise ValueError(f"not {x}'s turn")
        res = Result()
        ev = self._new_event("ERROR", x)
        if self.pending is None:
            # wrong ERROR: void, x loses a point and must still send a proper packet
            self.score[x] -= 1
            ev["status"] = "wrong"
            ev["result"] = f"wrong ERROR: {x} -1"
            res.lines.append(f"Wrong ERROR by {x}: no impossible packet was sent. {x} -1. "
                             f"The ERROR is void; {x} must now send a proper packet.")
            res.lines.append(f"Score: {self.score_text()}")
            res.resolved = res.score_changed = True
            return res

        by = self.pending["by"]
        if x != by:
            ev["status"] = "caught"
            self._resolve(res, f"Scenario 1 - {x} caught the impossible packet", {x: +1})
        elif self.pending["replied"]:
            ev["status"] = "reported"
            self._resolve(res, f"Scenario 2 - {other(x)} missed it, {x} reported it", {x: +1})
        else:
            ev["status"] = "self"
            self._resolve(res, f"{x} reported its own packet before {other(x)} could reply", {})
        return res

    def timeout(self, x: str, limit: float) -> Result:
        if x != self.turn:
            raise ValueError(f"not {x}'s turn")
        res = Result()
        ev = self._new_event("TIMEOUT", x)
        self.score[x] -= 1
        ev["status"] = "timeout"
        ev["result"] = f"timeout: {x} -1"
        res.lines.append(f"Rule 3: {x} did not respond within {limit:g} s. {x} -1. {x} must still send.")
        res.lines.append(f"Score: {self.score_text()}")
        res.score_changed = True
        return res
