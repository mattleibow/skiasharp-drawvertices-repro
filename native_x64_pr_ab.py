#!/usr/bin/env python3
"""Compare matched native retpoline builds of the current PR on Linux x64."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics

from benchmark import checked, cpu_description, github_summary, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=8)
    parser.add_argument("--frames", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=20)
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        raise RuntimeError("Run this experiment on native Linux x64 hardware.")
    if args.repeats < 2 or args.frames < 1 or args.warmup < 0:
        raise ValueError("Use at least two repeats, positive frames, and nonnegative warmup.")
    native, app, output = args.native.resolve(), args.app.resolve(), args.output.resolve()
    manifest = json.loads((native / "manifest.json").read_text())
    variants = ("retpoline-on", "retpoline-off")
    for variant in variants:
        library = native / variant / "libSkiaSharp.so"
        if hashlib.sha256(library.read_bytes()).hexdigest() != manifest["variants"][variant]["sha256"]:
            raise RuntimeError(f"Binary hash mismatch for {variant}.")
    output.mkdir(parents=True, exist_ok=True)
    checked(["dotnet", "--info"], output / "environment.txt")
    checked(["lscpu"], output / "cpu.txt")
    data = {
        "cpu": cpu_description(), "platform": platform.platform(), "manifest": manifest,
        "frames": args.frames, "warmup": args.warmup, "repeats": args.repeats,
        "complete": False, "samples": [],
    }
    env = os.environ.copy()
    env["LD_PRELOAD"] = " ".join(filter(None, ["libuuid.so.1", "libfreetype.so.6", env.get("LD_PRELOAD")]))
    for repeat in range(args.repeats):
        order = variants if repeat % 2 == 0 else tuple(reversed(variants))
        for variant in order:
            library = native / variant / "libSkiaSharp.so"
            for mode in ("render", "empty-clip"):
                result_path = output / "runs" / f"{variant}-{mode}-{repeat + 1}.json"
                command = ["dotnet", str(app), "--frames", str(args.frames), "--warmup", str(args.warmup),
                           "--expected-arch", "x64", "--native-library", str(library),
                           "--output", str(result_path)]
                if mode == "empty-clip":
                    command.append("--empty-clip")
                print(checked(command, output / "runs.txt", env=env).strip(), flush=True)
                result = json.loads(result_path.read_text())
                if (result["packageVersion"] != manifest["packageVersion"]
                        or result["processArchitecture"] != "x64" or result["triangles"] != 130050
                        or result["mode"] != mode or not math.isfinite(result["msPerFrame"])
                        or result["msPerFrame"] <= 0
                        or result["nativeLibrarySha256"] != manifest["variants"][variant]["sha256"]):
                    raise RuntimeError(f"Invalid measurement: {result_path}.")
                result.update(variant=variant, repeat=repeat + 1)
                data["samples"].append(result)
                write_json(output / "results.json", data)
    for mode in ("render", "empty-clip"):
        if len({s["pixelSha256"] for s in data["samples"] if s["mode"] == mode}) != 1:
            raise RuntimeError(f"The matched natives produced different pixels in {mode}.")
    data["complete"] = True
    write_json(output / "results.json", data)
    lines = ["# PR source retpoline A/B", "", f"CPU: {data['cpu']}.",
             f"{args.repeats} processes/variant/mode; {args.frames} frames; {args.warmup} warmup.",
             "", "**Unmitigated binaries are diagnostic only. Do not deploy.**", "",
             "| Mode | Variant | Mean ms/frame | StdDev | Ratio to retpoline-on |",
             "|---|---|---:|---:|---:|"]
    for mode in ("render", "empty-clip"):
        baseline = statistics.mean(s["msPerFrame"] for s in data["samples"]
                                   if s["variant"] == "retpoline-on" and s["mode"] == mode)
        for variant in variants:
            values = [s["msPerFrame"] for s in data["samples"] if s["variant"] == variant and s["mode"] == mode]
            lines.append(f"| {mode} | {variant} | {statistics.mean(values):.3f} | "
                         f"{statistics.stdev(values):.3f} | {statistics.mean(values) / baseline:.3f}x |")
    lines += ["", "Both matched source builds produced identical pixel hashes in both modes.", ""]
    text = "\n".join(lines)
    (output / "summary.md").write_text(text)
    print(text)
    github_summary(text)


if __name__ == "__main__":
    main()
