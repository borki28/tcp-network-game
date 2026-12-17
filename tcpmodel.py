"""
tcpmodel.py - the TCP-like part of the game (no scoring, no networking).

ConnectionModel keeps, for both sides A and B, everything TCP would keep:
the send pointers (Go-Back-N), the cumulative ack, duplicate-ACK counting,
the advertised receive window, and the bytes received since the side last
sent.  It answers two questions for every packet:

    check(side, packet)  -> list of reasons why the packet is impossible
                            (an empty list means the packet is valid)
    apply(side, packet)  -> updates both sides as if the packet was sent
                            and received; returns explanatory notes

The model is completely deterministic, so both programs that run it on the
same sequence of packets always reach the same state.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Set

INITIAL_RWND = 100
SIDES = ("A", "B")


def other(side: str) -> str:
    return "B" if side == "A" else "A"


@dataclass(frozen=True)
class Packet:
    seq: int
    ack: int
    rwnd: int
    length: int

    @property
    def end(self) -> int:
        """One past the last byte carried by this segment."""
        return self.seq + self.length

    def as_tuple(self):
        return (self.seq, self.ack, self.rwnd, self.length)

    def __str__(self) -> str:
        return f"seq={self.seq} ack={self.ack} rwnd={self.rwnd} len={self.length}"


@dataclass
class SideState:
    # ---- sender part --------------------------------------------------
    snd_next: int = 0             # one past the highest byte ever sent
    cursor: int = 0               # seq of the next segment (Go-Back-N pointer)
    snd_una: int = 0              # oldest unacknowledged byte (= highest ack received)
    last_ack_rcvd: Optional[int] = None   # ack of the last packet received
    dup_count: int = 0            # duplicate ACKs counted for snd_una
    must_retransmit: bool = False # third duplicate ACK received -> fast retransmit
    sent_since_rcv: bool = False  # sent a segment since the last packet received
    peer_ack: int = 0             # ack in the last packet from the peer
    peer_rwnd: int = INITIAL_RWND # rwnd in the last packet from the peer
    # ---- receiver part ------------------------------------------------
    rcv_next: int = 0             # next in-order byte expected (= own ack value)
    rwnd: int = INITIAL_RWND      # own last advertised rwnd
    received: List[Packet] = field(default_factory=list)  # since own last send
    sent_any: bool = False

    @property
    def peer_edge(self) -> int:
        """Right edge of the peer's receive window: no byte >= this may be sent."""
        return self.peer_ack + self.peer_rwnd


