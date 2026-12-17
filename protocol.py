"""
protocol.py - message format on the socket and parsing of what the user types.

Every message is one JSON object on one line (UTF-8, terminated by '\\n').

  {"type":"HELLO", "version":1, "side":"A", "name":"...", "kind":"human|machine",
   "timeout":60, "first":"A"}                       (timeout/first only from the server)
  {"type":"PKT",   "n":5, "score":[0,0], "seq":10, "ack":20, "rwnd":100, "len":10}
  {"type":"ERROR", "n":6, "score":[0,0]}
  {"type":"TIMEOUT","n":7, "score":[0,0]}
  {"type":"BYE",   "reason":"quit"}

"n" is the number the event will get in both histories and "score" is the
sender's score (A, B) before the event; the receiver compares both with its
own values to make sure the two programs are in agreement.
"""
import json
import re

from tcpmodel import Packet

PROTOCOL_VERSION = 1


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


class LineReader:
    """Splits the TCP byte stream into JSON messages."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def messages(self):
        while True:
            data = self.sock.recv(4096)
            if not data:
                return
            self.buf += data
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                line = line.strip()
                if line:
                    yield json.loads(line.decode("utf-8"))


def packet_from_msg(msg: dict) -> Packet:
    return Packet(int(msg["seq"]), int(msg["ack"]), int(msg["rwnd"]), int(msg["len"]))


def packet_msg(p: Packet) -> dict:
    return {"type": "PKT", "seq": p.seq, "ack": p.ack, "rwnd": p.rwnd, "len": p.length}


_INT = re.compile(r"-?\d+")


def parse_move(text: str):
    """Parse a move typed by a player.

    Returns ("ERROR",), ("PKT", Packet) or ("BAD", message).
    Accepted forms:  "10 20 100 10"   "10,20,100,10"   "seq=10 ack=20 rwnd=100 len=10"
    """
    t = text.strip()
    if t.lower() in ("error", "err", "e"):
        return ("ERROR",)
    cleaned = re.sub(r"(seq|ack|rwnd|length|len)", " ", t, flags=re.I)
    if re.search(r"[^\s,;:=\-\d]", cleaned) or re.search(r"\d\.\d", t):
        return ("BAD", "use whole numbers: seq ack rwnd len  (e.g. 10 20 100 10) or ERROR")
    nums = [int(v) for v in _INT.findall(cleaned)]
    if len(nums) != 4:
        return ("BAD", f"expected 4 numbers (seq ack rwnd len), got {len(nums)}")
    return ("PKT", Packet(*nums))
