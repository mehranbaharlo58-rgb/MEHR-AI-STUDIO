using System.Security.Cryptography;
using System.Text.Json;
using ACadSharp.Entities;
using ACadSharp.IO;
using CSMath;

const int GeometrySampleLimit = 10000;
const long MaxInputBytes = 100L * 1024 * 1024;

static object Point(XYZ value) => new { x = value.X, y = value.Y, z = value.Z };
static bool Finite(XYZ value) =>
    double.IsFinite(value.X) && double.IsFinite(value.Y) && double.IsFinite(value.Z);

if (args.Length == 1 && args[0] == "--version")
{
    Console.WriteLine(typeof(DwgReader).Assembly.GetName().Version?.ToString() ?? "unknown");
    return 0;
}

if (args.Length != 1)
{
    Console.Error.WriteLine("Usage: AcadSharpProbe <drawing.dwg>");
    Console.Error.WriteLine("       AcadSharpProbe --version");
    return 2;
}

var sourcePath = Path.GetFullPath(args[0]);
if (!File.Exists(sourcePath))
{
    Console.Error.WriteLine("Input DWG file does not exist.");
    return 2;
}

var sourceInfo = new FileInfo(sourcePath);
if (sourceInfo.Length <= 0 || sourceInfo.Length > MaxInputBytes)
{
    Console.Error.WriteLine($"Input DWG must be non-empty and no larger than {MaxInputBytes} bytes.");
    return 2;
}

string? snapshotDirectory = null;

