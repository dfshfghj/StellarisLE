"""English localisation lookup from the game files (no engine call).

    loc = Localiser(); loc.get("tech_administrative_ai") -> "Administrative AI"

Only the files named below are parsed; anything missing falls back to the key.
Set LE_GAMEDIR to the game install directory.
"""
import os
import re

DEFAULT_GAMEDIR = "/game"
DEFAULT_FILES = ("technology_l_english.yml",)

ENTRY = re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s+"((?:[^"\\]|\\.)*)"')
VAR = re.compile(r'\$([A-Za-z0-9_.\-]+)\$')


class Localiser:
    def __init__(self, gamedir=None, files=None):
        self.gamedir = gamedir or os.environ.get("LE_GAMEDIR", DEFAULT_GAMEDIR)
        self.files = files or DEFAULT_FILES
        self._map = None

    def _load(self):
        mapping = {}
        for name in self.files:
            path = os.path.join(self.gamedir, "localisation", "english", name)
            try:
                with open(path, encoding="utf-8-sig", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            for line in text.splitlines():
                m = ENTRY.match(line)
                if m:
                    mapping[m.group(1)] = m.group(2).replace('\\"', '"')
        self._map = mapping

    def get(self, key):
        if self._map is None:
            self._load()
        return self._map.get(key, key)

    def expand(self, key, depth=2):
        """Resolve a key and substitute nested $OTHER_KEY$ references."""
        text = self.get(key)
        for _ in range(depth):
            new = VAR.sub(lambda m: self.get(m.group(1)), text)
            if new == text:
                break
            text = new
        return text
