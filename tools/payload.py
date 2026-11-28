# Alch3myOS: pull partition images out of a ROM zip's payload.bin, for publish.py.
#
# The images the ROM zip installs are the release-signed ones (made from target-files when the
# zip is built), so the boot images zip is made from them, not from out/target/product/<device>/:
# those can differ (repacked/re-signed while packaging, or left over from an earlier build).
#
# Each image is checked against the SHA-256 the payload itself carries for that partition, so a
# wrong image is never written. Full OTAs only (what `m bacon` makes): REPLACE, REPLACE_BZ,
# REPLACE_XZ, ZERO/DISCARD, and ZSTD where Python can read zstd.
#
#   python3 tools/payload.py ROM.zip                     list the partitions
#   python3 tools/payload.py ROM.zip OUTDIR [names...]   extract (default: the boot images)
import bz2
import hashlib
import lzma
import os
import struct
import sys
import zipfile

BOOT_IMAGES = ["boot", "init_boot", "vendor_boot", "dtbo", "vendor_kernel_boot"]
MAGIC = b"CrAU"


class PayloadError(Exception):
    pass


# ---- the few protobuf bits the manifest needs (no protobuf package required) ----
def _varint(b, i):
    n = s = 0
    while True:
        if i >= len(b):
            raise PayloadError("manifest is cut short")
        c = b[i]; i += 1
        n |= (c & 0x7F) << s
        if c < 0x80:
            return n, i
        s += 7


def _fields(b):
    """(field number, value) pairs; value is an int for varints/fixed, bytes for length-delimited."""
    i, out = 0, []
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            v = struct.unpack_from("<Q", b, i)[0]; i += 8
        elif wt == 2:
            ln, i = _varint(b, i); v = bytes(b[i:i + ln]); i += ln
        elif wt == 5:
            v = struct.unpack_from("<I", b, i)[0]; i += 4
        else:
            raise PayloadError("manifest has an unknown field type %d" % wt)
        out.append((f, v))
    return out


def _extent(b):
    e = {"start": 0, "count": 0}
    for f, v in _fields(b):
        if f == 1: e["start"] = v
        elif f == 2: e["count"] = v
    return e


def _operation(b):
    op = {"type": 0, "offset": 0, "length": 0, "dst": [], "sha256": None}
    for f, v in _fields(b):
        if f == 1: op["type"] = v
        elif f == 2: op["offset"] = v
        elif f == 3: op["length"] = v
        elif f == 6: op["dst"].append(_extent(v))
        elif f == 8: op["sha256"] = v
    return op


def _partition(b):
    p = {"name": "", "size": None, "sha256": None, "ops": []}
    for f, v in _fields(b):
        if f == 1: p["name"] = v.decode()
        elif f == 7:
            for g, w in _fields(v):
                if g == 1: p["size"] = w
                elif g == 2: p["sha256"] = w
        elif f == 8: p["ops"].append(_operation(v))
    return p


