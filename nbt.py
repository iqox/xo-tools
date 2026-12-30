"""Readers for Bedrock packet fields and typed NBT."""

from dataclasses import dataclass
import struct


def varuint(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, size):
        end = self.pos + size
        if size < 0 or end > len(self.data):
            raise ValueError(f"invalid length {size} at byte {self.pos}")
        result = self.data[self.pos:end]
        self.pos = end
        return result

    def fixed(self, fmt):
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))[0]

    def u8(self):
        return self.fixed("B")

    def boolean(self):
        value = self.u8()
        if value not in (0, 1):
            raise ValueError(f"invalid boolean at byte {self.pos - 1}")
        return bool(value)

    def vu(self, bits=32):
        result = 0
        for shift in range(0, bits, 7):
            byte = self.u8()
            result |= (byte & 127) << shift
            if byte < 128 and result < 1 << bits:
                return result
        raise ValueError(f"invalid varint at byte {self.pos}")

    def vi(self, bits=32):
        value = self.vu(bits)
        return (value >> 1) ^ -(value & 1)

    def blob(self):
        return self.take(self.vu())

    def string(self):
        return self.blob().decode("utf-8")

    def array(self, read):
        return [read() for _ in range(self.vu())]

    def finish(self):
        if self.pos != len(self.data):
            raise ValueError(f"{len(self.data) - self.pos} unread bytes at {self.pos}")


@dataclass(frozen=True)
class Tag:
    kind: int
    value: object


def compound(fields):
    return Tag(10, fields)


def listing(kind, values):
    return Tag(9, (kind, tuple(values)))


FIXED = {1: "b", 2: "h", 3: "i", 4: "q", 5: "f", 6: "d"}


def read_root(reader, network=True):
    kind = reader.u8()
    if kind == 0:
        return Tag(0, None)
    read_text(reader, network)
    return read_tag(reader, kind, network)


def read_text(reader, network):
    size = reader.vu() if network else reader.fixed("H")
    return reader.take(size).decode("utf-8")


def read_tag(reader, kind, network):
    def integer(tag):
        return reader.vi(64 if tag == 4 else 32) if network else reader.fixed(FIXED[tag])

    def length():
        size = integer(3)
        if not 0 <= size <= len(reader.data) - reader.pos:
            raise ValueError(f"invalid NBT length {size} at byte {reader.pos}")
        return size

    if kind in (3, 4):
        value = integer(kind)
    elif kind in FIXED:
        value = reader.fixed(FIXED[kind])
    elif kind == 7:
        value = reader.take(length())
    elif kind == 8:
        value = read_text(reader, network)
    elif kind == 9:
        child = reader.u8()
        value = child, tuple(read_tag(reader, child, network).value for _ in range(length()))
    elif kind == 10:
        value = {}
        while child := reader.u8():
            name = read_text(reader, network)
            if name in value:
                raise ValueError(f"duplicate NBT field {name}")
            value[name] = read_tag(reader, child, network)
    elif kind in (11, 12):
        value = tuple(integer(kind - 8) for _ in range(length()))
    else:
        raise ValueError(f"unknown NBT tag {kind} at byte {reader.pos}")
    return Tag(kind, value)


def encode_root(tag, network=True):
    if tag.kind == 0:
        return b"\x00"
    return bytes([tag.kind]) + (b"\x00" if network else b"\x00\x00") + encode_tag(tag, network)


def encode_tag(tag, network):
    def integer(kind, value):
        return varuint((value << 1) ^ (value >> (63 if kind == 4 else 31))) if network else (
            struct.pack("<" + FIXED[kind], value)
        )

    def string(value):
        data = value.encode("utf-8")
        return (varuint(len(data)) if network else struct.pack("<H", len(data))) + data

    kind, value = tag.kind, tag.value
    if kind in (3, 4):
        return integer(kind, value)
    if kind in FIXED:
        return struct.pack("<" + FIXED[kind], value)
    if kind == 7:
        return integer(3, len(value)) + value
    if kind == 8:
        return string(value)
    if kind == 9:
        child, entries = value
        return bytes([child]) + integer(3, len(entries)) + b"".join(
            encode_tag(Tag(child, entry), network) for entry in entries
        )
    if kind == 10:
        return b"".join(
            bytes([entry.kind]) + string(name) + encode_tag(entry, network)
            for name, entry in sorted(value.items())
        ) + b"\x00"
    if kind in (11, 12):
        return integer(3, len(value)) + b"".join(integer(kind - 8, entry) for entry in value)
    raise ValueError(f"cannot write NBT tag {kind}")
