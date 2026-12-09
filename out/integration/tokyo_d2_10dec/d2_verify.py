"""D2 check (Tokyo and Mac, stdlib only): every file in <name>/D2_SHA256SUMS.txt is a member of the archive with the same sha256, and the archive holds no other file
except the list itself. Prints VERIFIED <name> files=<n> or exits 1 with the first differences."""
import hashlib, sys, tarfile
arc, name = sys.argv[1], sys.argv[2]
got, listed = {}, None
with tarfile.open(arc, "r:gz") as t:
    for m in t:
        if not m.isfile():
            continue
        b = t.extractfile(m).read() if m.size < (1 << 28) else None
        if b is None:
            h = hashlib.sha256(); f = t.extractfile(m)
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
            d = h.hexdigest()
        else:
            d = hashlib.sha256(b).hexdigest()
        if m.name == f"{name}/D2_SHA256SUMS.txt":
            listed = {ln[66:].strip(): ln[:64] for ln in b.decode().splitlines() if ln.strip()}
        else:
            got[m.name] = d
if listed is None:
    sys.exit("NO_LIST in archive")
bad = [k for k in listed if got.get(k) != listed[k]] + [k for k in got if k not in listed]
if bad:
    print("MISMATCH", len(bad), bad[:5]); sys.exit(1)
print(f"VERIFIED {name} files={len(listed)}")
