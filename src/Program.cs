using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.Arm;
using System.Runtime.Intrinsics.X86;
using System.Security.Cryptography;
using System.Text.Json;
using SkiaSharp;

int frames = 100, warmup = 10;
string output = "artifacts/run.json";
string? expectedArch = null;
string? nativeLibrary = null;
bool emptyClip = false;
bool vertexColorsOnly = false;
for (int i = 0; i < args.Length; i++)
{
    string NextValue()
    {
        if (i + 1 >= args.Length)
            throw new ArgumentException($"Missing value for {args[i]}.");
        return args[++i];
    }

    switch (args[i])
    {
        case "--frames": frames = int.Parse(NextValue()); break;
        case "--warmup": warmup = int.Parse(NextValue()); break;
        case "--output": output = NextValue(); break;
        case "--expected-arch": expectedArch = NextValue(); break;
        case "--native-library": nativeLibrary = Path.GetFullPath(NextValue()); break;
        case "--empty-clip": emptyClip = true; break;
        case "--vertex-colors-only": vertexColorsOnly = true; break;
        default: throw new ArgumentException($"Unknown argument: {args[i]}");
    }
}
if (frames <= 0 || warmup < 0)
    throw new ArgumentOutOfRangeException(nameof(frames), "Frames must be positive and warmup nonnegative.");
string processArch = RuntimeInformation.ProcessArchitecture.ToString().ToLowerInvariant();
if (expectedArch is not null && processArch != expectedArch)
    throw new InvalidOperationException($"Expected {expectedArch}, but .NET is running as {processArch}.");
if (nativeLibrary is not null)
{
    if (!OperatingSystem.IsLinux())
        throw new PlatformNotSupportedException("The native-library experiment requires Linux.");
    IntPtr nativeHandle = NativeLibrary.Load(nativeLibrary);
    NativeLibrary.SetDllImportResolver(typeof(SKCanvas).Assembly,
        (name, assembly, searchPath) => name == "libSkiaSharp" ? nativeHandle : IntPtr.Zero);
}

// Original scene and Frame body: https://github.com/mono/SkiaSharp/issues/5895 (@megedsh).
const int W = 1280, H = 720, Grid = 256;
SKImageInfo info = new(W, H, SKColorType.Bgra8888, SKAlphaType.Premul);
using SKBitmap bitmap = new(info);
bitmap.Erase(SKColors.Transparent);
using SKCanvas canvas = new(bitmap);
if (emptyClip)
    canvas.ClipRect(SKRect.Empty);

List<SKPoint> pos = [];
List<SKColor> col = [];
Random rnd = new(1);
double Height(int i, int j) => 20 * Math.Sin(i * 0.11) * Math.Cos(j * 0.07) + 8 * Math.Sin(i * 0.37 + j * 0.23);
(SKPoint P, bool Ok, double D) Project(int i, int j)
{
    double x = (i - Grid / 2) * 30.0, y = j * 30.0 + 15, z = Height(i, j) - 30;
    double tilt = -2 * Math.PI / 180, c = Math.Cos(tilt), s = Math.Sin(tilt);
    double depth = y * c - z * s, up = y * s + z * c;
    double f = W / 2 / Math.Tan(30 * Math.PI / 180);
    return (new SKPoint((float)(W / 2 + f * x / depth), (float)(H / 2 - f * up / depth)), depth > 1, depth);
}
SKColor Shade(double d)
{
    double haze = Math.Min(1, d / 7000);
    byte v = (byte)rnd.Next(0, 25);
    return new SKColor((byte)(120 + v + 70 * haze), (byte)(140 + v + 65 * haze), (byte)(70 + v + 155 * haze));
}
for (int j = Grid - 2; j >= 0; j--)
{
    for (int i = 0; i < Grid - 1; i++)
    {
        var a = Project(i, j); var b = Project(i + 1, j); var c = Project(i + 1, j + 1); var d = Project(i, j + 1);
        if (!(a.Ok && b.Ok && c.Ok && d.Ok)) continue;
        SKColor ca = Shade(a.D), cb = Shade(b.D), cc = Shade(c.D), cd = Shade(d.D);
        pos.AddRange([a.P, b.P, c.P, a.P, c.P, d.P]);
        col.AddRange([ca, cb, cc, ca, cc, cd]);
    }
}

