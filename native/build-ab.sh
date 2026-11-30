#!/usr/bin/env bash
set -euo pipefail

# Execute inside the release's official Linux ARM64 cross-build container, at /work.
export DOTNET_ROLL_FORWARD=Major
export GIT_SYNC_DEPS_SKIP_EMSDK=1
git config --global --add safe.directory /work
git config --global --add safe.directory /work/externals/skia
mkdir -p experiment
dotnet --info > experiment/dotnet.txt
clang --version > experiment/compiler.txt
git rev-parse HEAD > experiment/managed-source.txt
git -C externals/skia rev-parse HEAD > experiment/native-source.txt
dotnet tool restore

for variant in sls-on sls-off; do
    if [ "$variant" = sls-off ]; then
        python3 - <<'PY'
from pathlib import Path
path = Path("native/linux/build.cake")
text = path.read_text()
old = '"arm" or "arm64" => ", \'-mharden-sls=all\'",'
if text.count(old) != 1:
    raise RuntimeError("Expected exactly one ARM SLS architecture-switch arm.")
path.write_text(text.replace(old, '"arm" => ", \'-mharden-sls=all\'",'))
PY
    fi
    mkdir -p "experiment/$variant"
    dotnet cake native/linux-clang-cross/build.cake --target=libSkiaSharp \
        --arch=arm64 --configuration=Release --variant="$variant" \
        2>&1 | tee "experiment/$variant/build.log"
    cp "output/native/$variant/arm64/libSkiaSharp.so" "experiment/$variant/"
    cp "externals/skia/out/$variant/arm64/args.gn" "experiment/$variant/"
    ninja -C "externals/skia/out/$variant/arm64" -t commands \
        > "experiment/$variant/commands.txt"
    readelf --wide --file-header "experiment/$variant/libSkiaSharp.so" \
        > "experiment/$variant/elf-header.txt"
    readelf --wide --symbols "experiment/$variant/libSkiaSharp.so" \
        > "experiment/$variant/symbols.txt"
    sha256sum "experiment/$variant/libSkiaSharp.so" \
        > "experiment/$variant/sha256.txt"
done
git diff -- native/linux/build.cake > experiment/experimental-only.patch
python3 - <<'PY'
import hashlib
import json
from pathlib import Path
root = Path("experiment")
entries = {}
for variant in ("sls-on", "sls-off"):
    directory = root / variant
    enabled = variant == "sls-on"
    for name in ("args.gn", "commands.txt"):
        if ("-mharden-sls=all" in (directory / name).read_text()) != enabled:
            raise RuntimeError(f"Incorrect flag presence in {variant}/{name}.")
    if "AArch64" not in (directory / "elf-header.txt").read_text():
        raise RuntimeError(f"Expected an ARM64 ELF for {variant}.")
    entries[variant] = {
        "sha256": hashlib.sha256((directory / "libSkiaSharp.so").read_bytes()).hexdigest(),
        "sls": enabled,
    }
if entries["sls-on"]["sha256"] == entries["sls-off"]["sha256"]:
    raise RuntimeError("The two ARM64 binaries are identical despite different compiler flags.")
manifest = {
    "packageVersion": "4.158.0",
    "managedSource": (root / "managed-source.txt").read_text().strip(),
    "nativeSource": (root / "native-source.txt").read_text().strip(),
    "compiler": (root / "compiler.txt").read_text(),
    "variants": entries,
    "warning": "EXPERIMENT ONLY. The sls-off binary omits a security mitigation. Do not deploy.",
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
PY
