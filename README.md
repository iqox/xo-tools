# xo-tools

Tools that keep [xo](https://github.com/iqox/xo) up to date with new versions of Minecraft: Bedrock Edition.

- `renew.py` takes blocks, items, creative inventory, and recipes from the official server.
- `compare_protocol.py` lists the packets that changed between two versions and the files of xo that use them.

## Renew the data

The renewal tool uses Python 3.10 or later and reads packets sent to a Bedrock client.
The current decoder targets Bedrock 1.26.71, protocol 2259.

1. Put a licensed Windows Bedrock Dedicated Server and a compatible packet-dump
   client outside this repository. The client must accept
   `-net lanient -addr http://127.0.0.1:<port> -t 4s`, write numbered packet
   payloads without headers to the directory in `DUMP`, and report a successful join.
2. With a free pair of local ports, run this command in a private test environment.
   The temporary server uses an empty flat world and accepts an offline test client.

   ```powershell
   python renew.py --server BDS --client path-to-dump.exe --xo ../xo --output renewal
   ```

   The temporary installation and test world go in `renewal/local-run`. Stop any
   earlier renewal before reusing its ports and choose a new output directory.
   You can also run from saved packets with `--capture packet-directory` and,
   optionally, `--block-log path-to-blocks.log`. Add `--compare-capture` with a
   join capture from xo to compare the wire data and sizes directly.
3. Read `report.json`, inspect the candidate NBT and recipe files, and run xo's
   full check before adopting them. `crafting.json` includes recipe sections
   that xo's text tables cannot express. The block palette is a candidate
   projected onto xo's known network state fields. Check the missing permutations,
   changed defaults, and observed block IDs before using it. A replacement palette
   also needs compatible collision data. Check any unknown block hashes named in
   the creative report against the new palette before adopting creative items.
4. For a newer version, use a client that speaks the new protocol, compare the
   packet layouts with Mojang's Bedrock protocol documentation, and adjust the
   decoder and pass the matching `--script-api` version as needed. Verify with the old and new captures,
   then update the source notes in xo alongside any adopted files.

The tool uses the documented Script API and ordinary client packets. Mojang's
server, its files, captures, logs, credentials, and generated data stay outside
version control. The tool does not publish or install anything.

## Compare two protocol versions

Download two tags of [bedrock-protocol-docs](https://github.com/Mojang/bedrock-protocol-docs/releases) and pass their `json` folders:

```powershell
python compare_protocol.py old/json new/json ../xo
```

`+` is an added file, `-` a removed one, and `~` a changed one. Below them come the packets of xo that depend on each change.

License: MIT. Not affiliated with Mojang or Microsoft.