SKPoint[] positions = pos.ToArray();
SKColor[] colors = col.ToArray();
using SKShader skyShader = SKShader.CreateLinearGradient(new SKPoint(0, 0), new SKPoint(0, H / 2f),
    [new SKColor(90, 140, 210), new SKColor(200, 215, 230)], SKShaderTileMode.Clamp);
using SKPaint sky = new() { Shader = skyShader };
using SKPaint mesh = new() { IsAntialias = false, Color = SKColors.White };
void Frame()
{
    canvas.DrawRect(0, 0, W, H, sky);
    using SKVertices v = SKVertices.CreateCopy(SKVertexMode.Triangles, positions, null, colors);
    canvas.DrawVertices(v, vertexColorsOnly ? SKBlendMode.Dst : SKBlendMode.Modulate, mesh);
    canvas.Flush();
}

for (int i = 0; i < warmup; i++) Frame();
Stopwatch sw = Stopwatch.StartNew();
for (int i = 0; i < frames; i++) Frame();
sw.Stop();

string? loadedNativeLibrary = null;
string? nativeLibrarySha256 = null;
if (OperatingSystem.IsLinux())
{
    loadedNativeLibrary = File.ReadLines("/proc/self/maps")
        .Where(line => line.Contains("/libSkiaSharp.so", StringComparison.Ordinal))
        .Select(line => line[line.IndexOf('/')..])
        .Distinct()
        .Single();
    if (nativeLibrary is not null && loadedNativeLibrary != nativeLibrary)
        throw new InvalidOperationException($"Expected {nativeLibrary}, but loaded {loadedNativeLibrary}.");
    using FileStream nativeStream = File.OpenRead(loadedNativeLibrary);
    nativeLibrarySha256 = Convert.ToHexString(SHA256.HashData(nativeStream)).ToLowerInvariant();
}

string packageVersion = Assembly.GetExecutingAssembly()
    .GetCustomAttributes<AssemblyMetadataAttribute>()
    .Single(a => a.Key == "SkiaSharpPackageVersion").Value!;
Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(output))!);
using (SKImage image = SKImage.FromBitmap(bitmap))
using (SKData png = image.Encode(SKEncodedImageFormat.Png, 100))
using (FileStream stream = File.Create(Path.ChangeExtension(output, ".png")))
    png.SaveTo(stream);
var result = new
{
    packageVersion,
    mode = emptyClip ? "empty-clip" : "render",
    vertexBlendMode = vertexColorsOnly ? "Dst" : "Modulate",
    width = W,
    height = H,
    triangles = positions.Length / 3,
    frames,
    warmup,
    elapsedMilliseconds = sw.Elapsed.TotalMilliseconds,
    msPerFrame = sw.Elapsed.TotalMilliseconds / frames,
    processArchitecture = processArch,
    osArchitecture = RuntimeInformation.OSArchitecture.ToString().ToLowerInvariant(),
    osDescription = RuntimeInformation.OSDescription,
    frameworkDescription = RuntimeInformation.FrameworkDescription,
    loadedNativeLibrary,
    nativeLibrarySha256,
    assemblyVersion = typeof(SKCanvas).Assembly.GetName().Version!.ToString(),
    simd = new { sse2 = Sse2.IsSupported, sse41 = Sse41.IsSupported, avx = Avx.IsSupported,
        avx2 = Avx2.IsSupported, advSimd = AdvSimd.IsSupported },
    pixelSha256 = Convert.ToHexString(SHA256.HashData(bitmap.Bytes)).ToLowerInvariant()
};
File.WriteAllText(output, JsonSerializer.Serialize(result, new JsonSerializerOptions { WriteIndented = true }));
Console.WriteLine($"{packageVersion} {result.mode}: {result.msPerFrame:F3} ms/frame, {processArch}, {result.triangles} triangles");