class ConnectionModel:
    def __init__(self, initial_rwnd: int = INITIAL_RWND):
        self.s = {x: SideState(rwnd=initial_rwnd, peer_rwnd=initial_rwnd) for x in SIDES}

    # ------------------------------------------------------------------
    # derived values
    # ------------------------------------------------------------------
    def expected_seq(self, x: str) -> int:
        """The only sequence number side x may use for its next segment."""
        st = self.s[x]
        return st.snd_una if st.must_retransmit else st.cursor

    def usable_window(self, x: str) -> int:
        """How many new bytes x may send right now (peer's window minus in-flight)."""
        return self.s[x].peer_edge - self.expected_seq(x)

    def ack_options(self, x: str) -> Set[int]:
        """All cumulative ack values x may legally put in its next packet.

        A Go-Back-N receiver accepts a segment only if it starts at (or
        before) the next expected byte; anything else is discarded.  The
        receiver may also discard a valid segment (pretend it was lost).
        So the ack either stays at rcv_next or moves to the end of an
        in-order segment received since x last sent.
        """
        st = self.s[x]
        states = {st.rcv_next}
        for q in st.received:
            if q.length < 1:
                continue
            new = set(states)
            for r in states:
                if q.seq <= r < q.end:
                    new.add(q.end)
            states = new
        return states

    def bytes_received_since_send(self, x: str) -> int:
        return sum(max(0, q.length) for q in self.s[x].received)

    def rwnd_floor(self, x: str) -> int:
        """Smallest rwnd x may advertise (Rule 1: shrink only by data just received)."""
        return max(0, self.s[x].rwnd - self.bytes_received_since_send(x))

    # ------------------------------------------------------------------
    # validity check
    # ------------------------------------------------------------------
    def check(self, x: str, p: Packet) -> List[str]:
        y = other(x)
        st, peer = self.s[x], self.s[y]
        reasons: List[str] = []

        # V1 - length
        if p.length < 1:
            reasons.append(f"len={p.length}: every packet must carry at least 1 byte (length >= 1)")

        # V2 - field ranges
        if p.seq < 0:
            reasons.append(f"seq={p.seq}: sequence numbers cannot be negative")
        if p.ack < 0:
            reasons.append(f"ack={p.ack}: acknowledgment numbers cannot be negative")
        if p.rwnd < 0:
            reasons.append(f"rwnd={p.rwnd}: a receive window cannot be negative")

        # V3 - sequence number
        exp = self.expected_seq(x)
        if p.seq != exp and p.seq >= 0:
            if st.must_retransmit:
                reasons.append(
                    f"seq={p.seq}: {x} has received the third duplicate ACK (ack={st.snd_una}), "
                    f"so its next packet must be the fast retransmission with seq={st.snd_una}")
            elif st.cursor < st.snd_next and p.seq != st.cursor:
                reasons.append(
                    f"seq={p.seq}: Go-Back-N - {x} went back and must resend in order; "
                    f"next seq must be {st.cursor}")
            elif p.seq < exp:
                reasons.append(
                    f"seq={p.seq}: retransmits bytes already sent, but {x} has not received three "
                    f"duplicate ACKs (there is no timeout); expected seq={exp}")
            else:
                reasons.append(
                    f"seq={p.seq}: skips bytes {exp}-{p.seq - 1}; TCP sends bytes in order, "
                    f"expected seq={exp}")

        # V4 - acknowledgment number
        opts = self.ack_options(x)
        if p.ack not in opts and p.ack >= 0:
            if p.ack < st.rcv_next:
                reasons.append(
                    f"ack={p.ack}: cumulative ACK moved backwards (last ack sent by {x} was {st.rcv_next})")
            elif p.ack > peer.snd_next:
                reasons.append(
                    f"ack={p.ack}: acknowledges byte {p.ack - 1}, but {y} has only sent bytes "
                    f"up to {peer.snd_next - 1}")
            else:
                reasons.append(
                    f"ack={p.ack}: Go-Back-N receiver accepts only in-order data, so the ack can "
                    f"only be one of {sorted(opts)}")

        # V5 - flow control (sender side)
        if p.length >= 1 and p.seq >= 0 and p.end > st.peer_edge:
            usable = st.peer_edge - exp
            probe = usable <= 0 and p.length == 1 and p.seq == exp
            if not probe:
                extra = (" (only a 1-byte zero-window probe is allowed when the window is full)"
                         if usable <= 0 else "")
                reasons.append(
                    f"seq+len={p.end}: exceeds {y}'s advertised window, which ends at byte "
                    f"{st.peer_edge - 1} (ack {st.peer_ack} + rwnd {st.peer_rwnd}){extra}")

        # V6 - rwnd behaviour (receiver side, fixed game rule)
        floor = self.rwnd_floor(x)
        if p.rwnd >= 0 and p.rwnd < floor:
            got = self.bytes_received_since_send(x)
            reasons.append(
                f"rwnd={p.rwnd}: {x}'s last rwnd was {st.rwnd} and it received {got} byte(s) since, "
                f"so rwnd cannot be smaller than {floor}")
        return reasons

    # ------------------------------------------------------------------
    # state update
    # ------------------------------------------------------------------
    def apply(self, x: str, p: Packet) -> List[str]:
        """Send p from x to the other side.  Works for any values (impossible
        packets are applied too while a scenario is open, so that turn order
        does not reveal anything; the referee restores a snapshot later)."""
        y = other(x)
        st, rx = self.s[x], self.s[y]
        notes: List[str] = []

        # --- notes about what x is doing --------------------------------
        exp = self.expected_seq(x)
        usable = st.peer_edge - exp
        if st.must_retransmit and p.seq == st.snd_una:
            notes.append("fast retransmit after 3 dup ACKs")
        elif p.seq < st.snd_next:
            notes.append("Go-Back-N resend")
        if usable <= 0 and p.length == 1 and p.end > st.peer_edge:
            notes.append("zero-window probe")
        if st.sent_any and not st.received:
            notes.append("sent again (window update)")
        opts = self.ack_options(x)
        if p.ack == st.rcv_next and st.received:
            if len(opts) > 1:
                notes.append("pretends loss: did not accept the segment")
            else:
                notes.append("out-of-order segment discarded")
        if p.rwnd == 0:
            notes.append("rwnd=0 (zero window)")

        # --- sender x ---------------------------------------------------
        if st.must_retransmit and p.seq == st.snd_una:
            st.must_retransmit = False
            st.dup_count = 0
        st.cursor = p.seq + max(p.length, 0)
        st.snd_next = max(st.snd_next, st.cursor)
        st.rcv_next = p.ack
        st.rwnd = p.rwnd
        st.received = []
        st.sent_since_rcv = True
        st.sent_any = True

        # --- receiver y ---------------------------------------------------
        rx.received.append(p)
        rx.peer_ack, rx.peer_rwnd = p.ack, p.rwnd
        if p.ack > rx.snd_una:                       # new data acknowledged
            rx.snd_una = p.ack
            rx.dup_count = 0
            rx.must_retransmit = False
            rx.cursor = max(rx.cursor, p.ack)
        elif (rx.last_ack_rcvd is not None and p.ack == rx.last_ack_rcvd
              and rx.snd_una < rx.snd_next and rx.sent_since_rcv):
            rx.dup_count += 1
            notes.append(f"dup ACK #{rx.dup_count} for {y}")
            if rx.dup_count >= 3:
                rx.must_retransmit = True
                notes.append(f"{y} must retransmit seq={rx.snd_una} next")
        rx.last_ack_rcvd = p.ack
        rx.sent_since_rcv = False
        return notes
