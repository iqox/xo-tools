"""Compare Script API permutations and observed network block IDs."""

from collections import Counter
import json

from nbt import Reader, Tag, compound, encode_root, read_root


def entries(data):
    reader = Reader(data)
    while reader.pos < len(data):
        yield read_root(reader).value


def hash_block(name, states):
    if name == "minecraft:unknown":
        return 0xfffffffe
    value = 0x811c9dc5
    for byte in encode_root(compound({"name": Tag(8, name), "states": compound(states)}), False):
        value = ((value ^ byte) * 0x01000193) & 0xffffffff
    return value


def compare_palette(log, packets, old_data):
    old = list(entries(old_data))
    old_types = {
        (entry["name"].value, key): tag.kind
        for entry in old for key, tag in entry["states"].value.items()
    }

    def typed(name, values):
        return {
            key: Tag(
                1 if isinstance(value, bool) else (
                    8 if isinstance(value, str) else old_types.get((name, key), 3)
                ),
                int(value) if isinstance(value, bool) else value,
            )
            for key, value in values.items()
        }

    states = {}
    samples = {}
    errors = []
    done = False
    for line in log.read_text(encoding="utf-8").splitlines():
        if "XO_STATE " in line:
            name, values = json.loads(line.split("XO_STATE ", 1)[1])
            states.setdefault(name, []).append(typed(name, values))
        if "XO_SAMPLE " in line:
            position, name, values = json.loads(line.split("XO_SAMPLE ", 1)[1])
            samples[tuple(position[axis] for axis in "xyz")] = (name, typed(name, values))
        if "XO_STATE_ERROR " in line or "XO_SAMPLE_ERROR " in line:
            errors.append(line)
        done |= "XO_STATES_DONE" in line
    if not states or not done:
        raise ValueError("no complete Script API block survey")

    observed = {}
    def observe(position, block):
        if position in samples:
            observed.setdefault(position, block)

    for path in sorted(packets.glob("*_21.bin")):
        reader = Reader(path.read_bytes())
        position = tuple(reader.vi() for _ in range(3))
        block = reader.vu()
        reader.vu()  # Update flags.
        layer = reader.vu()
        reader.finish()
        if layer == 0:
            observe(position, block)
    for path in sorted(packets.glob("*_172.bin")):
        reader = Reader(path.read_bytes())
        for _ in range(3):  # Subchunk coordinates.
            reader.vi()
        for layer in range(2):
            for _ in range(reader.vu()):
                position = tuple(reader.vi() for _ in range(3))
                block = reader.vu()
                reader.vu()  # Update flags.
                reader.vu(64)  # Entity associated with the block update.
                reader.vu()  # Entity transition.
                if layer == 0:
                    observe(position, block)
        reader.finish()
    comparisons = [
        {"name": name, "position": position, "observed": observed.get(position),
         "calculated": hash_block(name, values),
         "with_xo_fields": hash_block(name, {
             key: tag for key, tag in values.items() if (name, key) in old_types
         })}
        for position, (name, values) in samples.items()
    ]
    raw = [
        {"name": Tag(8, name), "states": compound(values)}
        for name, permutations in sorted(states.items()) for values in permutations
    ]
    new_names, old_names = set(states), {entry["name"].value for entry in old}
    projected = {}
    for row in raw:
        name = row["name"].value
        filtered = compound({key: tag for key, tag in row["states"].value.items()
                             if (name, key) in old_types or name not in old_names})
        projected.setdefault((name, encode_root(filtered)), {"name": row["name"], "states": filtered})
    new = list(projected.values())
    old_keys = palette_keys(old)
    new_keys = palette_keys(new)
    old_defaults = {}
    for entry in old:
        old_defaults.setdefault(entry["name"].value, entry["states"].value)
    different_defaults = [
        name for name in sorted(new_names & old_names) if old_defaults[name] != {
            key: tag for key, tag in states[name][0].items() if (name, key) in old_types
        }
    ]
    report = {
        "script_blocks": len(states), "script_permutations": len(raw),
        "projected_permutations": len(new),
        "xo_blocks": len(old_names), "xo_permutations": len(old),
        "new_blocks": sorted(new_names - old_names),
        "missing_blocks": sorted(old_names - new_names),
        "new_permutations_by_name": dict(Counter(name for name, _ in sorted(new_keys - old_keys))),
        "missing_permutations_by_name": dict(Counter(name for name, _ in sorted(old_keys - new_keys))),
        "changed_defaults": different_defaults, "errors": errors, "network_samples": comparisons,
        "complete_match": (new_keys == old_keys and len(new) == len(old)
                           and not errors and not different_defaults
                           and len(comparisons) == 5
                           and all(row["observed"] == row["with_xo_fields"] for row in comparisons)),
    }
    return b"".join(encode_root(compound(row)) for row in new), report


def palette_keys(rows):
    return {
        (row["name"].value, encode_root(row["states"]))
        for row in rows
    }


def survey_item_tags(log):
    tagged = {}
    for line in log.read_text(encoding="utf-8").splitlines():
        if "XO_ITEM_TAGS " in line:
            name, tags = json.loads(line.split("XO_ITEM_TAGS ", 1)[1])
            tagged[name] = tags
    return tagged
