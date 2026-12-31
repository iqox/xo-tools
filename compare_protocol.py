"""Compare two Mojang JSON snapshots against xo's packet IDs."""

import argparse
import json
from pathlib import Path, PurePosixPath
import posixpath
import re


PACKET_ID = re.compile(r"^\s*(?:pub\s+)?const (ID_\w+): u16 = (\d+);", re.M)
SNAPSHOT_FIELDS = {"x-minecraft-version", "x-protocol-version"}


def read_snapshot(directory):
    schemas = {
        path.relative_to(directory).as_posix(): json.loads(path.read_text(encoding="utf-8-sig"))
        for path in sorted(directory.rglob("*.json"))
        if path.name != "__protocoldoc.json"
    }
    if "MinecraftPacketIds.json" not in schemas:
        raise ValueError(f"{directory}: expected the directory containing MinecraftPacketIds.json")
    packets = {}
    references = {}
    for name, schema in schemas.items():
        packet_id = schema.get("$metaProperties", {}).get("[cereal:packet]")
        if type(packet_id) is int:
            if packet_id in packets:
                raise ValueError(f"{directory}: duplicate packet ID {packet_id}")
            packets[packet_id] = name
        references[name] = {
            posixpath.normpath(posixpath.join(str(PurePosixPath(name).parent), target))
            for target in schema_refs(schema)
            if target and not target.startswith(("http:", "https:", "//"))
        }
    if not packets:
        raise ValueError(f"{directory}: no packet schemas found")
    return schemas, packets, references


def schema_refs(value):
    if isinstance(value, dict):
        if isinstance(value.get("$ref"), str):
            yield value["$ref"].split("#", 1)[0]
        for child in value.values():
            yield from schema_refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from schema_refs(child)


def dependencies(root, references):
    seen = set()
    pending = [root] if root else []
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending.extend(references.get(name, ()))
    return seen


def read_xo(directory):
    protocol = directory / "crates" / "protocol" / "src"
    sources = {
        path.relative_to(protocol).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(protocol.rglob("*.rs"))
    }
    ids = {}
    for filename, source in sources.items():
        for constant, number in PACKET_ID.findall(source):
            number = int(number)
            if number in ids:
                raise ValueError(f"xo: duplicate packet ID {number}")
            ids[number] = constant, filename
    if not ids:
        raise ValueError(f"{protocol}: no packet ID constants found")
    return ids, sources


def compare(old_dir, new_dir, xo_dir):
    old, old_packets, old_refs = read_snapshot(old_dir)
    new, new_packets, new_refs = read_snapshot(new_dir)
    ids, sources = read_xo(xo_dir)
    changes = {name: "+" for name in new.keys() - old.keys()}
    changes.update({name: "-" for name in old.keys() - new.keys()})
    for name in old.keys() & new.keys():
        before = {key: value for key, value in old[name].items() if key not in SNAPSHOT_FIELDS}
        after = {key: value for key, value in new[name].items() if key not in SNAPSHOT_FIELDS}
        if before != after:
            changes[name] = "~"

    for schemas, packets in ((old, old_packets), (new, new_packets)):
        metadata = schemas["MinecraftPacketIds.json"]
        print(f"{metadata.get('x-minecraft-version')} / {metadata.get('x-protocol-version')}: "
              f"{len(schemas)} schemas, {len(packets)} packet IDs")
    print(f"{len(ids)} xo packet IDs")
    print(f"\nChanged JSON files ({len(changes)}):")
    for name in sorted(changes):
        print(f"  {changes[name]} {name}")

    print("\nChanged or unresolved xo packets:")
    affected = 0
    for number, (constant, filename) in sorted(ids.items()):
        before = old_packets.get(number)
        after = new_packets.get(number)
        related = dependencies(before, old_refs) | dependencies(after, new_refs)
        touched = sorted(related & changes.keys())
        if before == after and not touched and before is not None:
            continue
        affected += 1
        uses = re.compile(rf"\b{constant}\b")
        files = [name for name, source in sources.items() if name != filename and uses.search(source)]
        locations = ", ".join([filename, *files])
        print(f"  {number} {constant} [{locations}]: {before or '?'} -> {after or '?'}")
        for name in touched:
            print(f"    {changes[name]} {name}")
    print(f"{affected} xo packet IDs to review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_json", type=Path)
    parser.add_argument("new_json", type=Path)
    parser.add_argument("xo", type=Path)
    args = parser.parse_args()
    try:
        compare(args.old_json, args.new_json, args.xo)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
