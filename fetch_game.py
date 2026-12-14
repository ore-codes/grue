"""Download the game file GRUE plays.

    python fetch_game.py

Advent.z5 is Graham Nelson's Inform port of the 350-point Colossal Cave
(release 9 / 060321). It isn't redistributed in this repo; this script takes it
from the IF Archive and checks it is the exact file the experiments used.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://www.ifarchive.org/if-archive/games/zcode/Advent.z5"
SHA256 = "6179b5d5b17d692ec83fe64101ff8e4092390166c2b05063e7310eb976b93ea0"
DEST = Path(__file__).parent / "games" / "Advent.z5"


def main() -> int:
    if DEST.exists() and hashlib.sha256(DEST.read_bytes()).hexdigest() == SHA256:
        print(f"{DEST} is already here and matches.")
        return 0
    print(f"Downloading {URL}")
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        print(f"Checksum mismatch: got {digest}, expected {SHA256}. Not saved.")
        return 1
    DEST.parent.mkdir(exist_ok=True)
    DEST.write_bytes(data)
    print(f"Saved {DEST} ({len(data):,} bytes).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
