import hashlib
import re
from array import array

WORD = re.compile(r"\w+")
SIZE = 5
KEEP = 200
KEYS = 12
LEAST_WORDS = 60
ALIKE = 0.85


def _hash(text):
    return int.from_bytes(hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=8).digest(), "big")


# smallest hashes of word runs
def sketch(text):
    words = WORD.findall(text.lower())
    if len(words) < LEAST_WORDS:
        return ()
    found = {_hash(" ".join(words[i:i + SIZE])) for i in range(len(words) - SIZE + 1)}
    return array("Q", sorted(found)[:KEEP])


def share(a, b):
    a, b = set(a), set(b)
    both = sorted(a | b)[:KEEP]
    return sum(1 for h in both if h in a and h in b) / len(both) if both else 0.0


# [[(key, share with the first)]]
def groups(sketches, least=ALIKE, apart=lambda a, b: False):
    by_hash, out = {}, []
    for key, mine in sketches:
        if not mine:
            continue
        near = {n for h in mine[:KEYS] for n in by_hash.get(h, ())}
        best = None
        for n in near:
            first, other = out[n][0][0], out[n][0][2]
            value = share(mine, other)
            if value >= least and (best is None or value > best[0]) and not apart(key, first):
                best = (value, n)
        if best:
            out[best[1]].append((key, best[0], None))
            continue
        for h in mine[:KEYS]:
            by_hash.setdefault(h, []).append(len(out))
        out.append([(key, 1.0, mine)])
    return [[(key, value) for key, value, _ in rows] for rows in out if len(rows) > 1]
