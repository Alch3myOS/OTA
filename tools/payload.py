#!/usr/bin/env python3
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
#   python3 tools/payload.py ROM.zip                         list the partitions
#   python3 tools/payload.py ROM.zip OUTDIR [names...]       extract (default: the boot images)
#   python3 tools/payload.py ROM.zip OUTDIR --all-boot       extract boot + vbmeta/recovery/pvmfw
import bz2
import hashlib
import lzma
import os
import struct
import sys
import tempfile
import zipfile

BOOT_IMAGES = ["boot", "init_boot", "vendor_boot", "dtbo", "vendor_kernel_boot"]
EXTRA_FLASHABLE_IMAGES = ["vbmeta", "vbmeta_system", "recovery", "pvmfw"]
ALL_FLASHABLE_IMAGES = BOOT_IMAGES + EXTRA_FLASHABLE_IMAGES
MAGIC = b"CrAU"

OP_REPLACE = 0
OP_REPLACE_BZ = 1
OP_SOURCE_COPY = 2
OP_SOURCE_BSDIFF = 3
OP_ZERO = 6
OP_DISCARD = 7
OP_REPLACE_XZ = 8
OP_PUFFDIFF = 9
OP_ZSTD = 14
INCREMENTAL_OPS = {OP_SOURCE_COPY, OP_SOURCE_BSDIFF, OP_PUFFDIFF}


class PayloadError(Exception):
    pass


def _varint(b, i):
    n = s = 0
    while True:
        if i >= len(b):
            raise PayloadError("manifest is cut short")
        c = b[i]
        i += 1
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
            v = struct.unpack_from("<Q", b, i)[0]
            i += 8
        elif wt == 2:
            ln, i = _varint(b, i)
            v = bytes(b[i:i + ln])
            i += ln
        elif wt == 5:
            v = struct.unpack_from("<I", b, i)[0]
            i += 4
        else:
            raise PayloadError("manifest has an unknown field type %d" % wt)
        out.append((f, v))
    return out


def _extent(b):
    e = {"start": 0, "count": 0}
    for f, v in _fields(b):
        if f == 1:
            e["start"] = v
        elif f == 2:
            e["count"] = v
    return e


def _operation(b):
    op = {"type": 0, "offset": 0, "length": 0, "dst": [], "sha256": None}
    for f, v in _fields(b):
        if f == 1:
            op["type"] = v
        elif f == 2:
            op["offset"] = v
        elif f == 3:
            op["length"] = v
        elif f == 6:
            op["dst"].append(_extent(v))
        elif f == 8:
            op["sha256"] = v
    return op


def _partition(b):
    p = {"name": "", "size": None, "sha256": None, "ops": []}
    for f, v in _fields(b):
        if f == 1:
            p["name"] = v.decode()
        elif f == 7:
            for g, w in _fields(v):
                if g == 1:
                    p["size"] = w
                elif g == 2:
                    p["sha256"] = w
        elif f == 8:
            p["ops"].append(_operation(v))
    return p


