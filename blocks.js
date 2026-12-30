import { BlockPermutation, BlockStates, BlockTypes, ItemStack, ItemTypes, system, world } from "@minecraft/server";

const samples = [
    ["minecraft:stone", {}],
    ["minecraft:oak_planks", {}],
    ["minecraft:oak_stairs", {weirdo_direction: 2, upside_down_bit: true}],
    ["minecraft:oak_log", {pillar_axis: "x"}],
    ["minecraft:white_wool_slab", {}],
];

function* permutations() {
    const values = new Map(BlockStates.getAll().map(state => [state.id, state.validValues]));
    for (const {id} of BlockTypes.getAll()) {
        try {
            const defaults = BlockPermutation.resolve(id).getAllStates();
            const keys = Object.keys(defaults).sort();
            const seen = new Set();
            const emit = states => {
                const line = JSON.stringify([id, Object.fromEntries(keys.map(key => [key, states[key]]))]);
                if (!seen.has(line)) {
                    console.warn("XO_STATE " + line);
                    seen.add(line);
                }
            };
            emit(defaults);
            function visit(index, states) {
                if (index === keys.length) {
                    let permutation;
                    try {
                        permutation = BlockPermutation.resolve(id, states);
                    } catch {
                        return;
                    }
                    emit(permutation.getAllStates());
                    return;
                }
                const key = keys[index];
                const options = values.get(key);
                if (!options) throw new Error("missing values for " + key);
                for (let i = 0; i < options.length; i++) {
                    visit(index + 1, {...states, [key]: options[i]});
                }
            }
            if (keys.length) visit(0, {});
            yield;
        } catch (error) {
            console.warn("XO_STATE_ERROR " + id + " " + error);
        }
    }
    for (const {id} of ItemTypes.getAll()) {
        try {
            const tags = new ItemStack(id).getTags();
            if (tags.length) console.warn("XO_ITEM_TAGS " + JSON.stringify([id, tags]));
        } catch (error) {
            console.warn("XO_TAG_ERROR " + id + " " + error);
        }
        yield;
    }
    console.warn("XO_STATES_DONE");
}

world.afterEvents.worldLoad.subscribe(() => system.runJob(permutations()));

world.afterEvents.playerSpawn.subscribe(({player, initialSpawn}) => {
    if (!initialSpawn) return;
    system.runTimeout(() => {
        const {x, y, z} = player.location;
        for (const [index, [name, states]] of samples.entries()) {
            const position = {x: Math.floor(x), y: Math.floor(y) + 3 + index, z: Math.floor(z)};
            try {
                const permutation = BlockPermutation.resolve(name, states);
                player.dimension.getBlock(position).setPermutation(permutation);
                console.warn("XO_SAMPLE " + JSON.stringify([position, name, permutation.getAllStates()]));
            } catch (error) {
                console.warn("XO_SAMPLE_ERROR " + name + " " + error);
            }
        }
    }, 1);
});
