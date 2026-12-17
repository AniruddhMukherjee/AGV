"""Start a controller (server) on this machine:   python server.py

Same as `python -m controller`. No ID or address needed: the controller picks its own ID
and finds the others by broadcast. Run it from the repository root.
"""

from controller.__main__ import main

if __name__ == "__main__":
    main()