try
{
    // Hash and parse the same staged byte sequence. FileShare.Read prevents
    // concurrent writers/deletion on Windows while the snapshot is copied.
    snapshotDirectory = Directory.CreateTempSubdirectory("mehr-acadsharp-").FullName;
    var snapshotPath = Path.Combine(snapshotDirectory, "source.dwg");
    using (var input = new FileStream(
        sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read))
    using (var snapshot = new FileStream(
        snapshotPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
    {
        var buffer = new byte[1024 * 1024];
        long copiedBytes = 0;
        int bytesRead;
        while ((bytesRead = input.Read(buffer, 0, buffer.Length)) > 0)
        {
            copiedBytes += bytesRead;
            if (copiedBytes > MaxInputBytes)
                throw new IOException($"The source DWG exceeds the {MaxInputBytes}-byte probe limit.");
            snapshot.Write(buffer, 0, bytesRead);
        }
        snapshot.Flush(flushToDisk: true);
        if (copiedBytes != input.Length || copiedBytes != snapshot.Length)
            throw new IOException("The source DWG changed while its snapshot was being created.");
    }

    using var snapshotInput = File.OpenRead(snapshotPath);
    var sourceSha256 = Convert.ToHexString(SHA256.HashData(snapshotInput)).ToLowerInvariant();

    using var reader = new DwgReader(snapshotPath);
    var document = reader.Read();

    var blocks = document.BlockRecords
        .OrderBy(block => block.Name, StringComparer.Ordinal)
        .Select(block =>
        {
            var typeCounts = block.Entities
                .GroupBy(entity => entity.GetType().Name, StringComparer.Ordinal)
                .OrderBy(group => group.Key, StringComparer.Ordinal)
                .ToDictionary(group => group.Key, group => group.Count());
            var uniqueBlockEntityHandles = block.Entities
                .Select(entity => entity.Handle.ToString("X"))
                .Distinct(StringComparer.Ordinal)
                .OrderBy(handle => handle, StringComparer.Ordinal)
                .ToArray();
            const int BlockEntityHandleInventoryLimit = 100000;

            return new
            {
                name = block.Name,
                handle = block.Handle.ToString("X"),
                entityOccurrenceCount = typeCounts.Values.Sum(),
                entityTypeCounts = typeCounts,
                entityHandleInventory = uniqueBlockEntityHandles
                    .Take(BlockEntityHandleInventoryLimit).ToArray(),
                entityHandleCount = uniqueBlockEntityHandles.Length,
                entityHandleInventoryTruncated =
                    uniqueBlockEntityHandles.Length > BlockEntityHandleInventoryLimit
            };
        })
        .ToArray();

    var entityTypeCounts = document.BlockRecords
        .SelectMany(block => block.Entities)
        .GroupBy(entity => entity.GetType().Name, StringComparer.Ordinal)
        .OrderBy(group => group.Key, StringComparer.Ordinal)
        .ToDictionary(group => group.Key, group => group.Count());
    var allEntityHandles = document.BlockRecords
        .SelectMany(block => block.Entities)
        .Select(entity => entity.Handle.ToString("X"))
        .ToArray();
    var uniqueEntityHandles = allEntityHandles
        .Distinct(StringComparer.Ordinal)
        .OrderBy(handle => handle, StringComparer.Ordinal)
        .ToArray();
    const int EntityHandleInventoryLimit = 100000;
    var entityHandles = uniqueEntityHandles.Take(EntityHandleInventoryLimit).ToArray();

    var geometrySamples = new List<object>();
    var geometryCandidateCount = 0;
    var invalidGeometryCount = 0;

    foreach (var block in document.BlockRecords.OrderBy(block => block.Name, StringComparer.Ordinal))
    {
        foreach (var entity in block.Entities)
        {
            object? geometry = null;
            switch (entity)
            {
                case Line line:
                    geometryCandidateCount++;
                    if (Finite(line.StartPoint) && Finite(line.EndPoint) && Finite(line.Normal))
                    {
                        geometry = new
                        {
                            kind = "LINE",
                            start = Point(line.StartPoint),
                            end = Point(line.EndPoint),
                            normal = Point(line.Normal)
                        };
                    }
                    break;

                case Arc arc:
                    geometryCandidateCount++;
                    if (Finite(arc.Center) && Finite(arc.Normal) &&
                        double.IsFinite(arc.Radius) && double.IsFinite(arc.StartAngle) &&
                        double.IsFinite(arc.EndAngle))
                    {
                        geometry = new
                        {
                            kind = "ARC",
                            center = Point(arc.Center),
                            normal = Point(arc.Normal),
                            radius = arc.Radius,
                            startAngleRadians = arc.StartAngle,
                            endAngleRadians = arc.EndAngle
                        };
                    }
                    break;

                case Circle circle:
                    geometryCandidateCount++;
                    if (Finite(circle.Center) && Finite(circle.Normal) && double.IsFinite(circle.Radius))
                    {
                        geometry = new
                        {
                            kind = "CIRCLE",
                            center = Point(circle.Center),
                            normal = Point(circle.Normal),
                            radius = circle.Radius
                        };
                    }
                    break;
            }

            if (geometry is null)
            {
                if (entity is Line or Arc or Circle)
                    invalidGeometryCount++;
                continue;
            }

            if (geometrySamples.Count < GeometrySampleLimit)
            {
                geometrySamples.Add(new
                {
                    block = block.Name,
                    handle = entity.Handle.ToString("X"),
                    entityType = entity.GetType().Name,
                    layer = entity.Layer?.Name,
                    coordinateSemantics = "parser_native_coordinates_unverified_ocs_wcs_and_units",
                    geometry
                });
            }
        }
    }

    var report = new
    {
        schema = "mehr-acadsharp-probe-v2",
        parser = "ACadSharp",
        parserVersion = typeof(DwgReader).Assembly.GetName().Version?.ToString() ?? "unknown",
        source = new
        {
            fileName = Path.GetFileName(sourcePath),
            sha256 = sourceSha256
        },
        blockRecordCount = blocks.Length,
        blockEntityOccurrenceCount = blocks.Sum(block => block.entityOccurrenceCount),
        entityTypeCounts,
        entityHandleInventory = entityHandles,
        entityHandleCount = uniqueEntityHandles.Length,
        entityHandleInventoryTruncated = uniqueEntityHandles.Length > EntityHandleInventoryLimit,
        duplicateEntityHandleCount = allEntityHandles.Length - uniqueEntityHandles.Length,
        blocks,
        geometry = new
        {
            supportedKinds = new[] { "LINE", "ARC", "CIRCLE" },
            candidateCount = geometryCandidateCount,
            validSampleCount = geometrySamples.Count,
            sampleLimit = GeometrySampleLimit,
            truncated = geometryCandidateCount > geometrySamples.Count + invalidGeometryCount,
            invalidGeometryCount,
            coordinateSemantics = "parser_native_coordinates_unverified_ocs_wcs_and_units",
            samples = geometrySamples
        }
    };

    Console.WriteLine(JsonSerializer.Serialize(report, new JsonSerializerOptions
    {
        WriteIndented = true
    }));
    return 0;
}
catch (Exception exception)
{
    Console.Error.WriteLine($"ACadSharp probe failed: {exception.GetType().Name}: {exception.Message}");
    return 1;
}
finally
{
    if (snapshotDirectory is not null && Directory.Exists(snapshotDirectory))
        Directory.Delete(snapshotDirectory, recursive: true);
}
