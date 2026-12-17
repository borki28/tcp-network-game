"""
timeline.py - packet timeline graph (like the segment exchange diagrams of the
lecture slides): two vertical time lines, one arrow per packet.

Used in three ways:
  * live window during the game          (TimelineView, needs a display)
  * PNG export ("graph" command / end)  (save_timeline)
  * from a log file afterwards:         python timeline.py logs/<game>.jsonl -o out.png

During the game the graph never reveals whether a packet is valid: packets
of an open scenario look exactly like valid ones.  Impossible packets turn
red and cancelled packets turn grey only after the scenario is finished.
Explanatory notes (dup ACKs, retransmissions, ...) are shown only in the
final graph, after the game.
"""
import json
import sys

COL = {"A": "#1565c0", "B": "#2e7d32"}
RED, GREY, ORANGE, PURPLE = "#c62828", "#9e9e9e", "#ef6c00", "#6a1b9a"
STEP, DROP = 1.0, 0.72
XS = {"A": 0.0, "B": 1.0}


def draw(ax, events, score, names=None, final=False, last=None):
    """Draw events (list of referee event dicts) on a matplotlib Axes."""
    names = names or {"A": "A (server)", "B": "B (client)"}
    ax.clear()
    evs = events if last is None else events[-last:]
    n_first = evs[0]["n"] if evs else 1
    n_last = evs[-1]["n"] if evs else 1
    y_top = -(n_first - 1) * STEP + 0.9
    y_bot = -n_last * STEP - 0.4
    ax.set_xlim(-0.55, 2.25 if final else 2.6)
    ax.set_ylim(y_bot, y_top + 0.8)
    ax.axis("off")
    for s in ("A", "B"):
        ax.plot([XS[s], XS[s]], [y_bot, y_top], color="#424242", lw=2, zorder=1)
        ax.text(XS[s], y_top + 0.15, names[s], ha="center", va="bottom",
                fontsize=11, fontweight="bold", color=COL[s])
    ax.set_title(f"TCP Game - packet timeline        Score:  A {score['A']}  :  {score['B']} B",
                 fontsize=12, loc="left")

    for ev in evs:
        y = -(ev["n"] - 1) * STEP
        side = ev["side"]
        x0 = XS[side]
        x1 = XS["B" if side == "A" else "A"]
        st = ev["status"]
        if ev["kind"] == "TIMEOUT":
            ax.plot([x0], [y - DROP / 2], marker="X", color=PURPLE, ms=11, zorder=3)
            ax.text(0.5, y - DROP / 2, f"#{ev['n']}  {side} did not respond in time",
                    ha="center", va="center", fontsize=8.5, color=PURPLE,
                    bbox=dict(fc="white", ec=PURPLE, lw=0.6, alpha=0.9))
        else:
            if ev["kind"] == "ERROR":
                color, ls = ORANGE, "--" if st == "wrong" else "-"
                label = f"#{ev['n']}  ERROR"
            else:
                seq, ack, rwnd, ln = ev["pkt"]
                label = f"#{ev['n']}  seq={seq}  ack={ack}  rwnd={rwnd}  len={ln}"
                color, ls = COL[side], "-"
                if st == "impossible":
                    color, label = RED, label + "   (impossible)"
                elif st == "cancelled":
                    color, ls, label = GREY, "--", label + "   (cancelled)"
            ax.annotate("", xy=(x1, y - DROP), xytext=(x0, y),
                        arrowprops=dict(arrowstyle="-|>", color=color, lw=1.6, ls=ls,
                                        shrinkA=0, shrinkB=0, mutation_scale=14), zorder=2)
            ax.text(0.5, y - DROP / 2 + 0.02, label, ha="center", va="center", fontsize=8.5,
                    color=color, bbox=dict(fc="white", ec="none", alpha=0.88, pad=1.2), zorder=4)
            if final:
                extra = []
                if st == "impossible" and ev.get("reasons"):
                    extra.append(ev["reasons"][0])
                elif st == "ok" and ev.get("notes"):
                    extra.append("; ".join(ev["notes"]))
                if extra:
                    txt = extra[0] if len(extra[0]) < 95 else extra[0][:92] + "..."
                    ax.text(0.5, y - DROP / 2 - 0.27, txt, ha="center", va="center", fontsize=7,
                            style="italic", color=RED if st == "impossible" else "#555555", zorder=4,
                            bbox=dict(fc="white", ec="none", alpha=0.85, pad=0.6))
        if ev.get("result"):
            good = ("+" in ev["result"])
            rtxt = ev["result"]
            if not final and rtxt.startswith("Scenario"):
                rtxt = rtxt.split(" - ")[0] + ": " + rtxt.rsplit(": ", 1)[1]
            ax.text(1.08, y - DROP / 2, rtxt, ha="left", va="center", fontsize=8,
                    fontweight="bold", color="#2e7d32" if good else RED)


