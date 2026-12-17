#!/usr/bin/env python3
"""TCP Game - server program (player A). It listens for the client.

    python server.py                 human player A
    python server.py --bot --demo    machine player A, demo setting
    python server.py --help          all options
"""
from player import main

if __name__ == "__main__":
    main("server")
