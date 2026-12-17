"""
player.py - one program of the TCP Game (one player).

Run it through server.py (player A, listens) and client.py (player B, connects).
The same code is used for both roles; only the socket setup differs.

Structure of the program:
  * a reader thread turns socket messages into events in a queue
  * a stdin thread turns typed lines into events in the same queue
  * the main thread takes events from the queue, feeds the Referee,
    runs the response timer (Rule 3), lets the machine play (auto mode)
    and keeps the live timeline window responsive.
"""
import argparse
import datetime
import json
import os
import queue
import random
import socket
import sys
import threading
import time

from bot import Bot
from protocol import PROTOCOL_VERSION, LineReader, encode, packet_from_msg, packet_msg, parse_move
from referee import Referee
from tcpmodel import other
import timeline

HELP = """Commands
  seq ack rwnd len      send a packet, e.g.  10 20 100 10   (also: seq=10 ack=20 rwnd=100 len=10)
  ERROR  (or e)         declare that the packet you received is impossible
  status                score, whose turn it is, remaining time, last packets
  history               all packets exchanged so far
  graph                 save the timeline graph as a PNG now
  help                  this text
  quit                  end the game (Rule 4: the game has no time limit)"""


class Player:
    def __init__(self, a, role):
        self.a = a
        self.role = role
        self.me = "A" if role == "server" else "B"
        self.peer = other(self.me)
        self.q = queue.Queue()
        self.over = False
        self.use_color = (not a.no_color) and sys.stdout.isatty()
        if os.name == "nt":
            os.system("")                     # enable ANSI colours on Windows 10+
        os.makedirs(a.log_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.base = os.path.join(a.log_dir, f"game_{stamp}_{self.me}")
        self.txt = open(self.base + ".txt", "w", encoding="utf-8")
        self.jsonl = open(self.base + ".jsonl", "w", encoding="utf-8")
        self.script = []
        if a.script:
            with open(a.script, encoding="utf-8") as f:
                self.script = [ln.rstrip("\n") for ln in f]
        self.script_ready = 0.0
        self.bot_ready = 0.0
        self.deadline = None
        self.warned = False
        self.view = None
        self.win = None

    # ------------------------------------------------------------------
    # output
    # ------------------------------------------------------------------
    CODES = {"red": "31", "green": "32", "yellow": "33", "blue": "34", "magenta": "35",
             "cyan": "36", "bold": "1", "dim": "2"}

    def say(self, text, color=None):
        if color and self.use_color:
            print(f"\033[{self.CODES[color]}m{text}\033[0m", flush=True)
        else:
            print(text, flush=True)
        self.txt.write(text + "\n")
        self.txt.flush()
        if self.win:
            self.win.append(text, color)

    def who(self, s):
        return f"{s} (you)" if s == self.me else s

    # ------------------------------------------------------------------
    # connection and handshake
    # ------------------------------------------------------------------
    def connect(self):
        a = self.a
        if self.role == "server":
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((a.host, a.port))
            srv.listen(1)
            self.say(f"Server (player A) listening on {a.host}:{a.port} ...", "cyan")
            self.sock, addr = srv.accept()
            srv.close()
            self.say(f"Client connected from {addr[0]}:{addr[1]}", "cyan")
        else:
            self.say(f"Client (player B) connecting to {a.host}:{a.port} ...", "cyan")
            t0 = time.time()
            while True:
                try:
                    self.sock = socket.create_connection((a.host, a.port), timeout=5)
                    break
                except OSError:
                    if time.time() - t0 > 60:
                        raise SystemExit("could not connect to the server")
                    time.sleep(0.5)
            self.sock.settimeout(None)
            self.say("Connected to the server.", "cyan")
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.msgs = LineReader(self.sock).messages()

        kind = "machine" if a.bot else "human"
        hello = {"type": "HELLO", "version": PROTOCOL_VERSION, "side": self.me,
                 "name": a.name or ("machine" if a.bot else "player"), "kind": kind}
        if self.role == "server":
            hello.update(timeout=a.timeout, first=a.first)
            self.send(hello)
            peer = next(self.msgs)
            self.limit, self.first = a.timeout, a.first
        else:
            peer = next(self.msgs)
            self.send(hello)
            self.limit, self.first = float(peer["timeout"]), peer["first"]
        if peer.get("type") != "HELLO" or peer.get("version") != PROTOCOL_VERSION:
            raise SystemExit("handshake failed")
        kinds = {self.me: kind, self.peer: peer.get("kind", "human")}
        self.names = {s: f"{s} ({'server' if s == 'A' else 'client'}"
                         f"{', machine' if kinds[s] == 'machine' else ''})" for s in ("A", "B")}
        n_bots = list(kinds.values()).count("machine")
        self.mode = {0: "two-player mode (human vs. human)", 1: "auto mode (human vs. machine)",
                     2: "machine vs. machine (test)"}[n_bots]

    def send(self, msg):
        self.sock.sendall(encode(msg))

    # ------------------------------------------------------------------
    # logging
    # ------------------------------------------------------------------
    def log(self, rec):
        self.jsonl.write(json.dumps(rec) + "\n")
        self.jsonl.flush()

    # ------------------------------------------------------------------
    # game
    # ------------------------------------------------------------------
    def setup(self):
        a = self.a
        self.ref = Referee(first=self.first)
        self.bot = None
        if a.bot:
            rng = random.Random(a.seed) if a.seed is not None else random.Random()
            self.bot = Bot(self.me, self.ref, traps=not a.no_traps, pretend=not a.no_pretend,
                           trap_prob=a.trap_prob, pretend_prob=a.pretend_prob, rng=rng)
        self.log({"rec": "header", "side": self.me, "mode": self.mode, "first": self.first,
                  "timeout": self.limit, "names": self.names,
                  "bot": ({"traps": not a.no_traps, "pretend": not a.no_pretend} if a.bot else None),
                  "start": datetime.datetime.now().isoformat(timespec="seconds")})
        self.say("=" * 70, "bold")
        self.say(f" TCP GAME  -  {self.mode}", "bold")
        self.say(f" You are {self.names[self.me]}.  Opponent: {self.names[self.peer]}", "bold")
        if self.bot:
            self.say(f" Machine settings: deliberate impossible packets "
                     f"{'OFF' if a.no_traps else 'ON'}, pretending loss {'OFF' if a.no_pretend else 'ON'}",
                     "bold")
        self.say(f" Start: seq=0 ack=0 rwnd=100 on both sides.  {self.first} sends first.  "
                 f"Response time limit: {self.limit:g} s", "bold")
        self.say(f" Score: {self.ref.score_text()}", "bold")
        self.say("=" * 70, "bold")
        if not a.no_gui:
            try:
                from gui import GameWindow
                self.win = GameWindow(self)
            except Exception as exc:      # no display / no tkinter: text interface only
                self.win = None
                self.say(f"(game window not available: {exc}; playing in the terminal, "
                         f"the graph is saved as PNG)", "dim")
        if not self.bot:
            if self.win:
                self.say("Enter packets in the window (or type them here in the terminal).", "dim")
            self.say(HELP, "dim")

    def prompt(self):
        if self.bot or self.script:
            return
        if self.win:
            self.say(f"Your turn ({self.me}).", "yellow")
            return
        self.say(f"Your turn ({self.me}). Enter: seq ack rwnd len  |  ERROR      "
                 f"[limit {self.limit:g} s]", "yellow")

    def after_event(self):
        if self.view:
            self.view.update(self.ref.events, self.ref.score)
        if self.win:
            self.win.redraw(self.ref.events, self.ref.score)
        now = time.monotonic()
        if self.ref.turn == self.me:
            self.deadline = now + self.limit
            self.warned = False
            self.bot_ready = now + self.a.bot_delay
            self.script_ready = max(self.script_ready, now + self.a.script_delay)
            self.prompt()
        else:
            self.deadline = None
            self.say(f"Waiting for {self.peer} ...", "dim")

    def print_event(self, ev):
        s = ev["side"]
        if ev["kind"] == "PKT":
            seq, ack, rwnd, ln = ev["pkt"]
            color = "blue" if s == "A" else "green"
            self.say(f"[#{ev['n']}] {self.who(s)} -> {self.who(other(s))}:  "
                     f"seq={seq} ack={ack} rwnd={rwnd} len={ln}", color)
        elif ev["kind"] == "ERROR":
            self.say(f"[#{ev['n']}] {self.who(s)} -> {self.who(other(s))}:  ERROR", "magenta")
        else:
            self.say(f"[#{ev['n']}] {self.who(s)}: no response within {self.limit:g} s", "magenta")

    def apply(self, side, action):
        if action[0] == "PKT":
            res = self.ref.packet(side, action[1])
        elif action[0] == "ERROR":
            res = self.ref.error(side)
        else:
            res = self.ref.timeout(side, self.limit)
        ev = self.ref.events[-1]
        self.log({"rec": "event", "n": ev["n"], "kind": ev["kind"], "side": side, "pkt": ev["pkt"],
                  "t": datetime.datetime.now().isoformat(timespec="seconds")})
        self.print_event(ev)
        for line in res.lines:
            self.say("   >> " + line, "red" if "Score" not in line else "bold")
        if res.resolved:
            self.log({"rec": "result", "n": ev["n"], "text": res.lines, "score": dict(self.ref.score)})
        if res.turn_note:
            self.say("   .. " + res.turn_note, "yellow")
        self.after_event()

    def act(self, action):
        """Our own move (typed, scripted or chosen by the machine)."""
        if self.ref.turn != self.me:
            self.say(f"Not your turn - waiting for {self.peer}. (Nothing was sent.)", "yellow")
            return
        if action[0] == "PKT":
            msg = packet_msg(action[1])
        else:
            msg = {"type": action[0]}
        msg["n"] = len(self.ref.events) + 1
        msg["score"] = [self.ref.score["A"], self.ref.score["B"]]
        self.send(msg)
        self.apply(self.me, action)

    def on_net(self, m):
        t = m.get("type")
        if t == "BYE":
            self.say(f"{self.peer} ended the game.", "cyan")
            self.over = True
            return
        if t not in ("PKT", "ERROR", "TIMEOUT"):
            return
        if self.ref.turn != self.peer:
            # cannot happen with two correct programs (turn-based); handle gracefully
            self.say(f"Protocol problem: {self.peer} sent a message although it was not its turn "
                     f"- ignored.", "red")
            return
        mine = [self.ref.score["A"], self.ref.score["B"]]
        if m.get("n") != len(self.ref.events) + 1 or m.get("score") != mine:
            self.say(f"Warning: programs out of sync (event {m.get('n')} vs "
                     f"{len(self.ref.events) + 1}, score {m.get('score')} vs {mine}).", "red")
            if self.role == "client" and isinstance(m.get("score"), list):
                self.ref.score = {"A": m["score"][0], "B": m["score"][1]}   # server is authoritative
        if t == "PKT":
            try:
                action = ("PKT", packet_from_msg(m))
            except (KeyError, ValueError, TypeError):
                self.say("Malformed packet received - treated as ERROR-worthy garbage, ignored.", "red")
                return
        else:
            action = (t,)
        self.apply(self.peer, action)

    def on_line(self, line):
        cmd = line.strip()
        low = cmd.lower()
        if not cmd:
            return
        if low in ("help", "h", "?"):
            self.say(HELP)
        elif low in ("status", "s"):
            self.status()
        elif low in ("history", "hist"):
            self.history()
        elif low in ("graph", "g"):
            path = timeline.save_timeline(self.ref.events, self.ref.score,
                                          self.base + "_timeline_now.png", self.names, final=False)
            self.say(f"Timeline saved: {path}", "cyan")
        elif low in ("quit", "exit", "q"):
            self.quit()
        else:
            mv = parse_move(cmd)
            if mv[0] == "BAD":
                self.say("Not sent: " + mv[1], "yellow")
            else:
                self.act(mv)

    def _next_script_line(self):
        for ln in self.script:
            if ln.strip() and not ln.strip().startswith("#"):
                return ln.strip()
        return ""

    def run_script_line(self):
        while self.script:
            line = self.script.pop(0).strip()
            if not line or line.startswith("#"):
                continue
            self.say(f"(script) {line}", "dim")
            up = line.upper()
            if up.startswith("WAIT"):
                self.script_ready = time.monotonic() + float(line.split()[1])
                return
            if up == "QUIT":
                self.quit()
                return
            if up in ("STATUS", "HISTORY", "GRAPH"):
                self.on_line(line)
                continue
            mv = parse_move(line)
            if mv[0] == "BAD":
                self.say("script line ignored: " + mv[1], "red")
                continue
            self.act(mv)
            self.script_ready = time.monotonic() + self.a.script_delay
            return

    def status(self):
        r = self.ref
        self.say(f"Score: {r.score_text()}   |   turn: {r.turn}   |   mode: {self.mode}", "bold")
        if self.deadline:
            self.say(f"Time left for you: {max(0, self.deadline - time.monotonic()):.0f} s")
        last = {s: None for s in ("A", "B")}
        for ev in r.events:
            if ev["kind"] == "PKT" and ev["status"] not in ("impossible", "cancelled"):
                last[ev["side"]] = ev
        for s in (self.me, self.peer):
            ev = last[s]
            txt = "-" if ev is None else "#%d seq=%d ack=%d rwnd=%d len=%d" % ((ev["n"],) + tuple(ev["pkt"]))
            self.say(f"  last packet from {self.who(s)}: {txt}")

    def history(self):
        if not self.ref.events:
            self.say("(no packets yet)")
        for ev in self.ref.events:
            tag = {"impossible": "  [impossible]", "cancelled": "  [cancelled]",
                   "wrong": "  [wrong ERROR]"}.get(ev["status"], "")
            if ev["kind"] == "PKT":
                body = "seq=%d ack=%d rwnd=%d len=%d" % tuple(ev["pkt"])
            elif ev["kind"] == "ERROR":
                body = "ERROR"
            else:
                body = "timeout"
            self.say(f"  #{ev['n']:<3} {ev['side']} -> {other(ev['side'])}  {body}{tag}")

    def quit(self):
        if not self.over:
            try:
                self.send({"type": "BYE", "reason": "quit"})
            except OSError:
                pass
        self.over = True

    # ------------------------------------------------------------------
    # threads and main loop
    # ------------------------------------------------------------------
    def net_loop(self):
        try:
            for m in self.msgs:
                self.q.put(("net", m))
        except (OSError, ValueError):
            pass
        self.q.put(("closed", None))

    def stdin_loop(self):
        while True:
            line = sys.stdin.readline()
            if not line:
                return
            self.q.put(("stdin", line))

    def run(self):
        self.connect()
        self.setup()
        threading.Thread(target=self.net_loop, daemon=True).start()
        if not self.bot:
            threading.Thread(target=self.stdin_loop, daemon=True).start()
        self.after_event()
        while not self.over:
            try:
                kind, data = self.q.get(timeout=0.05)
            except queue.Empty:
                kind = None
            if kind == "net":
                self.on_net(data)
            elif kind == "closed":
                self.say("Connection closed by the other program.", "cyan")
                self.over = True
            elif kind == "stdin":
                self.on_line(data)
            if self.over:
                break
            now = time.monotonic()
            if self.script and self.ref.turn != self.me and now >= self.script_ready \
                    and self._next_script_line().upper() == "QUIT":
                self.run_script_line()          # a script may end the game at any time
                break
            if self.ref.turn == self.me:
                if self.a.max_events and len(self.ref.events) >= self.a.max_events:
                    self.quit()
                    break
                if self.bot and now >= self.bot_ready:
                    self.act(self.bot.decide())
                elif self.script and now >= self.script_ready:
                    self.run_script_line()
                elif self.deadline is not None:
                    left = self.deadline - now
                    if left <= 0:
                        self.act(("TIMEOUT",))
                    elif left <= 10 and not self.warned and self.limit > 15 and not self.bot:
                        self.warned = True
                        self.say(f"   {left:.0f} s left to respond!", "yellow")
            if self.view:
                self.view.pump()
            if self.win:
                if self.win.closed:
                    self.quit()
                    break
                my = self.ref.turn == self.me
                left = (self.deadline - now) if (my and self.deadline is not None) else None
                self.win.refresh(my, left)
                self.win.pump()
        self.finish()

    def finish(self):
        r = self.ref
        self.say("=" * 70, "bold")
        self.say(f" GAME OVER - final score: {r.score_text()}", "bold")
        path = timeline.save_timeline(r.events, r.score, self.base + "_timeline.png", self.names, final=True)
        self.log({"rec": "final", "score": dict(r.score), "events": len(r.events)})
        self.say(f" Log: {self.base}.txt / .jsonl     Timeline graph: {path}", "bold")
        self.say("=" * 70, "bold")
        try:
            self.sock.close()
        except OSError:
            pass
        if self.win and not self.a.script and self.a.max_events == 0:
            self.say("Close the game window to exit.", "dim")
            self.win.game_over(r.events, r.score)
        elif self.win:
            try:
                self.win.on_close()
            except Exception:
                pass
        if self.view and not self.bot and not self.a.script:
            try:
                timeline.draw(self.view.ax, r.events, r.score, self.names, final=True)
                self.view.fig.canvas.draw_idle()
                self.say("Close the timeline window to exit.", "dim")
                self.view.plt.ioff()
                self.view.plt.show()
            except Exception:
                pass


def main(role):
    ap = argparse.ArgumentParser(
        description=f"TCP Game - {role} program ({'player A, listens' if role == 'server' else 'player B, connects'})")
    ap.add_argument("--host", default="127.0.0.1", help="server address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=5000, help="TCP port (default 5000)")
    ap.add_argument("--name", default=None, help="player name shown to the other side")
    ap.add_argument("--bot", action="store_true", help="this side is played by the machine (auto mode)")
    ap.add_argument("--no-traps", action="store_true", help="machine never sends impossible packets on purpose")
    ap.add_argument("--no-pretend", action="store_true", help="machine never pretends a packet was lost")
    ap.add_argument("--demo", action="store_true", help="same as --no-traps --no-pretend (demo setting)")
    ap.add_argument("--trap-prob", type=float, default=0.15, help="probability of a deliberate impossible packet")
    ap.add_argument("--pretend-prob", type=float, default=0.2, help="probability of pretending a loss")
    ap.add_argument("--seed", type=int, default=None, help="random seed for the machine")
    ap.add_argument("--bot-delay", type=float, default=1.5, help="seconds the machine waits before answering")
    if role == "server":
        ap.add_argument("--timeout", type=float, default=60.0, help="response time limit in seconds (default 60)")
        ap.add_argument("--first", choices=["A", "B"], default="A", help="who sends the first packet (default A)")
    ap.add_argument("--script", default=None, help="file with moves to play automatically (testing)")
    ap.add_argument("--script-delay", type=float, default=0.8, help="seconds between scripted moves")
    ap.add_argument("--max-events", type=int, default=0, help="end the game after this many events (testing)")
    ap.add_argument("--place", choices=["auto", "left", "right", "none"], default="auto",
                    help="window position: auto = A on the left half, B on the right half of the screen")
    ap.add_argument("--no-gui", action="store_true", help="no game window: play in the terminal only (PNG is still saved)")
    ap.add_argument("--no-color", action="store_true", help="no coloured terminal output")
    ap.add_argument("--log-dir", default="logs", help="folder for logs and graphs (default logs)")
    a = ap.parse_args()
    if a.demo:
        a.no_traps = a.no_pretend = True
    if role == "client":
        a.timeout, a.first = None, None
    try:
        Player(a, role).run()
    except KeyboardInterrupt:
        print("\ninterrupted")
