# SkiaSharp DrawVertices performance repro

Small standalone reproduction of [mono/SkiaSharp#5895](https://github.com/mono/SkiaSharp/issues/5895),
based on the terrain scene supplied by [@megedsh](https://github.com/megedsh).
It draws 130,050 per-vertex-colored triangles into a 1280x720 CPU bitmap.
The default comparison uses unmodified published packages. A separate, manual-only
experiment builds a matched native pair to test the retpoline hypothesis.

## What gets compared

Every default run tests **3.116.1, 3.119.1, 3.119.2, 3.119.4, the latest stable 4.x,
and the latest preview 4.x** from NuGet.org. "Preview" means a `-preview` version,
not an RC. Exact versions are resolved once per Actions run and shared by every job.
If either current 4.x channel is unavailable, the run fails rather than silently dropping it.

3.116.1 is the reported fast baseline. The 3.119.1/3.119.2 comparison helps distinguish
the Skia milestone change from the Linux `-mretpoline` change in
[mono/SkiaSharp#3502](https://github.com/mono/SkiaSharp/pull/3502).
That version boundary motivated the controlled native A/B experiment below.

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

This is the issue's stopwatch workload, not BenchmarkDotNet. Package-version
comparisons alone cannot establish that a compiler flag caused the regression.
The controlled experiment below supplies the matched-native-build comparison;
any proposed shipping mitigation change still requires security review.

## Experimental retpoline A/B

Run **Actions > Experimental retpoline A-B > Run workflow** to build the pinned
4.158.0 source twice in the release's official Linux x64 build container.
The second build removes only `-mretpoline`; neither the production repository nor
its shipping configuration is changed. Both variants use the same source,
dependencies, compiler, and build image. GN arguments, compiler commands, symbol
tables, source revisions, binary hashes, and the exact experimental patch are saved.
The build checks that retpoline flags and thunks exist only in the enabled variant.

The comparison job runs published 3.116.1 and 4.158.0 as context, then both custom
natives, interleaved on one native Linux x64 runner. Custom-native projects **omit
SkiaSharp.NativeAssets.Linux** and explicitly load the selected `.so`. The harness
checks the actual mapped library path and its SHA-256, and requires identical
rendered pixel hashes between the matched native builds. It measures both render
and empty-clip modes, with five independent processes, 20 warmup frames, and 200
timed frames per variant/mode.

**The retpoline-off binary omits a security mitigation. It is for this controlled
experiment only, not for deployment or distribution as a fix.** Native artifacts
expire after seven days. No package is published.

To repeat measurements without rebuilding, enter the build's Actions run ID in
the optional `native_run_id` workflow input. The original native artifact must
still be available; the comparison retains its source revisions and binary hashes.

After downloading the native artifact on Linux x64, rerun with:

```sh
python native_ab.py --native artifacts/natives --output artifacts/native-ab
```

Only the matched source pair isolates the flag: published packages can differ
from local rebuilds in additional inputs. A large repeatable improvement in that
pair implicates retpoline for this workload; unchanged timings would require
further investigation. This experiment does not decide the shipping security policy.

The comparison also measures `retpoline-on-colors-only`: the same mitigated native
library with `--vertex-colors-only`, selecting `SKBlendMode.Dst` instead of
`Modulate` in `DrawVertices`. Here `Dst` selects the vertex colors, not the canvas
destination. This avoids multiplying them by an opaque white paint color.
The runner requires this variant to produce the original path's pixel hash.
This is a workload-specific experiment, not a general replacement for `Modulate`
with arbitrary paint colors or textures. The default repro remains unchanged.

### Controlled result

[The first successful comparison](https://github.com/mattleibow/skiasharp-drawvertices-repro/actions/runs/46499077181)
ran on an Intel Xeon Platinum 8370C. Each row represents five independent
processes, each with 20 warmup frames and 200 measured frames:

| Render variant | Mean ms/frame | Process-average StdDev |
|---|---:|---:|
| Published 3.116.1 | 27.295 | 0.155 |
| Published 4.158.0 | 59.800 | 0.146 |
| Rebuilt 4.158.0, retpoline on | 59.801 | 0.100 |
| Rebuilt 4.158.0, retpoline off | 27.235 | 0.253 |

Removing only `-mretpoline` made this workload **2.196x faster**, reducing frame
time by **54.46%** and restoring the older package's performance. Empty-clip
timings barely changed between the matched builds (1.281 versus 1.267 ms).
All four variants produced identical pixel hashes across their render samples.

The retpoline-on rebuild was also **byte-for-byte identical to the native library
loaded from the published 4.158.0 package** (SHA-256
`aca98b1c003fff32abf684af2092e00dc50c48a7a7307f42e07e5ca15534ad2f`).
The off build's SHA-256 was
`64c1adf445add5266cc654c838cb8402fbecf9e1352ff5abd5d7c9a5badc51ac`.
The generated GN argument files differed only by `"-mretpoline"`.

This isolates retpoline as the cause of the rendering slowdown for this workload
on this CPU, not a general statement about all Skia workloads.
[A second successful run on AMD EPYC 9V74](https://github.com/mattleibow/skiasharp-drawvertices-repro/actions/runs/46499954004)
confirmed the same effect using the same two binary artifacts:

| Render variant | Mean ms/frame | Process-average StdDev |
|---|---:|---:|
| Published 3.116.1 | 27.412 | 0.650 |
| Published 4.158.0 | 44.824 | 0.699 |
| Rebuilt 4.158.0, retpoline on | 44.548 | 0.813 |
| Rebuilt 4.158.0, retpoline off | 27.922 | 1.784 |

The matched pair was **1.595x faster without retpoline** on AMD, again with
identical pixels and little empty-clip change (0.718 versus 0.701 ms).
The magnitude therefore depends on the CPU, while both tested CPUs show the
same causal effect.

This does **not**
establish that removing a security mitigation is an acceptable production fix.
Source-build provenance and the one-line diagnostic patch are in
[the native build artifacts](https://github.com/mattleibow/skiasharp-drawvertices-repro/actions/runs/46495540622);
both libraries were built successfully, although that run subsequently failed
copying Docker-image metadata. The comparison reused its completed binary pair.

### Keeping retpoline: vertex colors only

[This follow-up run](https://github.com/mattleibow/skiasharp-drawvertices-repro/actions/runs/46502069765)
used an Intel Xeon 6975P-C, five processes per variant, 20 warmup frames and 200
measured frames. These are within-run comparisons, not comparisons with the
different Intel and AMD CPUs above.

| Render variant | Mean ms/frame | Process-average StdDev |
|---|---:|---:|
| Rebuilt 4.158.0, retpoline on, original Modulate | 52.450 | 0.256 |
| Same mitigated binary, vertex colors only (Dst) | 46.197 | 0.323 |
| Rebuilt 4.158.0, retpoline off, original Modulate (diagnostic) | 20.339 | 0.903 |

Selecting the vertex colors directly reduced frame time by **11.92%**, retaining
the security mitigation and producing identical pixels in this repro. It does
**not** eliminate the regression. A general native fix remains unimplemented:
candidate approaches are fusing adjacent raster stages or directly calling
known stage combinations, reducing indirect dispatch without disabling its
mitigation. Neither candidate has yet been benchmarked or validated.

## First verified matrix

[This successful run](https://github.com/mattleibow/skiasharp-drawvertices-repro/actions/runs/46487029398)
completed all eight environments: 288 process measurements covering six packages,
two modes, and three repetitions. The **comparison-report** artifact and job
summaries contain the full results; measurement artifacts include raw JSON and PNGs.

The Linux x64 rendering slowdown starts between 3.119.1 and 3.119.2 and remains
in both current 4.x channels. Ratios below compare mean rendered frame times
to 3.116.1 **within each column**, not across the two CPUs:

| Package | Linux x64, AMD EPYC 9V74 | Docker Linux x64, Intel Xeon 6975P-C |
|---|---:|---:|
| 3.116.1 | 1.000x | 1.000x |
| 3.119.1 | 1.001x | 0.936x |
| 3.119.2 | 1.633x | 2.462x |
| 3.119.4 | 1.630x | 2.507x |
| 4.158.0 (latest stable in this run) | 1.650x | 2.486x |
| 4.159.0-preview.1.26563.22 (latest preview in this run) | 1.658x | 2.478x |

The 3.x empty-clip timings stayed essentially unchanged across that boundary.
Linux ARM64 and the current 4.x macOS/Windows results did not show the same large
rendering regression. Hosted macOS timings were noisy; inspect the reported
standard deviations before drawing conclusions about smaller differences.
These results reproduce the symptom and narrow the version boundary, but do not
establish a causal fix.
