# TCP Game – Computer Networks Term Project

Turn-based game on a simplified TCP-like protocol (seq, ack, rwnd, length) with
Go-Back-N, fast retransmit after three duplicate ACKs, flow control and scoring.

## Requirements
* Python 3.8 or newer
* matplotlib (timeline graph): `pip install -r requirements.txt`
* tkinter for the game window (included with the python.org installers; on Linux: `sudo apt install python3-tk`)

## Running
Open two terminals in this folder. Start the server first, or start either one first: the client retries for 60 s.

| Game | Terminal 1 (player A) | Terminal 2 (player B) |
|---|---|---|
| Two-player mode | `python server.py` | `python client.py` |
| Auto mode – demo setting (machine never traps, never pretends) | `python server.py` | `python client.py --bot --demo` |
| Auto mode – normal play | `python server.py` | `python client.py --bot` |
| Machine as A instead | `python server.py --bot --demo` | `python client.py` |

Each program opens a **game window**: enter seq, ack, rwnd and len in the boxes and
click **Send packet** (or press Enter), or click **ERROR**. The window also shows the
score, whose turn it is, the remaining response time, the messages and the live
timeline graph. The same moves can also be typed in the terminal:

```
seq ack rwnd len     e.g.  10 20 100 10    (or seq=10 ack=20 rwnd=100 len=10)
ERROR                declare an impossible packet
status | history | graph | help | quit
```

Useful options (`--help` shows all):

* `--timeout 60` (server): response time limit in seconds (Rule 3), adjustable
* `--first A|B` (server): who sends first (default A)
* `--port 5000 --host 127.0.0.1`
* `--no-traps`, `--no-pretend`, `--demo` (= both), `--trap-prob`, `--pretend-prob`, `--seed`, `--bot-delay` (machine)
* `--place auto|left|right|none`: window position; by default A opens on the left half and B on the right half of the screen, so both players fit on one screen
* `--no-gui`: no game window, play in the terminal only (the PNG is still saved)

Every game writes `logs/game_<time>_<side>.txt` (transcript), `.jsonl` (log) and
`_timeline.png` (final graph with notes). To redraw a graph from a log:

```
python timeline.py logs/game_<time>_A.jsonl -o graph.png
```

## Sample run (report Section 7)

```
python server.py --timeout 6 --script demo_scripts/sample_A.txt
python client.py --script demo_scripts/sample_B.txt
```

Final score: A 0 : -2 B. The logs of this run are in `sample_run/`.

## Tests
```
python -m unittest discover -s tests
```

## Files
* `tcpmodel.py` – TCP state and validity checks
* `referee.py` – turns, scenarios, scoring
* `bot.py` – machine player
* `protocol.py` – message format
* `player.py` – program: sockets, interface, timer
* `gui.py` – game window (packet entry, buttons, live graph)
* `timeline.py` – graph
* `server.py` / `client.py` – entry points
