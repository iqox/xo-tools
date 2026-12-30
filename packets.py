"""Data carried by the 2259 join packets."""

from collections import Counter
from dataclasses import dataclass

from nbt import Reader, Tag, compound, encode_root, listing, read_root


def named(rows):
    result = {}
    for key, value in rows:
        if key in result:
            raise ValueError(f"duplicate key {key}")
        result[key] = value
    return result


def packet(directory, number):
    paths = sorted(directory.glob(f"*_{number}.bin"))
    if len(paths) != 1:
        raise ValueError(f"expected one packet {number} in {directory}, found {len(paths)}")
    return Reader(paths[0].read_bytes())


def item_registry(reader):
    def entry():
        name = reader.string()
        runtime = reader.fixed("h")
        component = reader.boolean()
        version = reader.vi()
        data = read_root(reader)
        if data.kind == 0:
            data = compound({})
        return name, compound({
            "runtime_id": Tag(3, runtime), "component_based": Tag(1, int(component)),
            "version": Tag(3, version), "data": data,
        })

    items = compound(named(reader.array(entry)))
    reader.finish()
    return items


def voxel_shapes(reader):
    def shape():
        size = [reader.fixed("b") for _ in range(3)]
        cells = dict(zip(("x_size", "y_size", "z_size"), (Tag(1, n) for n in size)))
        cells["storage"] = Tag(7, reader.blob())
        axes = {
            f"{axis}_coordinates": listing(5, reader.array(lambda: reader.fixed("f")))
            for axis in "xyz"
        }
        return {"cells": compound(cells), **axes}

    shapes = reader.array(shape)
    names = reader.array(lambda: {"name": Tag(8, reader.string()), "id": Tag(2, reader.fixed("h"))})
    custom = reader.fixed("h")
    reader.finish()
    return compound({
        "shapes": listing(10, shapes), "name_map": listing(10, names),
        "custom_shape_count": Tag(2, custom),
    })


def biomes(reader):
    def biome():
        name = reader.fixed("H")
        legacy_id = reader.fixed("h")
        values = {
            key: Tag(5, reader.fixed("f"))
            for key in ("temperature", "downfall", "foliage_snow", "depth", "scale")
        }
        values["map_water_color"] = Tag(3, reader.fixed("i"))
        values["rain"] = Tag(1, int(reader.boolean()))
        tags = reader.array(lambda: reader.fixed("H")) if reader.boolean() else []
        if legacy_id != -1 or reader.boolean():
            raise ValueError("biome ID or generation settings are not represented by xo")
        return name, values, tags

    entries = reader.array(biome)
    strings = reader.array(reader.string)
    reader.finish()
    return compound({"biomes": listing(10, [
        {"name": Tag(8, strings[name]), **values, "tags": listing(8, [strings[tag] for tag in tags])}
        for name, values, tags in entries
    ])})


def start_blocks(reader):
    reader.vi(64)  # Entity IDs and player mode.
    reader.vu(64)
    reader.vi()
    reader.take(30)  # Position, rotation, seed and biome type.
    reader.string()
    for _ in range(3):  # Dimension, generator and world mode.
        reader.vi()
    reader.boolean()
    for _ in range(4):  # Difficulty and spawn position.
        reader.vi()
    reader.boolean()
    reader.vi()  # Editor world type.
    reader.take(3)
    reader.vi()  # Day cycle.
    reader.vu()  # Education offer.
    reader.boolean()
    reader.string()
    reader.take(11)  # Weather and platform/multiplayer flags.
    reader.vi()
    reader.vi()
    reader.take(2)  # Commands and required packs.
    for _ in range(reader.vu()):
        reader.string()
        reader.boolean()
        reader.take({0: 0, 1: 1, 2: 4, 3: 4}[reader.vu()])
    for _ in range(reader.fixed("I")):
        reader.string()
        reader.boolean()
    reader.take(18)  # Experiment, template and player settings.
    reader.string()
    reader.take(9)  # Limited-world settings.
    reader.string()
    reader.string()
    if reader.boolean():
        reader.boolean()
    reader.take(2)  # Chat and interactions.
    reader.vi()
    reader.boolean()
    for _ in range(3):  # Level ID, display name and template identity.
        reader.string()
    reader.boolean()
    reader.vi()
    reader.boolean()
    reader.take(8)
    reader.vi()
    blocks = compound(named(reader.array(lambda: (reader.string(), read_root(reader)))))
    reader.string()  # Correlation ID.
    reader.boolean()
    version = reader.string()
    read_root(reader)
    reader.take(25)  # Palette checksum, world template and client generation.
    hashed = reader.boolean()
    return blocks, version, hashed


@dataclass(frozen=True)
class Stack:
    name: str
    count: int
    meta: int
    block: int
    nbt: Tag | None


def item_stack(reader, names):
    item = reader.vi()
    count = reader.fixed("H")
    meta = reader.vu()
    block = reader.vi()
    data = Reader(reader.blob())
    nbt = None
    if data.data:
        marker = data.fixed("h")
        if marker:
            if marker == -1 and data.u8() != 1:
                raise ValueError("unknown item NBT version")
            nbt = read_root(data, network=False)
        for key in ("CanPlaceOn", "CanDestroy"):
            blocks = [data.take(data.fixed("H")).decode("utf-8") for _ in range(data.fixed("I"))]
            if blocks:
                fields = dict(nbt.value) if nbt else {}
                fields[key] = listing(8, blocks)
                nbt = compound(fields)
        if names.get(item) == "minecraft:shield" and data.fixed("q") != 0:
            raise ValueError("nonzero shield blocking time in catalog")
        data.finish()
    return Stack(names[item] if item else "", count, meta, block, nbt)


