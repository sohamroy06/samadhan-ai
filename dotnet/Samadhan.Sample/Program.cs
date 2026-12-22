// Console check that the portal server can reach the service and read a scanned attachment.
//   set SAMADHAN_URL=http://127.0.0.1:8000/      set SAMADHAN_API_KEY=...   (key only if the service requires one)
//   dotnet run --project dotnet/Samadhan.Sample -- path\to\scan.pdf
using Samadhan.Client;

var baseUrl = Environment.GetEnvironmentVariable("SAMADHAN_URL") ?? "http://127.0.0.1:8000/";
var apiKey = Environment.GetEnvironmentVariable("SAMADHAN_API_KEY");
using var client = new SamadhanClient(new Uri(baseUrl), apiKey);

try
{
    var health = await client.HealthAsync();
    Console.WriteLine($"service up. model loaded: {health.ModelLoaded}, attachment mode: {health.AttachmentMode}, " +
                      $"OCR: {health.Capabilities["ocr"]}");
    if (!health.ModelLoaded) { Console.WriteLine("model error: " + health.Error); return 1; }

    var request = new AssessRequest { ComplaintText = "Sewage is overflowing near the market." };
    var lead = new DepartmentIn
    {
        Department = "Public Health Wing", Role = "Lead",
        Remarks = args.Length > 0 ? "Report is attached." : "The sewer line was desilted and the flow was tested."
    };
    if (args.Length > 0)
        lead.Attachments.Add(AttachmentIn.FromBytes(Path.GetFileName(args[0]), await File.ReadAllBytesAsync(args[0])));
    request.Records.Add(lead);
    request.Records.Add(new DepartmentIn { Department = "Engineering Wing", Role = "Supporting",
        Remarks = "Estimate for replacing the damaged pipe has been sent for sanction." });

    var result = await client.AssessAsync(request);
    Console.WriteLine($"\n{result.ResolutionCategory}  score {result.ResolutionScore?.ToString() ?? "n/a"}  " +
                      $"confidence {result.Confidence:P0}  needs review: {result.NeedsReview}");
    foreach (var d in result.DepartmentResults)
        Console.WriteLine($"  {d.Department}: {d.Status} ({d.Probability:P0}, from {d.StatusSource})");
    foreach (var w in result.Warnings) Console.WriteLine("  warning: " + w);
    return 0;
}
catch (SamadhanApiException ex)
{
    Console.WriteLine("service error: " + ex.Message);
    foreach (var d in ex.Details) Console.WriteLine("  " + d);
    return 2;
}
catch (HttpRequestException ex)
{
    Console.WriteLine("cannot reach the service: " + ex.Message);
    return 3;
}
