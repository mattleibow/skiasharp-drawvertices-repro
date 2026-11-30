#!/usr/bin/env python3
"""Compare published packages and a matched native retpoline pair on Linux x64."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import tempfile

from benchmark import ROOT, checked, cpu_description, github_summary, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("artifacts/native-ab"))
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--frames", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=20)
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        raise RuntimeError("Run this experiment on native Linux x64 hardware.")
    if args.repeats < 2 or args.frames < 1 or args.warmup < 0:
        raise ValueError("Use at least two repeats, positive frames, and nonnegative warmup.")
    native = args.native.resolve()
    manifest = json.loads((native / "manifest.json").read_text())
    if manifest["packageVersion"] != "4.158.0":
        raise ValueError("This experiment is pinned to SkiaSharp 4.158.0.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    variants = [
        ("published-3.116.1", "3.116.1", None, False),
        ("published-4.158.0", "4.158.0", None, False),
        ("retpoline-on", "4.158.0", native / "retpoline-on/libSkiaSharp.so", False),
        ("retpoline-off", "4.158.0", native / "retpoline-off/libSkiaSharp.so", False),
        ("retpoline-on-colors-only", "4.158.0", native / "retpoline-on/libSkiaSharp.so", True),
    ]
    for label, _, library, _ in variants:
        if library and hashlib.sha256(library.read_bytes()).hexdigest() != manifest["variants"][library.parent.name]["sha256"]:
            raise RuntimeError(f"Binary hash mismatch for {label}.")
    data = {
        "cpu": cpu_description(), "platform": platform.platform(),
        "manifest": manifest, "frames": args.frames, "warmup": args.warmup,
        "repeats": args.repeats, "complete": False, "samples": [],
    }
    checked(["dotnet", "--info"], output / "environment.txt")
    env = os.environ.copy()
    env["LD_PRELOAD"] = " ".join(filter(None, ["libuuid.so.1", "libfreetype.so.6", env.get("LD_PRELOAD")]))
    with tempfile.TemporaryDirectory(prefix="skiasharp-native-ab-") as work:
        apps = {}
        for label, version, library, _ in variants:
            project = Path(work) / label / "src"
            shutil.copytree(ROOT / "src", project, ignore=shutil.ignore_patterns("bin", "obj"))
            app = Path(work) / label / "app"
            props = [f"-p:SkiaVersion={version}",
                     f"-p:UseLinuxNativePackage={'false' if library else 'true'}"]
            checked(["dotnet", "publish", str(project / "Repro.csproj"), "-c", "Release",
                     "--runtime", "linux-x64", "--self-contained", "false",
                     "--output", str(app)] + props, output / "logs" / f"build-{label}.txt")
            if library and (app / "libSkiaSharp.so").exists():
                raise RuntimeError("A Linux native package contaminated a custom-native publish.")
            if library:
                assets = json.loads((project / "obj/project.assets.json").read_text())
                if any(name.startswith("SkiaSharp.NativeAssets.Linux/") for name in assets["libraries"]):
                    raise RuntimeError("Custom-native project must not reference NativeAssets.Linux.")
            apps[label] = app / "Repro.dll"
        for repeat in range(args.repeats):
            # Reverse alternate rounds to balance drift across the matched pair.
            order = variants if repeat % 2 == 0 else list(reversed(variants))
            for label, version, library, colors_only in order:
                for mode in ("render", "empty-clip"):
                    result_path = output / "runs" / f"{label}-{mode}-{repeat + 1}.json"
                    command = ["dotnet", str(apps[label]), "--frames", str(args.frames),
                               "--warmup", str(args.warmup), "--expected-arch", "x64",
                               "--output", str(result_path)]
                    if library:
                        command += ["--native-library", str(library)]
                    if colors_only:
                        command.append("--vertex-colors-only")
                    if mode == "empty-clip":
                        command.append("--empty-clip")
                    print(checked(command, output / "logs/runs.txt", env=env).strip(), flush=True)
                    result = json.loads(result_path.read_text())
                    if (result["packageVersion"] != version or result["processArchitecture"] != "x64"
                            or result["triangles"] != 130050 or result["mode"] != mode
                            or result["vertexBlendMode"] != ("Dst" if colors_only else "Modulate")
                            or not math.isfinite(result["msPerFrame"]) or result["msPerFrame"] <= 0):
                        raise RuntimeError(f"Invalid measurement: {result_path}.")
                    if library and result["nativeLibrarySha256"] != manifest["variants"][library.parent.name]["sha256"]:
                        raise RuntimeError(f"The wrong native binary was loaded for {label}.")
                    result.update(variant=label, repeat=repeat + 1)
                    data["samples"].append(result)
                    write_json(output / "results.json", data)
    for mode in ("render", "empty-clip"):
        hashes = {s["pixelSha256"] for s in data["samples"]
                  if s["variant"].startswith("retpoline-") and s["mode"] == mode}
        if len(hashes) != 1:
            raise RuntimeError(f"The matched natives or vertex-color path produced different pixels in {mode}.")
    data["complete"] = True
    write_json(output / "results.json", data)
    lines = ["# Experimental retpoline A/B", "", f"CPU: {data['cpu']}.",
             f"{args.repeats} processes/variant/mode; {args.frames} frames; {args.warmup} warmup.",
             "", "**Unmitigated binaries are diagnostic only. Do not deploy.**", "",
             "| Mode | Variant | Mean ms/frame | StdDev | Ratio to source retpoline-on |",
             "|---|---|---:|---:|---:|"]
    for mode in ("render", "empty-clip"):
        baseline = statistics.mean(s["msPerFrame"] for s in data["samples"]
                                   if s["variant"] == "retpoline-on" and s["mode"] == mode)
        for label, _, _, _ in variants:
            values = [s["msPerFrame"] for s in data["samples"] if s["variant"] == label and s["mode"] == mode]
            lines.append(f"| {mode} | {label} | {statistics.mean(values):.3f} | "
                         f"{statistics.stdev(values):.3f} | {statistics.mean(values) / baseline:.3f}x |")
    lines += ["", "Matched on/off builds and the colors-only path produced identical pixel hashes in both modes.",
              "The colors-only variant retains retpoline and selects SKBlendMode.Dst instead of Modulate.",
              "It is equivalent for this white-paint, no-texture repro, not an arbitrary Modulate replacement.",
              "Use the matched source pair for causality; published builds may differ in other build inputs.", ""]
    text = "\n".join(lines)
    (output / "summary.md").write_text(text)
    print(text)
    github_summary(text)


if __name__ == "__main__":
    main()
