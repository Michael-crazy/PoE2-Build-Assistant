"""Start the package's MCP server (PoB/pobg/run_pobg.py) the way an AI client does and check it answers.

    python ops/pobg_smoke.py <package>/PoB                 # the package's own Python (Windows)
    python ops/pobg_smoke.py <package>/PoB --python python3  # another Python with POBG's dependencies

Speaks MCP over stdio itself (newline-delimited JSON-RPC, no MCP library needed): initialize, the tool
and prompt lists, which must be exactly scripts/assistant_mcp.py's TOOLS and PROMPTS under the server
name "pobg", then CALLS: `version`, a gem by its Simplified Chinese name (lookup, record, supports) and
passive routes from Simplified class names (女巫, 决斗者). Each call must answer without an error and its
text must hold the listed words. Prints one JSON summary; exit status 1 when a check fails.

ops/release_build.py runs it on the package it just built (the package's own Python, Windows), so a
release whose MCP server does not start or answer is not published; --expect-version checks that the
server reports the version being released.
"""

import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import assistant_mcp  # noqa: E402

PROTOCOL = "2025-06-18"
TIMEOUT = 120          # seconds per answer; the first tool call loads the data
# (tool, arguments, words its text must hold). Names are the assistant's 1.0 Simplified ones.
CALLS = (
    ("version", {}, ('"1_0"',)),       # the 1.0 tree from the assistant's data, not POBG's own 0.5
    ("lookup_entity", {"query": "火球"}, ("火球",)),
    ("get_gem", {"slug_or_name": "火球"}, ("火球",)),
    ("supports_for", {"skill": "火球", "limit": 5}, ()),
    ("path_to", {"class_name": "女巫", "targets": ["反斥"]}, ()),
    ("path_to", {"class_name": "决斗者", "targets": ["反斥"]}, ()),
)


class Client:
    def __init__(self, command, env=None, cwd=None):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, env=env, cwd=cwd, encoding="utf-8")
        self.lines = queue.Queue()
        self.stderr = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=lambda: self.stderr.extend(self.process.stderr), daemon=True).start()
        self.next_id = 0

    def _read_stdout(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)            # the server closed stdout

    def send(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method, params=None):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        while True:
            try:
                line = self.lines.get(timeout=TIMEOUT)
            except queue.Empty:
                raise RuntimeError(f"{method}: no answer in {TIMEOUT} s") from None
            if line is None:
                raise RuntimeError(f"{method}: the server exited ({self.process.poll()}): "
                                   + "".join(self.stderr)[-2000:])
            if not line.strip():
                continue
            message = json.loads(line)
            if message.get("id") == self.next_id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        for stream in (self.process.stdout, self.process.stderr):
            stream.close()


def check(pob, python=None, env=None, expect_version=None):
    """{"ok": bool, "problems": [...], ...} for the server pob/pobg/run_pobg.py starts."""
    pob = Path(pob)
    python = python or str(pob / "python" / ("python.exe" if os.name == "nt" else "python"))
    client = Client([python, str(pob / "pobg" / "run_pobg.py")], env=env)
    problems, out = [], {}
    try:
        init = client.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                             "clientInfo": {"name": "pobg-smoke", "version": "1"}})
        client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        out["server"] = init.get("serverInfo")
        if (init.get("serverInfo") or {}).get("name") != assistant_mcp.SERVER_NAME:
            problems.append(f"server name {init.get('serverInfo')} is not {assistant_mcp.SERVER_NAME}")
        tools = sorted(t["name"] for t in client.request("tools/list")["tools"])
        prompts = sorted(p["name"] for p in client.request("prompts/list")["prompts"])
        out.update(tools=tools, prompts=prompts)
        if tools != sorted(assistant_mcp.TOOLS):
            problems.append(f"tools differ: new {sorted(set(tools) - set(assistant_mcp.TOOLS))}, "
                            f"missing {sorted(set(assistant_mcp.TOOLS) - set(tools))}")
        if prompts != sorted(assistant_mcp.PROMPTS):
            problems.append(f"prompts {prompts} are not {sorted(assistant_mcp.PROMPTS)}")
        out["calls"] = {}
        for name, arguments, words in CALLS:
            result = client.request("tools/call", {"name": name, "arguments": arguments})
            text = "".join(part.get("text", "") for part in result.get("content", []))
            label = f"{name} {json.dumps(arguments, ensure_ascii=False)}" if arguments else name
            out["calls"][label] = text[:300]
            if result.get("isError") or not text.strip():
                problems.append(f"{label} failed: {text[:300]}")
                continue
            missing = [word for word in words if word not in text]
            if missing:
                problems.append(f"{label}: answer lacks {missing}: {text[:300]}")
            if name == "version" and expect_version and f'"{expect_version}"' not in text:
                problems.append(f"version does not report {expect_version}: {text[:300]}")
    except (RuntimeError, ValueError, OSError) as exc:
        problems.append(str(exc))
    finally:
        client.close()
    return {"ok": not problems, "problems": problems, **out}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pob", type=Path, help="the package's PoB folder (holds pobg/ and python/)")
    parser.add_argument("--python", help="the Python that runs the server (default: the package's own)")
    parser.add_argument("--expect-version", help="the assistant version `version` must report")
    args = parser.parse_args()
    result = check(args.pob, args.python, expect_version=args.expect_version)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
