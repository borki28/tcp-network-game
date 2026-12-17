"""
bot.py - the machine player of auto mode.

The machine uses the same ConnectionModel as the referee, so it always
knows the exact valid values for its next packet and whether the packet it
just received is impossible.

    * It catches every impossible packet of the human (ERROR at once).
    * If the human replies normally to one of its traps, it reports the
      trap itself (Scenario 2).
    * traps=True   : now and then it sends an impossible packet on purpose.
    * pretend=True : now and then it pretends a valid packet was lost
                     (repeats its previous ack) and varies its rwnd.
With traps=False and pretend=False (demo setting) it accepts every packet
and always sends valid packets.
"""
import copy
import random

from tcpmodel import Packet, other


class Bot:
    def __init__(self, side, referee, traps=True, pretend=True,
                 trap_prob=0.15, pretend_prob=0.2, rng=None):
        self.side = side
        self.ref = referee
        self.traps = traps
        self.pretend = pretend
        self.trap_prob = trap_prob
        self.pretend_prob = pretend_prob
        self.rng = rng or random.Random()
        self.last_reason = ""

    # ------------------------------------------------------------------
    def decide(self):
        """Return ("ERROR",) or ("PKT", Packet).  Only called on our turn."""
        pend = self.ref.pending
        if pend is not None:
            # an impossible packet is on the table and the machine knows it
            if pend["by"] != self.side:
                self.last_reason = "caught an impossible packet"
            else:
                self.last_reason = "reporting its own impossible packet"
            return ("ERROR",)
        pkt = self.valid_packet()
        if self.traps and self.rng.random() < self.trap_prob:
            trap = self.trap(pkt)
            if trap is not None:
                return ("PKT", trap)
        self.last_reason = "valid packet"
        return ("PKT", pkt)

    # ------------------------------------------------------------------
    def valid_packet(self) -> Packet:
        m = self.ref.model
        x = self.side
        seq = m.expected_seq(x)
        opts = sorted(m.ack_options(x))
        ack = opts[-1]                                   # accept everything in order
        if self.pretend and len(opts) > 1 and self.rng.random() < self.pretend_prob:
            ack = opts[0]                                # pretend the packet was lost
        floor = m.rwnd_floor(x)
        rwnd = max(floor, 100)
        if self.pretend and self.rng.random() < 0.15:    # some variety in the window
            rwnd = self.rng.randint(floor, max(floor, 100))
        usable = m.usable_window(x)
        if usable <= 0:
            length = 1                                   # zero-window probe
        elif self.pretend or self.traps:
            length = min(usable, self.rng.randint(5, 15))
        else:
            length = min(usable, 10)
        return Packet(seq, ack, rwnd, length)

    def trap(self, good: Packet):
        """Build an impossible packet by changing one field of a valid one."""
        m = self.ref.model
        x = self.side
        r = self.rng
        floor = m.rwnd_floor(x)
        usable = m.usable_window(x)
        peer_sent = m.s[other(x)].snd_next
        cands = [
            Packet(good.seq + r.randint(5, 20), good.ack, good.rwnd, good.length),   # skip bytes
            Packet(good.seq, peer_sent + r.randint(1, 20), good.rwnd, good.length),  # ack unsent data
            Packet(good.seq, good.ack, good.rwnd, 0),                                # length 0
        ]
        if good.seq >= 5:
            cands.append(Packet(good.seq - r.randint(1, min(good.seq, 10)), good.ack,
                                good.rwnd, good.length))                            # bogus retransmission
        if floor >= 3:
            cands.append(Packet(good.seq, good.ack, r.randint(1, floor - 1), good.length))  # rwnd shrinks too much
        if usable > 0:
            cands.append(Packet(good.seq, good.ack, good.rwnd, usable + r.randint(1, 20)))  # window overflow
        r.shuffle(cands)
        for c in cands:
            reasons = m.check(x, c)
            if not reasons:
                continue
            # keep the turn order natural: the peer must be able to answer
            sim = copy.deepcopy(m)
            sim.apply(x, c)
            if sim.usable_window(other(x)) <= 0:
                continue
            self.last_reason = "trap: " + reasons[0]
            return c
        return None
