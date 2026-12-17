"""
gui.py - graphical game window (tkinter + matplotlib).

One window per program:
  * top     : score, whose turn it is, remaining response time
  * left    : live packet timeline graph
  * right   : packet entry (seq, ack, rwnd, len), Send / ERROR buttons,
              Status / History / Save graph / Quit buttons and the message log

The window only collects input and shows output: every move goes through
exactly the same Player.act() path as a typed move, so the GUI and the text
interface (which keeps working in the terminal) behave identically.
"""
import tkinter as tk
from tkinter import font as tkfont

from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

import timeline
from tcpmodel import Packet

COLORS = {"red": "#c62828", "green": "#2e7d32", "yellow": "#b26a00", "blue": "#1565c0",
          "magenta": "#8e24aa", "cyan": "#00838f", "bold": "#000000", "dim": "#757575", None: "#212121"}


class GameWindow:
    def __init__(self, player):
        self.player = player
        self.closed = False
        me = player.me
        self.root = tk.Tk()
        self.root.title(f"TCP Game - player {player.names[me]}  -  {player.mode}")
        self.place_window(getattr(player.a, "place", "auto"))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        big = tkfont.Font(size=18, weight="bold")
        mid = tkfont.Font(size=13, weight="bold")

        # ---- top bar -----------------------------------------------------
        top = tk.Frame(self.root, padx=10, pady=6)
        top.pack(side=tk.TOP, fill=tk.X)
        self.score_var = tk.StringVar(value="A 0 : 0 B")
        self.turn_var = tk.StringVar(value="")
        self.time_var = tk.StringVar(value="")
        tk.Label(top, text=f"You: {player.names[me]}", font=mid,
                 fg=timeline.COL[me]).pack(side=tk.LEFT, padx=(0, 25))
        tk.Label(top, text="Score:", font=big).pack(side=tk.LEFT)
        tk.Label(top, textvariable=self.score_var, font=big).pack(side=tk.LEFT, padx=(6, 30))
        self.turn_lbl = tk.Label(top, textvariable=self.turn_var, font=mid)
        self.turn_lbl.pack(side=tk.LEFT, padx=10)
        self.time_lbl = tk.Label(top, textvariable=self.time_var, font=mid)
        self.time_lbl.pack(side=tk.RIGHT)

        if self.narrow:
            # half-screen window: control panel at the bottom (fixed height),
            # timeline graph gets all the remaining space above it
            right = tk.Frame(self.root, padx=10, pady=4)
            right.pack(side=tk.BOTTOM, fill=tk.X)
            left = tk.Frame(self.root)
            left.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        else:
            body = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, sashrelief=tk.RAISED)
            body.pack(fill=tk.BOTH, expand=True)
            left = tk.Frame(body)

        # ---- timeline graph ---------------------------------------------
        self.fig = Figure(figsize=(7, 7))
        self.ax = self.fig.add_axes([0.02, 0.01, 0.96, 0.9 if self.narrow else 0.93])
        self.canvas = FigureCanvasTkAgg(self.fig, master=left)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        if not self.narrow:
            body.add(left, minsize=520, stretch="always")
            right = tk.Frame(body, padx=10, pady=8)
            body.add(right, minsize=400)

        # ---- control panel ---------------------------------------------

        box = tk.LabelFrame(right, text="Send a packet", font=mid, padx=10, pady=8)
        box.pack(fill=tk.X)
        self.entries = {}
        for i, name in enumerate(("seq", "ack", "rwnd", "len")):
            tk.Label(box, text=name, font=mid).grid(row=0, column=i, padx=4)
            e = tk.Entry(box, width=8, font=mid, justify="center")
            e.grid(row=1, column=i, padx=4, pady=(0, 8))
            e.bind("<Return>", lambda _ev: self.send_packet())
            self.entries[name] = e
        btns = tk.Frame(box)
        btns.grid(row=2, column=0, columnspan=4, sticky="ew")
        self.send_btn = tk.Button(btns, text="Send packet", font=mid, width=13,
                                  command=self.send_packet)
        self.send_btn.pack(side=tk.LEFT, padx=4)
        self.err_btn = tk.Button(btns, text="ERROR", font=mid, width=10, fg="#c62828",
                                 command=self.send_error)
        self.err_btn.pack(side=tk.LEFT, padx=4)
        self.hint_var = tk.StringVar(value="")
        tk.Label(box, textvariable=self.hint_var, fg="#b26a00", wraplength=360,
                 justify="left").grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))

        tools = tk.Frame(right, pady=8)
        tools.pack(fill=tk.X)
        for text, cmd in (("Status", "status"), ("History", "history"),
                          ("Save graph", "graph"), ("Quit", "quit")):
            tk.Button(tools, text=text, command=lambda c=cmd: self.command(c)).pack(
                side=tk.LEFT, padx=3, expand=True, fill=tk.X)

        tk.Label(right, text="Messages", font=mid, anchor="w").pack(fill=tk.X)
        logf = tk.Frame(right)
        logf.pack(fill=tk.BOTH, expand=not self.narrow)
        sb = tk.Scrollbar(logf)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log = tk.Text(logf, wrap="word", font=("Menlo", 11), yscrollcommand=sb.set,
                           height=7 if self.narrow else 24,
                           state="disabled", padx=6, pady=4)
        self.log.pack(fill=tk.BOTH, expand=True)
        sb.config(command=self.log.yview)
        for c, hexcol in COLORS.items():
            self.log.tag_configure(str(c), foreground=hexcol)
        self.log.tag_configure("bold", foreground="#000000", font=("Menlo", 11, "bold"))

        if player.bot:
            for w in list(self.entries.values()) + [self.send_btn, self.err_btn]:
                w.config(state="disabled")
            self.hint_var.set("This side is played by the machine.")
        self.root.update()

    # ------------------------------------------------------------------
    def place_window(self, mode):
        """Put player A on the left half and player B on the right half of the
        screen, so that both programs fit side by side on one screen."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if mode == "none":
            w, h = min(1280, sw - 40), min(820, sh - 120)
            self.root.geometry(f"{w}x{h}")
        else:
            side = {"auto": "left" if self.player.me == "A" else "right"}.get(mode, mode)
            w = sw // 2
            h = sh - 120                       # room for the menu bar / dock / taskbar
            x = 0 if side == "left" else sw - w
            self.root.geometry(f"{w}x{h}+{x}+30")
        self.win_h = h
        self.narrow = w < 1000
        self.last = 7 if self.narrow else 22    # packets shown in the live graph
        self.root.minsize(560, 560)

    def append(self, text, color=None):
        if self.closed:
            return
        self.log.config(state="normal")
        self.log.insert(tk.END, text + "\n", str(color))
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def redraw(self, events, score, final=False):
        if self.closed:
            return
        timeline.draw(self.ax, events, score, self.player.names, final=final,
                      last=self.last if (self.narrow or not final) else None)
        self.canvas.draw_idle()
        self.score_var.set(f"A {score['A']} : {score['B']} B")

    def refresh(self, my_turn, left):
        """Called by the player's loop several times a second."""
        if self.closed:
            return
        p = self.player
        if my_turn:
            self.turn_var.set("YOUR TURN" if not p.bot else "machine's turn")
            self.turn_lbl.config(fg="#2e7d32")
        else:
            self.turn_var.set(f"waiting for {p.peer} ...")
            self.turn_lbl.config(fg="#757575")
        if left is None:
            self.time_var.set("")
        else:
            self.time_var.set(f"time left: {max(0, left):.0f} s")
            self.time_lbl.config(fg="#c62828" if left <= 10 else "#212121")
        if not p.bot:
            state = "normal" if my_turn else "disabled"
            self.send_btn.config(state=state)
            self.err_btn.config(state=state)

    def pump(self):
        if not self.closed:
            try:
                self.root.update()
            except tk.TclError:
                self.closed = True

    # ------------------------------------------------------------------
    def send_packet(self):
        vals = []
        for name in ("seq", "ack", "rwnd", "len"):
            txt = self.entries[name].get().strip()
            try:
                vals.append(int(txt))
            except ValueError:
                self.hint_var.set(f"'{name}' must be a whole number.")
                self.entries[name].focus_set()
                return
        self.hint_var.set("")
        if self.player.ref.turn != self.player.me:
            self.hint_var.set("Not your turn.")
            return
        self.player.act(("PKT", Packet(*vals)))
        for e in self.entries.values():
            e.delete(0, tk.END)
        self.entries["seq"].focus_set()

    def send_error(self):
        if self.player.ref.turn != self.player.me:
            self.hint_var.set("Not your turn.")
            return
        self.hint_var.set("")
        self.player.act(("ERROR",))

    def command(self, cmd):
        self.player.on_line(cmd)

    def on_close(self):
        self.player.quit()
        self.closed = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def game_over(self, events, score):
        """Show the final graph and keep the window open until it is closed."""
        if self.closed:
            return
        self.redraw(events, score, final=True)
        self.turn_var.set("GAME OVER")
        self.turn_lbl.config(fg="#000000")
        self.time_var.set("")
        for w in list(self.entries.values()) + [self.send_btn, self.err_btn]:
            w.config(state="disabled")
        self.hint_var.set("Game over. Close the window to exit.")
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
        try:
            self.root.mainloop()
        except tk.TclError:
            pass
        self.closed = True
