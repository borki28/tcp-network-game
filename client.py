#!/usr/bin/env python3
"""TCP Game - client program (player B). It connects to the server.

    python client.py                 human player B
    python client.py --bot --demo    machine player B, demo setting
    python client.py --help          all options
"""
from player import main

if __name__ == "__main__":
    main("client")
