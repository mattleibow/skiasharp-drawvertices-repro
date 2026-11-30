#!/usr/bin/env python3
"""Reproduce mono/SkiaSharp#5895 using isolated builds and interleaved runs."""

import argparse
import datetime
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parent
DEFAULT_VERSIONS = ["3.116.1", "3.119.1", "3.119.2", "3.119.4"]


def version_key(version):
    core, _, prerelease = version.partition("-")
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in prerelease.split("."))
    return tuple(int(p) for p in core.split(".")), parts


def resolve_versions():
    url = "https://api.nuget.org/v3-flatcontainer/skiasharp/index.json"
    with urllib.request.urlopen(url, timeout=60) as response:
        versions = json.load(response)["versions"]
    stable = [v for v in versions if v.startswith("4.") and "-" not in v]
    preview = [v for v in versions if v.startswith("4.") and "-preview" in v.lower()]
    if not stable or not preview:
        raise RuntimeError("NuGet must contain both a stable 4.x and a preview 4.x; neither is optional.")
    return ([{"label": v, "version": v} for v in DEFAULT_VERSIONS] + [
        {"label": "latest-stable-4", "version": max(stable, key=version_key)},
        {"label": "latest-preview-4", "version": max(preview, key=version_key)},
    ])


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def checked(command, log, env=None):
    print("+ " + " ".join(str(c) for c in command), flush=True)
    result = subprocess.run(command, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(result.stdout)
    if result.returncode:
        print(result.stdout, file=sys.stderr)
        result.check_returncode()
    return result.stdout


def cpu_description():
    if sys.platform == "darwin":
        return subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    if sys.platform.startswith("linux"):
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith(("model name", "Hardware", "CPU part")):
                return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def summary(data):
    rows = [f"## {data['label']}", "",
            f"CPU: {data['cpu']}; RID: `{data['runtimeIdentifier']}`; framework: `{data['framework']}`.",
            f"{data['repeats']} processes/version/mode, {data['frames']} timed frames and {data['warmup']} warmup frames/process.",
            f"Native library preload: `{data.get('nativePreload') or 'none'}`.",
            "", "| Mode | Package | Runs | Mean ms/frame | StdDev | Min | Max | Ratio to 3.116.1 |",
            "|---|---|---:|---:|---:|---:|---:|---:|"]
    for mode in data["modes"]:
        baseline = [s["msPerFrame"] for s in data["samples"]
                    if s["packageVersion"] == data["versions"][0]["version"] and s["mode"] == mode]
        for entry in data["versions"]:
            values = [s["msPerFrame"] for s in data["samples"]
                      if s["packageVersion"] == entry["version"] and s["mode"] == mode]
            if not values:
                rows.append(f"| {mode} | {entry['version']} ({entry['label']}) | 0 | missing | - | - | - | - |")
                continue
            mean = statistics.mean(values)
            deviation = statistics.stdev(values) if len(values) > 1 else 0
            ratio = f"{mean / statistics.mean(baseline):.3f}x" if baseline else "missing baseline"
            rows.append(f"| {mode} | {entry['version']} ({entry['label']}) | {len(values)} | {mean:.3f} | "
                        f"{deviation:.3f} | {min(values):.3f} | {max(values):.3f} | "
                        f"{ratio} |")
    if not data.get("complete", False):
        rows += ["", "**Incomplete run: inspect the failed job and logs.**"]
    rows += ["", "Ratios compare versions on this runner only. Different jobs use different hardware.",
             "StdDev describes process-average timings, not individual frames. Pixel hashes and PNGs are diagnostic; cross-version pixel identity is not assumed.", ""]
    return "\n".join(rows)


def github_summary(text):
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(text + "\n")


def run(args):
    if args.repeats < 1 or args.frames < 1 or args.warmup < 0:
        raise ValueError("Repeats and frames must be positive; warmup must be nonnegative.")
    if args.versions_file:
        versions = json.loads(args.versions_file.read_text(encoding="utf-8"))
    elif args.versions:
        versions = [{"label": v, "version": v} for v in args.versions]
    else:
        versions = resolve_versions()
    if not versions or versions[0]["version"] != "3.116.1":
        raise ValueError("The first version must be the 3.116.1 baseline.")
    for entry in versions:
        version_key(entry["version"])
        if not all(c.isalnum() or c in ".-" for c in entry["version"]):
            raise ValueError("Invalid package version.")

    arch = args.expected_arch or {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    if arch not in ("x64", "arm64"):
        raise ValueError("Use an x64 or arm64 .NET host; --expected-arch can specify the intended architecture.")
    system = {"Linux": "linux", "Darwin": "osx", "Windows": "win"}[platform.system()]
    rid = f"{system}-{arch}"
    run_env = os.environ.copy()
    if system == "linux":
        # 3.119.1's ARM64 binary leaves UUID and FreeType symbols unresolved.
        run_env["LD_PRELOAD"] = " ".join(filter(None, ["libuuid.so.1", "libfreetype.so.6", run_env.get("LD_PRELOAD")]))
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "versions.json", versions)
    checked(["dotnet", "--info"], output / "environment.txt")
    modes = ["render", "empty-clip"] if args.mode == "both" else [args.mode]
    data = {
        "schemaVersion": 1, "label": args.label or rid, "runtimeIdentifier": rid,
        "cpu": cpu_description(), "platform": platform.platform(), "architecture": arch,
        "nativePreload": run_env.get("LD_PRELOAD"),
        "framework": args.framework, "versions": versions, "frames": args.frames,
        "warmup": args.warmup, "repeats": args.repeats, "modes": modes,
        "timestampUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "runner": {k: os.environ[k] for k in ("RUNNER_OS", "RUNNER_ARCH", "ImageOS", "ImageVersion", "GITHUB_RUN_ID", "GITHUB_SHA") if k in os.environ},
        "complete": False, "samples": [],
    }
    with tempfile.TemporaryDirectory(prefix="skiasharp-repro-") as work:
        apps = {}
        for version in dict.fromkeys(e["version"] for e in versions):
            project = Path(work) / version / "src"
            shutil.copytree(ROOT / "src", project, ignore=shutil.ignore_patterns("bin", "obj"))
            app = Path(work) / version / "app"
            props = [f"-p:SkiaVersion={version}", f"-p:TargetFramework={args.framework}"]
            command = ["dotnet", "restore", str(project / "Repro.csproj"), "--runtime", rid,
                       "--configfile", str(ROOT / "NuGet.Config")] + props
            if args.nuget_source:
                command += ["--source", args.nuget_source]
            log = output / "logs" / f"build-{version}.txt"
            checked(command, log)
            checked(["dotnet", "publish", str(project / "Repro.csproj"), "-c", "Release",
                     "--runtime", rid, "--self-contained", "false", "--no-restore",
                     "--output", str(app)] + props, log)
            apps[version] = app / "Repro.dll"
        unique_versions = list(apps)
        for repeat in range(args.repeats):
            order = unique_versions[repeat % len(unique_versions):] + unique_versions[:repeat % len(unique_versions)]
            for version in order:
                for mode in modes:
                    result_path = output / "runs" / f"{version}-{mode}-{repeat + 1}.json"
                    command = ["dotnet", str(apps[version]), "--frames", str(args.frames),
                               "--warmup", str(args.warmup), "--expected-arch", arch,
                               "--output", str(result_path)]
                    if mode == "empty-clip":
                        command.append("--empty-clip")
                    print(checked(command, output / "logs" / "runs.txt", env=run_env).strip(), flush=True)
                    result = json.loads(result_path.read_text(encoding="utf-8"))
                    if (result["packageVersion"] != version or result["processArchitecture"] != arch
                            or result["triangles"] != 130050 or result["mode"] != mode
                            or not math.isfinite(result["msPerFrame"]) or result["msPerFrame"] <= 0):
                        raise RuntimeError(f"Unexpected benchmark output in {result_path}.")
                    result["repeat"] = repeat + 1
                    data["samples"].append(result)
                    write_json(output / "results.json", data)
    data["complete"] = True
    write_json(output / "results.json", data)
    text = summary(data)
    (output / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    github_summary(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    resolve = commands.add_parser("resolve", help="Resolve current stable/preview 4.x once for a CI run.")
    resolve.add_argument("--output", type=Path, default=Path("artifacts/versions.json"))
    resolve.add_argument("--github-output", action="store_true")
    measure = commands.add_parser("run", help="Build and measure every version on this host.")
    group = measure.add_mutually_exclusive_group()
    group.add_argument("--versions", nargs="+")
    group.add_argument("--versions-file", type=Path)
    measure.add_argument("--output", type=Path, default=Path("artifacts/results"))
    measure.add_argument("--repeats", type=int, default=3)
    measure.add_argument("--frames", type=int, default=100)
    measure.add_argument("--warmup", type=int, default=10)
    measure.add_argument("--mode", choices=["render", "empty-clip", "both"], default="both")
    measure.add_argument("--framework", default="net10.0")
    measure.add_argument("--expected-arch", choices=["x64", "arm64"])
    measure.add_argument("--label")
    measure.add_argument("--nuget-source")
    report = commands.add_parser("summarize", help="Combine downloaded runner results.")
    report.add_argument("--input", type=Path, required=True)
    report.add_argument("--output", type=Path, default=Path("artifacts/report.md"))
    report.add_argument("--expected-results", type=int)
    args = parser.parse_args()
    if args.command == "resolve":
        versions = resolve_versions()
        write_json(args.output, versions)
        print(json.dumps(versions, indent=2))
        if args.github_output:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
                stream.write("versions=" + json.dumps(versions) + "\n")
    elif args.command == "run":
        run(args)
    else:
        files = sorted(args.input.rglob("results.json"))
        if not files:
            raise RuntimeError("No results.json artifacts found.")
        results = [json.loads(path.read_text(encoding="utf-8")) for path in files]
        text = "# DrawVertices version comparison\n\n" + "\n".join(summary(data) for data in results)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(text)
        github_summary(text)
        completed = sum(data.get("complete", False) for data in results)
        if args.expected_results is not None and completed != args.expected_results:
            raise RuntimeError(f"Expected {args.expected_results} complete runner results, received {completed}.")


if __name__ == "__main__":
    main()