def save_timeline(events, score, path, names=None, final=True):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    n = max(1, len(events))
    fig = Figure(figsize=(12.5 if final else 11, 1.6 + 0.62 * n))
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.02, 0.01, 0.96, 1 - 0.9 / (1.6 + 0.62 * n)])
    draw(ax, events, score, names, final=final)
    fig.savefig(path, dpi=110)
    return path


class TimelineView:
    """Live timeline window that is redrawn after every event."""

    def __init__(self, title="TCP Game", names=None, last=22):
        self.names = names
        self.last = last
        self.fig = None
        try:
            import matplotlib
            try:
                matplotlib.use("TkAgg")
            except Exception:
                pass
            import matplotlib.pyplot as plt
            if matplotlib.get_backend().lower() in ("agg", "pdf", "svg", "ps", "template"):
                raise RuntimeError("no interactive backend")
            self.plt = plt
            plt.ion()
            self.fig, self.ax = plt.subplots(figsize=(10, 8.5))
            try:
                self.fig.canvas.manager.set_window_title(title)
            except Exception:
                pass
            self.fig.subplots_adjust(left=0.02, right=0.98, top=0.93, bottom=0.01)
            plt.show(block=False)
            self.ok = True
        except Exception as exc:          # no display / no Tk: keep playing without a window
            self.ok = False
            self.error = str(exc)

    def update(self, events, score):
        if not self.ok:
            return
        try:
            draw(self.ax, events, score, self.names, final=False, last=self.last)
            self.fig.canvas.draw_idle()
            self.fig.canvas.flush_events()
        except Exception:
            self.ok = False

    def pump(self):
        if self.ok:
            try:
                self.fig.canvas.flush_events()
            except Exception:
                self.ok = False


# ----------------------------------------------------------------------
# rebuild a timeline from a log file
# ----------------------------------------------------------------------
def replay_log(path):
    """Replay the raw actions stored in a log through a fresh Referee."""
    from referee import Referee
    from tcpmodel import Packet
    header, actions = None, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            if rec.get("rec") == "header":
                header = rec
            elif rec.get("rec") == "event":
                actions.append(rec)
    ref = Referee(first=header.get("first", "A") if header else "A")
    for a in actions:
        if a["kind"] == "PKT":
            ref.packet(a["side"], Packet(*a["pkt"]))
        elif a["kind"] == "ERROR":
            ref.error(a["side"])
        elif a["kind"] == "TIMEOUT":
            ref.timeout(a["side"], header.get("timeout", 60) if header else 60)
    names = header.get("names") if header else None
    return ref, names


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Draw the packet timeline of a logged game")
    ap.add_argument("log", help="logs/<game>.jsonl written by the game")
    ap.add_argument("-o", "--out", default=None, help="output PNG file")
    a = ap.parse_args()
    ref, names = replay_log(a.log)
    out = a.out or a.log.rsplit(".", 1)[0] + "_timeline.png"
    save_timeline(ref.events, ref.score, out, names, final=True)
    print(f"saved {out}  ({len(ref.events)} events, score {ref.score_text()})")
