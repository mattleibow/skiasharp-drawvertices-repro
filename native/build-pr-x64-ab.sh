#!/usr/bin/env bash
set -euo pipefail

export DOTNET_ROLL_FORWARD=Major
export GIT_SYNC_DEPS_SKIP_EMSDK=1
git config --global --add safe.directory /work
git config --global --add safe.directory /work/externals/skia
mkdir -p experiment/pr-ab
dotnet --info > experiment/pr-ab/dotnet.txt
clang --version > experiment/pr-ab/compiler.txt
git rev-parse HEAD > experiment/pr-ab/managed-source.txt
git -C externals/skia rev-parse HEAD > experiment/pr-ab/native-source.txt
if ! dotnet cake --version; then
    dotnet tool restore
fi

for variant in retpoline-off retpoline-on; do
    if [ "$variant" = retpoline-on ]; then
        python3 - <<'PY'
from pathlib import Path
path = Path("native/linux/build.cake")
text = path.read_text()
old = 'var hardeningFlags = arch switch {\n'
new = old + '            "x64" => ", \'-mretpoline\'",\n'
if text.count(old) != 1:
    raise RuntimeError("Expected exactly one architecture hardening switch.")
path.write_text(text.replace(old, new))
PY
        git diff -- native/linux/build.cake > experiment/pr-ab/retpoline-only.patch
    fi
    mkdir -p "experiment/pr-ab/$variant"
    dotnet cake native/linux-clang-cross/build.cake --target=libSkiaSharp \
        --arch=x64 --configuration=Release --variant="$variant" \
        2>&1 | tee "experiment/pr-ab/$variant/build.log"
    cp "output/native/$variant/x64/libSkiaSharp.so" "experiment/pr-ab/$variant/"
    cp "externals/skia/out/$variant/x64/args.gn" "experiment/pr-ab/$variant/"
    ninja -C "externals/skia/out/$variant/x64" -t commands \
        > "experiment/pr-ab/$variant/commands.txt"
    readelf --wide --symbols "experiment/pr-ab/$variant/libSkiaSharp.so" \
        > "experiment/pr-ab/$variant/symbols.txt"
done

python3 - <<'PY'
import hashlib
import json
from pathlib import Path
root = Path("experiment/pr-ab")
variants = {}
for variant in ("retpoline-on", "retpoline-off"):
    directory = root / variant
    enabled = variant == "retpoline-on"
    for name in ("args.gn", "commands.txt"):
        if ("-mretpoline" in (directory / name).read_text()) != enabled:
            raise RuntimeError(f"Incorrect retpoline flag presence in {variant}/{name}.")
    if ("__llvm_retpoline_" in (directory / "symbols.txt").read_text()) != enabled:
        raise RuntimeError(f"Incorrect retpoline thunk presence in {variant}.")
    variants[variant] = {
        "sha256": hashlib.sha256((directory / "libSkiaSharp.so").read_bytes()).hexdigest(),
        "retpoline": enabled,
    }
manifest = {
    "packageVersion": "4.159.0",
    "managedSource": (root / "managed-source.txt").read_text().strip(),
    "nativeSource": (root / "native-source.txt").read_text().strip(),
    "compiler": (root / "compiler.txt").read_text(),
    "variants": variants,
    "warning": "EXPERIMENT ONLY. The retpoline-off binary omits a security mitigation. Do not deploy.",
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
path = Path("native/linux/build.cake")
text = path.read_text()
old = 'var hardeningFlags = arch switch {\n'
new = old + '            "x64" => ", \'-mretpoline\'",\n'
if text.count(new) != 1:
    raise RuntimeError("Cannot restore the original PR build file.")
path.write_text(text.replace(new, old))
PY
git diff --exit-code -- native/linux/build.cake