class Payload:
    def __init__(self, path):
        """path: a ROM/OTA zip (payload.bin inside) or a payload.bin."""
        self._zip = None
        if zipfile.is_zipfile(path):
            self._zip = zipfile.ZipFile(path)
            try:
                info = self._zip.getinfo("payload.bin")
            except KeyError:
                self._zip.close()
                raise PayloadError("%s has no payload.bin (not an A/B OTA zip?)" % os.path.basename(path))
            if info.compress_type != zipfile.ZIP_STORED:
                self._zip.close()
                raise PayloadError("payload.bin is compressed inside the zip; expected it stored")
            self._f = self._zip.open(info)
        else:
            self._f = open(path, "rb")
        head = self._read(0, 24)
        if head[:4] != MAGIC:
            self.close()
            raise PayloadError("not an update payload (no CrAU header)")
        major, msize = struct.unpack(">QQ", head[4:20])
        if major != 2:
            self.close()
            raise PayloadError("payload version %d isn't supported (expected 2)" % major)
        sigsize = struct.unpack(">I", head[20:24])[0]
        self.block_size, self.partitions = 4096, []
        for f, v in _fields(self._read(24, msize)):
            if f == 3:
                self.block_size = v
            elif f == 13:
                self.partitions.append(_partition(v))
        self._data = 24 + msize + sigsize

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def _read(self, off, n):
        self._f.seek(off)
        b = self._f.read(n)
        if len(b) != n:
            raise PayloadError("payload is cut short (truncated download?)")
        return b

    def close(self):
        if getattr(self, "_f", None):
            self._f.close()
            self._f = None
        if getattr(self, "_zip", None):
            self._zip.close()
            self._zip = None

    def names(self):
        return [p["name"] for p in self.partitions]

    def _apply_op(self, out_file, part_name, op):
        bs = self.block_size
        t = op["type"]
        if t in INCREMENTAL_OPS:
            raise PayloadError(
                "%s uses incremental OTA operation %d; pass a full ROM zip instead" % (part_name, t)
            )
        if t in (OP_ZERO, OP_DISCARD):
            for e in op["dst"]:
                end_pos = (e["start"] + e["count"]) * bs
                out_file.seek(end_pos)
                if out_file.tell() < end_pos:
                    out_file.truncate(end_pos)
            return

        data = self._read(self._data + op["offset"], op["length"]) if op["length"] else b""
        if op["sha256"] and hashlib.sha256(data).digest() != op["sha256"]:
            raise PayloadError("%s: corrupt data in the payload" % part_name)

        if t == OP_REPLACE:
            pass
        elif t == OP_REPLACE_BZ:
            data = bz2.decompress(data)
        elif t == OP_REPLACE_XZ:
            data = lzma.decompress(data)
        elif t == OP_ZSTD:
            data = _zstd(data)
        else:
            raise PayloadError(
                "%s uses unsupported operation type %d (newer compression or delta OTA)" % (part_name, t)
            )

        pos = 0
        for e in op["dst"]:
            n = e["count"] * bs
            chunk = data[pos:pos + n]
            pos += n
            if len(chunk) < n:
                chunk += b"\0" * (n - len(chunk))
            out_file.seek(e["start"] * bs)
            out_file.write(chunk)

    def _verify_and_commit(self, part, tmp_path, dest_path):
        if part["sha256"]:
            h = hashlib.sha256()
            with open(tmp_path, "rb") as f:
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk)
            if h.digest() != part["sha256"]:
                raise PayloadError("%s doesn't match the hash in the payload" % part["name"])
        os.replace(tmp_path, dest_path)

    def extract(self, name, dest):
        """Writes partition `name` to dest and checks it against the payload's SHA-256."""
        return self.extract_many({name: dest})[0]

    def extract_many(self, name_to_dest):
        """Extracts multiple {partition_name: dest_path} in a single ascending-offset pass."""
        if not name_to_dest:
            return []
        by_name = {p["name"]: p for p in self.partitions}
        parts = []
        for name in name_to_dest:
            if name not in by_name:
                raise PayloadError("no %s partition in the payload" % name)
            parts.append(by_name[name])

        tmps = {name: dest + ".part" for name, dest in name_to_dest.items()}
        handles = {}
        try:
            for name, tmp in tmps.items():
                os.makedirs(os.path.dirname(os.path.abspath(tmp)), exist_ok=True)
                handles[name] = open(tmp, "wb")

            schedule = []
            for p in parts:
                for op in p["ops"]:
                    schedule.append((op["offset"], p["name"], op))
            schedule.sort(key=lambda item: item[0])

            for _, name, op in schedule:
                self._apply_op(handles[name], name, op)

            for p in parts:
                name = p["name"]
                if p["size"] is not None:
                    handles[name].truncate(p["size"])
                handles[name].close()
                del handles[name]
                self._verify_and_commit(p, tmps[name], name_to_dest[name])

            return [name_to_dest[name] for name in name_to_dest]
        finally:
            for h in handles.values():
                try:
                    h.close()
                except OSError:
                    pass
            for tmp in tmps.values():
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass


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


def zstd_available():
    try:
        from compression import zstd  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import zstandard  # noqa: F401
        return True
    except ImportError:
        return False


def boot_images(rom, include_extra=False):
    """The boot image names (boot.img, ...) this ROM zip's payload has."""
    candidates = ALL_FLASHABLE_IMAGES if include_extra else BOOT_IMAGES
    with Payload(rom) as pl:
        have = set(pl.names())
        return [n + ".img" for n in candidates if n in have]


def extract(rom, out_dir, names=None, include_extra=False):
    """Extracts partitions (default: the boot images) into out_dir as <name>.img; returns the paths."""
    candidates = ALL_FLASHABLE_IMAGES if include_extra else BOOT_IMAGES
    with Payload(rom) as pl:
        have = set(pl.names())
        target_names = names or [n for n in candidates if n in have]
        os.makedirs(out_dir, exist_ok=True)
        mapping = {n: os.path.join(out_dir, n + ".img") for n in target_names}
        return pl.extract_many(mapping)


def build_imgs_zip(rom, zip_dest, names=None, include_extra=False):
    """Extracts release-signed boot images from `rom` into `zip_dest` and returns (zip_dest, img_names)."""
    tmp_dir = tempfile.mkdtemp(prefix="alch3my_payload_imgs_")
    try:
        extracted = extract(rom, tmp_dir, names=names, include_extra=include_extra)
        os.makedirs(os.path.dirname(os.path.abspath(zip_dest)), exist_ok=True)
        tmp_zip = zip_dest + ".part"
        try:
            with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                for img_path in extracted:
                    zf.write(img_path, arcname=os.path.basename(img_path))
            os.replace(tmp_zip, zip_dest)
        finally:
            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)
        return zip_dest, [os.path.basename(p) for p in extracted]
    finally:
        for fn in os.listdir(tmp_dir):
            try:
                os.remove(os.path.join(tmp_dir, fn))
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__ or "usage: payload.py ROM.zip [OUTDIR [names...|--all-boot]]")
    try:
        if len(sys.argv) == 2:
            with Payload(sys.argv[1]) as pl:
                for p in pl.partitions:
                    print("%-24s %12s bytes" % (p["name"], p["size"]))
        else:
            extra_args = sys.argv[3:]
            include_all = "--all-boot" in extra_args
            part_names = [a for a in extra_args if a != "--all-boot"] or None
            for p in extract(sys.argv[1], sys.argv[2], part_names, include_extra=include_all):
                print("ok  %s" % p)
    except PayloadError as e:
        sys.exit("payload: %s" % e)
