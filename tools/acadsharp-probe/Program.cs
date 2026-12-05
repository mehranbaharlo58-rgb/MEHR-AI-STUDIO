using System.Security.Cryptography;
using System.Text.Json;
using ACadSharp.IO;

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

try
{
    using var input = File.OpenRead(sourcePath);
    var sourceSha256 = Convert.ToHexString(SHA256.HashData(input)).ToLowerInvariant();

    using var reader = new DwgReader(sourcePath);
    var document = reader.Read();

    var blocks = document.BlockRecords
        .OrderBy(block => block.Name, StringComparer.Ordinal)
        .Select(block =>
        {
            var typeCounts = block.Entities
                .GroupBy(entity => entity.GetType().Name, StringComparer.Ordinal)
                .OrderBy(group => group.Key, StringComparer.Ordinal)
                .ToDictionary(group => group.Key, group => group.Count());

            return new
            {
                name = block.Name,
                entityOccurrenceCount = typeCounts.Values.Sum(),
                entityTypeCounts = typeCounts
            };
        })
        .ToArray();

    var report = new
    {
        schema = "mehr-acadsharp-probe-v1",
        parser = "ACadSharp",
        parserVersion = typeof(DwgReader).Assembly.GetName().Version?.ToString() ?? "unknown",
        source = new
        {
            fileName = Path.GetFileName(sourcePath),
            sha256 = sourceSha256
        },
        blockRecordCount = blocks.Length,
        blockEntityOccurrenceCount = blocks.Sum(block => block.entityOccurrenceCount),
        blocks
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