# ---- the payload ----
class Payload:
    def __init__(self, path):
        """path: a ROM/OTA zip (payload.bin inside) or a payload.bin."""
        self._zip = None
        if zipfile.is_zipfile(path):
            self._zip = zipfile.ZipFile(path)
            try:
                info = self._zip.getinfo("payload.bin")
            except KeyError:
                raise PayloadError("%s has no payload.bin (not an A/B OTA zip?)" % os.path.basename(path))
            if info.compress_type != zipfile.ZIP_STORED:
                raise PayloadError("payload.bin is compressed inside the zip; expected it stored")
            self._f = self._zip.open(info)
        else:
            self._f = open(path, "rb")
        head = self._read(0, 24)
        if head[:4] != MAGIC:
            raise PayloadError("not an update payload (no CrAU header)")
        major, msize = struct.unpack(">QQ", head[4:20])
        if major != 2:
            raise PayloadError("payload version %d isn't supported (expected 2)" % major)
        sigsize = struct.unpack(">I", head[20:24])[0]
        self.block_size, self.partitions = 4096, []
        for f, v in _fields(self._read(24, msize)):
            if f == 3: self.block_size = v
            elif f == 13: self.partitions.append(_partition(v))
        self._data = 24 + msize + sigsize

    def _read(self, off, n):
        self._f.seek(off)
        b = self._f.read(n)
        if len(b) != n:
            raise PayloadError("payload is cut short (truncated download?)")
        return b

    def close(self):
        self._f.close()
        if self._zip:
            self._zip.close()

    def names(self):
        return [p["name"] for p in self.partitions]

    def extract(self, name, dest):
        """Writes partition `name` to dest and checks it against the payload's SHA-256."""
        p = next((x for x in self.partitions if x["name"] == name), None)
        if p is None:
            raise PayloadError("no %s partition in the payload" % name)
        bs, tmp = self.block_size, dest + ".part"
        try:
            with open(tmp, "wb") as out:
                for op in p["ops"]:
                    t = op["type"]
                    data = self._read(self._data + op["offset"], op["length"]) if op["length"] else b""
                    if op["sha256"] and hashlib.sha256(data).digest() != op["sha256"]:
                        raise PayloadError("%s: corrupt data in the payload" % name)
                    if t == 0: pass                                   # REPLACE
                    elif t == 1: data = bz2.decompress(data)          # REPLACE_BZ
                    elif t == 8: data = lzma.decompress(data)         # REPLACE_XZ
                    elif t == 14: data = _zstd(data)                  # ZSTD
                    elif t in (6, 7):                                 # ZERO, DISCARD
                        data = b"\0" * (sum(e["count"] for e in op["dst"]) * bs)
                    else:
                        raise PayloadError("%s uses operation type %d (an incremental OTA, or a newer compression): "
                                           "use the full ROM zip, or tell Claude this line" % (name, t))
                    for e in op["dst"]:
                        n = e["count"] * bs
                        chunk, data = data[:n], data[n:]
                        if len(chunk) < n:   # the last block of a REPLACE can be short
                            chunk += b"\0" * (n - len(chunk))
                        out.seek(e["start"] * bs)
                        out.write(chunk)
                if p["size"] is not None:
                    out.truncate(p["size"])
            if p["sha256"]:
                h = hashlib.sha256()
                with open(tmp, "rb") as f:
                    for blk in iter(lambda: f.read(1 << 20), b""):
                        h.update(blk)
                if h.digest() != p["sha256"]:
                    raise PayloadError("%s doesn't match the hash in the payload" % name)
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return dest


def _zstd(data):
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard
        return zstandard.ZstdDecompressor().decompressobj().decompress(data)
    except ImportError:
        raise PayloadError("this payload uses zstd: pip install zstandard")


def boot_images(rom):
    """The boot image names (boot.img, ...) this ROM zip's payload has."""
    pl = Payload(rom)
    try:
        have = set(pl.names())
        return [n + ".img" for n in BOOT_IMAGES if n in have]
    finally:
        pl.close()


def extract(rom, out_dir, names=None):
    """Extracts partitions (default: the boot images) into out_dir as <name>.img; returns the paths."""
    pl = Payload(rom)
    try:
        names = names or [n for n in BOOT_IMAGES if n in pl.names()]
        os.makedirs(out_dir, exist_ok=True)
        return [pl.extract(n, os.path.join(out_dir, n + ".img")) for n in names]
    finally:
        pl.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__ or "usage: payload.py ROM.zip [OUTDIR [names...]]")
    try:
        if len(sys.argv) == 2:
            pl = Payload(sys.argv[1])
            for p in pl.partitions:
                print("%-24s %12s bytes" % (p["name"], p["size"]))
            pl.close()
        else:
            for p in extract(sys.argv[1], sys.argv[2], sys.argv[3:] or None):
                print("ok  %s" % p)
    except PayloadError as e:
        sys.exit("payload: %s" % e)
