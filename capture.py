"""Run a disposable official server and observe a normal loopback join."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time


def capture(server, client, run, port, timeout, script_api):
    run.mkdir()
    for name in ("behavior_packs", "resource_packs", "definitions"):
        shutil.copytree(server / name, run / name)
    for name in ("data", "config/default"):
        source = server / name
        if source.is_dir():
            shutil.copytree(source, run / name)
    for name in ("bedrock_server.exe", "profanity_filter.wlist", "packetlimitconfig.json"):
        source = server / name
        if source.is_file():
            shutil.copyfile(source, run / name)

    pack_id = "105b709d-9f11-41de-8163-023fe973096f"
    pack = run / "development_behavior_packs" / "xo_palette"
    (pack / "scripts").mkdir(parents=True)
    shutil.copyfile(Path(__file__).with_name("blocks.js"), pack / "scripts" / "main.js")
    manifest = {
        "format_version": 2,
        "header": {
            "name": "Palette survey", "description": "List block permutations",
            "uuid": pack_id, "version": [1, 0, 0], "min_engine_version": [1, 26, 70],
        },
        "modules": [{
            "type": "script", "language": "javascript",
            "uuid": "ad5fc240-3d6d-422c-a350-888e94b05d41",
            "version": [1, 0, 0], "entry": "scripts/main.js",
        }],
        "dependencies": [{"module_name": "@minecraft/server", "version": script_api}],
    }
    (pack / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    world = run / "worlds" / "survey"
    world.mkdir(parents=True)
    (world / "world_behavior_packs.json").write_text(
        json.dumps([{"pack_id": pack_id, "version": [1, 0, 0]}]), encoding="utf-8",
    )
    (run / "server.properties").write_text(
        f"server-port={port}\nserver-portv6={port + 1}\nenable-lan-visibility=false\n"
        "level-name=survey\nlevel-type=FLAT\nonline-mode=false\nallow-list=false\n"
        "gamemode=creative\nmax-players=1\nview-distance=5\ntick-distance=4\n"
        "content-log-console-output-enabled=true\n",
        encoding="utf-8",
    )
    packets = run / "packets"
    packets.mkdir()
    ready = threading.Event()
    done = threading.Event()

    def drain(process, log):
        with log.open("w", encoding="utf-8") as output:
            for line in process.stdout:
                output.write(line)
                output.flush()
                if "Server started" in line:
                    ready.set()
                if "XO_STATES_DONE" in line:
                    done.set()

    log = run / "blocks.log"
    with subprocess.Popen(
        [str(run / "bedrock_server.exe")], cwd=run, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace",
    ) as process:
        drain_thread = threading.Thread(target=drain, args=(process, log))
        drain_thread.start()
        deadline = time.monotonic() + timeout
        try:
            while not ready.wait(0.25):
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise ValueError(f"official server did not start ({process.poll()}); see blocks.log")
            # The supplied client has optional chat, identity and trace controls.
            env = {key: value for key, value in os.environ.items() if key not in {
                "SAY", "PROBE_ID", "PROBE_NAME", "TRACE", "ROAM",
            }}
            env["DUMP"] = str(packets)
            result = subprocess.run(
                [str(client), "-net", "lanient", "-addr", f"http://127.0.0.1:{port}", "-t", "4s"],
                cwd=run, env=env, capture_output=True, text=True,
                timeout=max(1, deadline - time.monotonic()),
            )
            if result.returncode or "joined 1 failed 0" not in result.stdout:
                raise ValueError(f"client could not join: {result.stdout}\n{result.stderr}")
            if not done.wait(max(0, deadline - time.monotonic())):
                raise ValueError("block survey did not finish; see blocks.log")
        finally:
            if process.poll() is None:
                try:
                    process.stdin.write("stop\n")
                    process.stdin.flush()
                    process.wait(timeout=10)
                except (BrokenPipeError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait()
            drain_thread.join()
    return packets, log
