# SkiaSharp DrawVertices performance repro

Small standalone reproduction of [mono/SkiaSharp#5895](https://github.com/mono/SkiaSharp/issues/5895),
based on the terrain scene supplied by [@megedsh](https://github.com/megedsh).
It draws 130,050 per-vertex-colored triangles into a 1280x720 CPU bitmap.
This repository measures the issue; it does not disable security mitigations or claim a root cause.

## What gets compared

Every default run tests **3.116.1, 3.119.1, 3.119.2, 3.119.4, the latest stable 4.x,
and the latest preview 4.x** from NuGet.org. "Preview" means a `-preview` version,
not an RC. Exact versions are resolved once per Actions run and shared by every job.
If either current 4.x channel is unavailable, the run fails rather than silently dropping it.

3.116.1 is the reported fast baseline. The 3.119.1/3.119.2 comparison helps distinguish
the Skia milestone change from the Linux `-mretpoline` change in
[mono/SkiaSharp#3502](https://github.com/mono/SkiaSharp/pull/3502).
That is a hypothesis to investigate, not an established explanation.

Each package version gets a fresh build directory and matching Linux native package.
All versions run on the **same .NET 10 runtime** on a given machine, including the
older versions. The original issue used .NET 9; .NET 10 accommodates newer previews
while keeping the runtime consistent across packages.

The original measured `Frame` body is retained, including `SKVertices.CreateCopy`
on every frame. Scene construction, JSON serialization, PNG encoding, and hashing
are outside the timer. Defaults are 10 warmup frames, 100 timed frames, and
3 independent processes per version per mode. Versions are interleaved with
rotating order; they are never benchmarked concurrently on one runner.

Two modes run by default:

- **render**: the original workload.
- **empty-clip**: the same workload with an empty clip, to help separate pixel filling
  from vertex preparation/submission.

## Run locally

Requires the [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0),
Python 3.10+, and fontconfig, UUID, and FreeType libraries on Linux
(`sudo apt-get install libfontconfig1 libuuid1 libfreetype6` on Ubuntu).
No Python packages are needed.

The published 3.119.1 Linux ARM64 binary leaves `uuid_generate_random` and
`FT_Get_BDF_Property` unresolved. The harness explicitly preloads the system
`libuuid.so.1` and `libfreetype.so.6` for **every Linux package version**, keeping
the environment consistent without patching any SkiaSharp binaries. This setting
is recorded in JSON and summaries. Direct `dotnet run` comparisons using that
package also need `LD_PRELOAD="libuuid.so.1 libfreetype.so.6"`.

```sh
python benchmark.py run
```

Results go to `artifacts/results/`. For a quick, fixed-version check:

```sh
python benchmark.py run --versions 3.116.1 3.119.4 --repeats 1 --frames 10
```

For longer measurements:

```sh
python benchmark.py run --repeats 5 --frames 300
```

`--mode render` omits the empty-clip control. `--nuget-source URL_OR_DIRECTORY`
allows an explicit package mirror or offline source. Use `--expected-arch x64`
or `--expected-arch arm64` to check the actual .NET process architecture.

The source can also be run without Python:

```sh
dotnet run --project src/Repro.csproj -c Release -p:SkiaVersion=3.116.1 -- --frames 100 --output artifacts/single.json
```

Use the harness, not repeated direct `dotnet run` commands, for version comparisons:
the harness isolates builds so old native files cannot contaminate another version.

## Docker

Docker builds for the host's architecture by default:

```sh
docker build -t drawvertices-repro .
mkdir -p artifacts/docker
docker run --rm -v "$PWD/artifacts/docker:/results" drawvertices-repro
```

On PowerShell, use `${PWD}` in place of `$PWD` in the volume path.
To shorten the run, override the container arguments:

```sh
docker run --rm -v "$PWD/artifacts/docker:/results" drawvertices-repro --output /results --versions 3.116.1 3.119.4 --repeats 1 --frames 10
```

Do not use x64 emulation on an ARM host to establish an Intel performance regression.
Emulation can expose AVX2 while translating its instructions and branch prediction.
The Actions Docker jobs run natively on matching-architecture Linux runners.

## GitHub Actions

Push to `main`, or run **Actions > Compare DrawVertices > Run workflow**.
The matrix uses standard hosted runners:

| Environment | Runner label | Architecture |
|---|---|---|
| Linux | `ubuntu-24.04` | x64 |
| Linux | `ubuntu-24.04-arm` | ARM64 |
| Windows | `windows-2025` | x64 |
| Windows | `windows-11-arm` | ARM64 |
| macOS | `macos-15-intel` | x64 |
| macOS | `macos-15` | ARM64 |
| Linux Docker | `ubuntu-24.04` | x64 |
| Linux Docker | `ubuntu-24.04-arm` | ARM64 |

Each job checks that .NET actually runs as the expected architecture.
Jobs upload raw JSON, PNGs, SDK/runtime details, and build/run logs.
The final **report** job combines all eight summaries into the run summary and
the downloadable **comparison-report** artifact. Failed jobs stay failed;
missing platforms are not silently excluded.

To aggregate downloaded artifacts yourself:

```sh
gh run download RUN_ID --dir artifacts/downloaded
python benchmark.py summarize --input artifacts/downloaded --output artifacts/report.md
```

## Reading the results

Compare **ratios to 3.116.1 within one job**, not absolute times between operating
systems: hosted jobs have different CPUs, VM configurations, and load.
Mean, sample standard deviation, min, and max describe independent process-average
frame times, not individual-frame distributions. Rerun to assess noise.
CPU details, .NET architecture, SIMD features, and exact package versions are saved.
PNG output and raw-pixel SHA-256 hashes help inspect rendering changes, but
different Skia versions are not assumed to produce bit-identical pixels.

This is the issue's stopwatch workload, not BenchmarkDotNet or a statistical proof
that a particular compiler flag caused a regression. A causal retpoline comparison
would additionally require otherwise-identical native builds, security review of
any proposed mitigation change, and rerunning on native x64 hardware.
