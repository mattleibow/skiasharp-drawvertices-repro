#!/usr/bin/env bash
set -euo pipefail

export DOTNET_ROLL_FORWARD=Major
export GIT_SYNC_DEPS_SKIP_EMSDK=1
git config --global --add safe.directory /work
git config --global --add safe.directory /work/externals/skia

results=experiment/pr-validation
mkdir -p "$results"
dotnet --info > "$results/dotnet.txt"
clang --version > "$results/compiler.txt"
git rev-parse HEAD > "$results/managed-source.txt"
git -C externals/skia rev-parse HEAD > "$results/native-source.txt"
if ! dotnet cake --version; then
    dotnet tool restore
fi

dotnet cake native/linux-clang-cross/build.cake --target=libSkiaSharp \
    --arch=x64 --configuration=Release 2>&1 | tee "$results/skia-build.log"
cp output/native/linux/x64/libSkiaSharp.so "$results/"
cp externals/skia/out/linux/x64/args.gn "$results/"
ninja -C externals/skia/out/linux/x64 -t commands > "$results/commands.txt"
readelf --wide --file-header "$results/libSkiaSharp.so" > "$results/elf-header.txt"
readelf --wide --symbols "$results/libSkiaSharp.so" > "$results/symbols.txt"
readelf --wide --relocs "$results/libSkiaSharp.so" > "$results/relocations.txt"
sha256sum "$results/libSkiaSharp.so" > "$results/sha256.txt"
grep -q 'X86-64' "$results/elf-header.txt"
if grep -F -- '-mretpoline' "$results/args.gn" "$results/commands.txt"; then
    echo "Unexpected retpoline compiler flag" >&2
    exit 1
fi
if grep -E '__x86_indirect_thunk|__llvm_retpoline_' "$results/symbols.txt" "$results/relocations.txt"; then
    echo "Unexpected retpoline thunk symbol or relocation" >&2
    exit 1
fi
echo "Verified: x64 ELF contains no retpoline compiler flags, thunk symbols, or thunk relocations."

dotnet cake native/linux-clang-cross/build.cake --target=libHarfBuzzSharp \
    --arch=x64 --configuration=Release 2>&1 | tee "$results/harfbuzz-build.log"
cp output/native/linux/x64/libHarfBuzzSharp.so "$results/"
sha256sum output/native/linux/x64/libHarfBuzzSharp.so > "$results/harfbuzz-sha256.txt"
