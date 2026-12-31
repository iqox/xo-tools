"""Export xo data from an official Bedrock join."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, is_dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from capture import capture
from nbt import Reader, Tag, compound, encode_root, listing, read_root
from packets import (
    biomes, creative, item_registry, named, packet, recipe_lists, recipe_text, smelting_text,
    start_blocks, voxel_shapes,
)
from palette import compare_palette, entries, hash_block, survey_item_tags


def path(value):
    return Path(value).resolve()


def difference(old, new):
    return {
        "new": sorted(new.keys() - old.keys()),
        "gone": sorted(old.keys() - new.keys()),
        "changed": sorted(key for key in old.keys() & new.keys() if old[key] != new[key]),
    }


def packet_recipes(data):
    by_name = defaultdict(list)
    for kind in ("shaped", "shapeless"):
        for row in data[kind]["entries"]:
            by_name[kind + ":" + row[0]].append(row[1:])
    return by_name


def recipe_lines(lines):
    result = defaultdict(list)
    for line in lines:
        if line.strip():
            name, values = line.split(maxsplit=1)
            result[name].append(values)
    return result


def preserve_order(lines, previous):
    positions = {line: index for index, line in enumerate(previous)}
    return sorted(lines, key=lambda line: positions.get(line, len(previous)))


def recipe_tags(gameplay, output, lines, tagged_items):
    previous = {}
    for line in (gameplay / "tags.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            tag, *items = line.split()
            previous[tag] = items
    names = set(previous)
    for row in lines:
        names.update(word[1:] for word in row.split() if word.startswith("#"))
    current = {}
    for tag in [*previous, *sorted(names - previous.keys())]:
        items = {item.removeprefix("minecraft:") for item in tagged_items.get(tag, set())}
        if items:
            order = previous.get(tag, [])
            current[tag] = [item for item in order if item in items] + sorted(items - set(order))
    tables = (" ".join([tag, *items]) for tag, items in current.items())
    (output / "tags.txt").write_text("\n".join(tables) + "\n", encoding="utf-8", newline="\n")
    return difference(previous, current)


def nbt_list(root, key):
    return root.value[key].value[1]


def named_list(root, key):
    return named((row["name"].value, row) for row in nbt_list(root, key))


def shape_data(root):
    return [
        {**shape, "cells": compound({
            **shape["cells"].value,
            "storage": Tag(7, bytes(
                (value & 255) for value in (
                    shape["cells"].value["storage"].value[1]
                    if shape["cells"].value["storage"].kind == 9
                    else shape["cells"].value["storage"].value
                )
            )),
        })}
        for shape in nbt_list(root, "shapes")
    ]


def write_creative(groups, items, palette):
    blocks = {
        hash_block(entry["name"].value, entry["states"].value): entry["states"]
        for entry in entries(palette)
    }
    unknown = set()

    def stack(item):
        fields = {"name": Tag(8, item.name)}
        if not item.name:
            return fields
        fields["block_runtime_id"] = Tag(3, item.block)
        if item.count != 1:
            fields["count"] = Tag(3, item.count)
        if item.meta:
            fields["meta"] = Tag(2, (item.meta + 32768) % 65536 - 32768)
            if item.meta > 65535:
                raise ValueError("creative item metadata does not fit the xo format")
        if item.nbt:
            fields["nbt"] = item.nbt
        if item.block:
            block = item.block & 0xffffffff
            if block not in blocks:
                unknown.add((item.name, f"{block:#010x}"))
            elif blocks[block].value:
                fields["block_properties"] = blocks[block]
        return fields

    if any(network_id != index for index, (network_id, _, _) in enumerate(items, 1)):
        raise ValueError("creative numbers cannot be represented by list order")
    result = compound({
        "groups": listing(10, [
            {"category": Tag(3, category), "name": Tag(8, name), "icon": compound(stack(icon))}
            for category, name, icon in groups
        ]),
        "items": listing(10, [
            {**stack(item), "group_index": Tag(3, group)} for _, item, group in items
        ]),
    })
    return result, sorted(unknown)


def serialize(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(type(value).__name__)


def write_json(file, value):
    file.write_text(json.dumps(value, indent=2, default=serialize, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def export(packets, output, xo, previous=None, log=None):
    output.mkdir(parents=True, exist_ok=True)
    vanilla = xo / "crates" / "vanilla" / "data"
    gameplay = xo / "crates" / "gameplay" / "data"
    palette = (vanilla / "block_states.nbt").read_bytes()

    def old(file):
        reader = Reader((vanilla / file).read_bytes())
        result = read_root(reader)
        reader.finish()
        return result

    blocks, version, hashed = start_blocks(packet(packets, 11))
    if not hashed:
        raise ValueError("server did not use hashed block IDs")
    report = {"bedrock_version": version, "files": {}}
    tagged_items = defaultdict(set)
    if log:
        candidate, report["block_palette"] = compare_palette(log, packets, palette)
        (output / "block_states.nbt").write_bytes(candidate)
        if report["block_palette"]["complete_match"]:
            palette = candidate
        tags = survey_item_tags(log)
        if tags:
            write_json(output / "item_tags.json", tags)
            for name, values in tags.items():
                for tag in values:
                    tagged_items[tag.removeprefix("minecraft:")].add(name)

    registry = item_registry(packet(packets, 162))
    names = named((row.value["runtime_id"].value, name) for name, row in registry.value.items())
    groups, items = creative(packet(packets, 145), names)
    shapes = voxel_shapes(packet(packets, 337))
    biome_list = biomes(packet(packets, 122))
    # Biome list order is a table encoding detail. The IDs are built-in.
    biome_list.value["biomes"] = listing(10, sorted(
        nbt_list(biome_list, "biomes"), key=lambda row: row["name"].value,
    ))
    jigsaw_reader = packet(packets, 313)
    jigsaw = read_root(jigsaw_reader)
    jigsaw_reader.finish()

    creative_nbt, unknown_blocks = write_creative(groups, items, palette)
    roots = {
        "vanilla_items.nbt": registry, "creative_items.nbt": creative_nbt,
        "voxel_shapes.nbt": shapes, "biome_definitions.nbt": biome_list,
        "data_driven_blocks.nbt": blocks, "jigsaw.nbt": jigsaw,
    }
    for name, root in roots.items():
        data = encode_root(root)
        (output / name).write_bytes(data)
        baseline = vanilla / name
        report["files"][name] = {"bytes": len(data), "sha256": sha256(data).hexdigest()}
        report["files"][name]["identical_bytes"] = baseline.is_file() and data == baseline.read_bytes()
    report["registry"] = difference(old("vanilla_items.nbt").value, registry.value)
    report["biomes"] = difference(named_list(old("biome_definitions.nbt"), "biomes"),
                                  named_list(biome_list, "biomes"))
    old_shapes = old("voxel_shapes.nbt")
    names_old = {row["name"].value: row["id"].value for row in nbt_list(old_shapes, "name_map")}
    names_new = {row["name"].value: row["id"].value for row in nbt_list(shapes, "name_map")}
    report["voxel_shapes"] = {
        **difference(dict(enumerate(shape_data(old_shapes))), dict(enumerate(shape_data(shapes)))),
        "names": difference(names_old, names_new),
        "wire_names": len(nbt_list(shapes, "name_map")),
        "unique_names": len(names_new),
    }
    old_creative = old("creative_items.nbt")
    new_creative = roots["creative_items.nbt"]
    report["creative_nbt"] = {
        key: difference(dict(enumerate(nbt_list(old_creative, key), start)),
                        dict(enumerate(nbt_list(new_creative, key), start)))
        for key, start in (("groups", 0), ("items", 1))
    }
    report["creative_nbt"]["unknown_block_hashes"] = unknown_blocks

    recipes = recipe_lists(packet(packets, 52), names)
    lines, stations, omitted = recipe_text(recipes, registry.value)
    previous_lines = (gameplay / "recipes.txt").read_text(encoding="utf-8").splitlines()
    positions = {line.split(maxsplit=1)[0]: index for index, line in enumerate(previous_lines)}
    lines.sort(key=lambda line: positions.get(line.split(maxsplit=1)[0], len(positions)))
    (output / "recipes.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    previous_smelting = (gameplay / "smelting.txt").read_text(encoding="utf-8").splitlines()
    smelting, missing_smelting = smelting_text(recipes, registry.value, tagged_items)
    smelting = preserve_order(smelting, previous_smelting)
    (output / "smelting.txt").write_text("\n".join(smelting) + "\n", encoding="utf-8", newline="\n")
    write_json(output / "crafting.json", recipes)
    report["recipes"] = {
        "packet_sections": {key: {"count": len(value["entries"]), "bytes": value["bytes"]}
                            for key, value in recipes.items()},
        "stations": stations, "excluded_from_recipes_txt": omitted,
        "text_lines": len(lines),
        "smelting_text_lines": len(smelting),
        "excluded_from_smelting_txt": missing_smelting,
        "text_changes": difference(
            recipe_lines(previous_lines), recipe_lines(lines),
        ),
    }
    report["recipes"]["smelting_text_changes"] = difference(
        {line: True for line in previous_smelting}, {line: True for line in smelting},
    )
    if tagged_items:
        report["recipes"]["tag_changes"] = recipe_tags(gameplay, output, lines, tagged_items)
    if previous:
        old_registry = item_registry(packet(previous, 162))
        previous_names = named((row.value["runtime_id"].value, name)
                               for name, row in old_registry.value.items())
        old_groups, old_items = creative(packet(previous, 145), previous_names)
        group_edits = difference(dict(enumerate(old_groups)), dict(enumerate(groups)))
        item_edits = difference({row[0]: row[1:] for row in old_items},
                                {row[0]: row[1:] for row in items})
        report["creative"] = {
            "groups": group_edits, "items": item_edits,
            "group_details": [[index, old_groups[index], groups[index]]
                              for index in group_edits["changed"]],
            "item_details": [[index, old_items[index - 1], items[index - 1]]
                             for index in item_edits["changed"]
                             if old_items[index - 1][0] == items[index - 1][0] == index],
        }
        old_blocks, _, _ = start_blocks(packet(previous, 11))
        report["data_driven_blocks"] = difference(old_blocks.value, blocks.value)
        old_jigsaw = packet(previous, 313)
        report["jigsaw"] = difference(read_root(old_jigsaw).value, jigsaw.value)
        old_jigsaw.finish()
        old_recipes = recipe_lists(packet(previous, 52), previous_names)
        old_by_name, new_by_name = packet_recipes(old_recipes), packet_recipes(recipes)
        report["recipes"]["wire_changes"] = difference(old_by_name, new_by_name)
        fields = ("size", "ingredients", "results", "station", "priority", "mirrored", "unlock")
        report["recipes"]["changed_fields"] = dict(Counter(
            field for key in old_by_name.keys() & new_by_name.keys()
            for index, field in enumerate(fields)
            if [row[index] for row in old_by_name[key]] != [row[index] for row in new_by_name[key]]
        ))
        report["packet_bytes"] = {
            number: {"official": len(packet(packets, number).data),
                     "xo": len(packet(previous, number).data)}
            for number in (11, 52, 122, 145, 162, 313, 337)
        }
    write_json(output / "report.json", report)
    print(f"Exported Bedrock {version}: {output / 'report.json'}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--capture", type=path, help="directory with existing numbered packet files")
    source.add_argument("--server", type=path, help="directory of a Bedrock Dedicated Server install")
    cli.add_argument("--client", type=path, help="path to the compatible dump client used with --server")
    cli.add_argument("--block-log", type=path, help="log from blocks.js for offline capture mode")
    cli.add_argument("--xo", type=path, required=True, help="xo checkout to compare")
    cli.add_argument("--compare-capture", type=path, help="previous xo join capture")
    cli.add_argument("--output", type=path, required=True, help="directory for candidates and report")
    cli.add_argument("--port", type=int, default=19181, help="local test UDP port")
    cli.add_argument("--timeout", type=int, default=90, help="seconds allowed for the join and survey")
    cli.add_argument("--script-api", default="2.12.0", help="version of the official Script API")
    args = cli.parse_args()
    if args.server and not args.client:
        cli.error("--server requires --client")
    if args.server and args.block_log:
        cli.error("--block-log is for --capture")
    if not 1024 <= args.port < 65535 or args.timeout < 1:
        cli.error("port must be 1024–65534 and timeout must be positive")
    try:
        packets, log = args.capture, args.block_log
        if args.server:
            args.output.mkdir(parents=True, exist_ok=True)
            packets, log = capture(args.server, args.client, args.output / "local-run",
                                   args.port, args.timeout, args.script_api)
        export(packets, args.output, args.xo, args.compare_capture, log)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Renewal failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
