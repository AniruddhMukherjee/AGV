"""Merge the logs of several nodes (also from different machines) into one timeline.

Every important line carries a Lamport timestamp "L=<n>" (deliver, I am the leader,
new leader, AGV standing on / GRANTED). Sorting by (L, node ID) gives one total order
that is consistent with happened-before (slides 05): if a happened before b, a comes first.
Lines without L= are left out.

Usage:  python tests/merge_logs.py c1.log c2.log c3.log a1.log
        python tests/merge_logs.py --grep deliver c1.log c2.log c3.log
Save a node's log with:  python server.py | tee c1.log        (Linux)
                         python server.py | Tee-Object c1.log (Windows PowerShell)
"""

import re
import sys

STAMP = re.compile(r"^\[(?P<node>[^\]]+)\].*?\bL=(?P<lc>\d+)")


def read_lines(path: str) -> list[str]:
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16"):          # PowerShell redirection writes UTF-16
        try:
            return data.decode(enc).splitlines()
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1").splitlines()


def main(argv: list[str]) -> None:
    pattern = None
    if len(argv) >= 2 and argv[0] == "--grep":
        pattern, argv = argv[1], argv[2:]
    if not argv:
        print(__doc__)
        return
    events = []
    for path in argv:
        for line in read_lines(path):
            m = STAMP.match(line.strip())
            if m and (pattern is None or pattern in line):
                events.append((int(m["lc"]), m["node"], line.strip()))
    try:
        for lc, node, line in sorted(events):
            print(f"L={lc:<6} {line}")
    except BrokenPipeError:                      # output piped into head/less and closed early
        pass


if __name__ == "__main__":
    main(sys.argv[1:])