def creative(reader, names):
    groups = reader.array(lambda: (reader.u8(), reader.string(), item_stack(reader, names)))
    items = reader.array(lambda: (reader.vu(), item_stack(reader, names), reader.vu()))
    reader.finish()
    if any(group >= len(groups) for _, _, group in items):
        raise ValueError("creative item points to an absent group")
    return groups, items


def descriptor(reader):
    variant = reader.vu()
    if variant == 0:
        kind, name = "", ""
    elif variant == 1:
        kind, name = reader.string(), reader.string()
    else:
        raise ValueError(f"unknown recipe descriptor {variant}")
    return kind, name, reader.vi(), reader.vi()


def recipe_lists(reader, names):
    def ordinary(shaped):
        name = reader.string()
        size = (reader.vi(), reader.vi()) if shaped else None
        inputs = reader.array(lambda: descriptor(reader))
        outputs = reader.array(lambda: item_stack(reader, names))
        reader.take(16)
        station = reader.string()
        priority = reader.vi()
        mirrored = reader.boolean() if shaped else False
        unlock = None
        if reader.boolean():
            context = reader.vi()
            requirements = reader.array(lambda: descriptor(reader)) if reader.boolean() else None
            unlock = (context, requirements)
        reader.vu()  # Session-specific recipe number.
        return name, size, inputs, outputs, station, priority, mirrored, unlock

    def smithing(transform):
        name = reader.string()
        ingredients = [descriptor(reader) for _ in range(3)]
        result = item_stack(reader, names) if transform else None
        station = reader.string()
        reader.vu()
        return name, ingredients, result, station

    readers = {
        "shaped": lambda: ordinary(True),
        "shapeless": lambda: ordinary(False),
        "multi": lambda: (reader.take(16).hex(), reader.vu()),
        "user_data": lambda: ordinary(False),
        "shapeless_chemistry": lambda: ordinary(False),
        "shaped_chemistry": lambda: ordinary(True),
        "smithing_transform": lambda: smithing(True),
        "smithing_trim": lambda: smithing(False),
        "potion": lambda: [reader.vi() for _ in range(6)],
        "potion_container": lambda: [reader.vi() for _ in range(3)],
        "material_reducer": lambda: (reader.vi(), reader.array(lambda: (reader.vi(), reader.vi()))),
    }
    recipes = {}
    for kind, read in readers.items():
        start = reader.pos
        entries = reader.array(read)
        recipes[kind] = {"bytes": reader.pos - start, "entries": entries}
    reader.boolean()
    reader.finish()
    return recipes


def short(name):
    return name.removeprefix("minecraft:")


def ingredient(entry, known):
    kind, name, meta, count = entry
    if kind == "" and count == 0:
        return "-"
    if count == 1 and kind == "item_tag" and meta == 32767:
        return "#" + short(name)
    if count == 1 and kind == "name" and name:
        base, _, suffix = name.rpartition(":")
        if name not in known and base in known and suffix.isdecimal():
            if meta not in (0, 32767, int(suffix)):
                raise ValueError("conflicting ingredient metadata")
            name, meta = base, int(suffix)
        if name in known and 0 <= meta <= 32767:
            return short(name) + (f"={meta}" if meta != 32767 else "")
    raise ValueError("ingredient cannot be written in recipes.txt")


def product(stack):
    if not stack.name or not 0 <= stack.meta <= 32767 or not 1 <= stack.count <= 255:
        raise ValueError("result cannot be written in recipes.txt")
    return (
        short(stack.name) + (f"={stack.meta}" if stack.meta else "") + f"*{stack.count}"
        + ("@" + encode_root(stack.nbt).hex() if stack.nbt else "")
    )


def recipe_text(recipes, known):

    stations = Counter()
    omitted = Counter()
    lines = []
    for kind in ("shaped", "shapeless"):
        for name, size, inputs, outputs, station, priority, mirrored, _ in recipes[kind]["entries"]:
            stations[station] += 1
            if station != "crafting_table":
                continue
            if not outputs:
                omitted["no output"] += 1
                continue
            if size and not mirrored:
                omitted["non-mirrored shape"] += 1
                continue
            try:
                ingredients = " ".join(ingredient(entry, known) for entry in inputs)
                results = " ".join(map(product, outputs))
            except ValueError as error:
                omitted[str(error)] += 1
                continue
            dimensions = f"{size[0]}x{size[1]}" if size else "any"
            lines.append(f"{name} {priority} {dimensions} {ingredients} > {results}")
    return lines, dict(stations), dict(omitted)


def smelting_text(recipes, known, tags):
    lines = {}
    omitted = Counter()
    for name, _, inputs, outputs, station, _, _, _ in recipes["shapeless"]["entries"]:
        if station not in ("furnace", "smoker", "blast_furnace"):
            continue
        if len(inputs) != 1 or len(outputs) != 1 or outputs[0].nbt:
            omitted["not a single plain ingredient and result"] += 1
            continue
        try:
            needed, made = ingredient(inputs[0], known), product(outputs[0])
        except ValueError as error:
            omitted[str(error)] += 1
            continue
        if needed.startswith("#") and needed[1:] in tags:
            for item in sorted(tags[needed[1:]]):
                key = (station, short(item), made)
                # Use the tag expansion for rules also advertised under individual names.
                lines[key] = f"{station} {name}_{short(item)} {short(item)} > {made}"
        else:
            lines.setdefault((station, needed, made), f"{station} {name} {needed} > {made}")
    return list(lines.values()), dict(omitted)
