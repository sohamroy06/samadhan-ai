# Calling the service from the SAMADHAN portal (.NET)

The service is a plain JSON-over-HTTP REST API. Any .NET version can call it. `Samadhan.Client` is a small
typed wrapper: it targets `netstandard2.0`, so it works from .NET Framework 4.6.1+ and from .NET 6/8.

> The C# in this folder was written to match the API's OpenAPI document (a script checked that every field name
> matches) but **it has not been compiled**: there was no .NET SDK where it was written. Run `dotnet build` first.

## 1. Add it to the portal solution

```
dotnet build dotnet/Samadhan.Client
```
Add a project reference to `Samadhan.Client.csproj` (or copy the three files into your own project and add the
NuGet package `System.Text.Json`).

## 2. ASP.NET Core (.NET 6/8): register once

```csharp
// Program.cs
builder.Services.AddHttpClient("samadhan", c =>
{
    c.BaseAddress = new Uri(builder.Configuration["Samadhan:BaseUrl"]!);      // e.g. http://10.0.0.5:8000/   (trailing slash)
    c.Timeout = TimeSpan.FromSeconds(120);                                    // OCR of scanned files can take a while
    c.DefaultRequestHeaders.Add("X-API-Key", builder.Configuration["Samadhan:ApiKey"]!);
});
builder.Services.AddScoped(sp => new SamadhanClient(sp.GetRequiredService<IHttpClientFactory>().CreateClient("samadhan")));
```
Keep the API key in user-secrets / environment / your secret store, not in `appsettings.json` in source control.

## 3. Use it

```csharp
public class GrievanceAssessmentController : ControllerBase
{
    private readonly SamadhanClient _samadhan;
    public GrievanceAssessmentController(SamadhanClient samadhan) => _samadhan = samadhan;

    [HttpPost("api/grievances/{id}/assess")]
    public async Task<IActionResult> Assess(int id, CancellationToken ct)
    {
        var complaint = await _repo.GetComplaintAsync(id);               // your own data access; names below are examples
        var request = new CreateGrievanceRequest
        {
            ExternalId = complaint.Id.ToString(),       // stable portal ID makes delivery retries safe
            ComplaintText = complaint.Text
        };

        foreach (var action in complaint.DepartmentActions)
        {
            var dept = new DepartmentIn
            {
                Department = action.DepartmentName,
                Role = action.IsLead ? "Lead" : "Supporting",
                Remarks = action.ActionTakenRemarks ?? ""
            };
            foreach (var file in action.Attachments.Take(3))
                dept.Attachments.Add(AttachmentIn.FromBytes(file.FileName, await _files.ReadAllBytesAsync(file.Path, ct)));
            request.Records.Add(dept);
        }

        try
        {
            StoredGrievance saved = await _samadhan.CreateGrievanceAsync(request, ct);
            // Persist saved.Id with the portal record; show saved.Assessment and queue it if NeedsReview.
            // A retry with the same ExternalId returns this saved assessment without rerunning the model.
            return Ok(saved);
        }
        catch (SamadhanApiException ex) when (ex.Code == "model_unavailable")
        {
            return StatusCode(503, "Assessment service is not ready.");
        }
    }
}
```

On page reload, retrieve the stored result rather than calling `AssessAsync` again:

```csharp
StoredGrievance saved = await _samadhan.GetGrievanceAsync(portalRecord.SamadhanId, ct);
return Ok(saved.Assessment);
```

When department remarks are updated, deliberately recalculate and replace the saved assessment:

```csharp
StoredGrievance updated = await _samadhan.ReassessGrievanceAsync(portalRecord.SamadhanId, request, ct);
```

`GetGrievancesAsync(limit, offset)` lists stored results. `AssessAsync` remains available for one-off, non-persisting
inference; use `CreateGrievanceAsync` for the live persist-and-display workflow.

### Do not make the officer wait for OCR
Reading a scanned page takes about 1-3 seconds. Read each file **once, when it is uploaded**, keep the text, and send
the text later:

```csharp
ExtractResult r = await _samadhan.ExtractAsync(fileName, bytes, ct);
// save r.Text (masked) with the attachment row
...
dept.AttachmentText = savedText;      // instead of dept.Attachments.Add(...)
```

## 4. Handling results

| Field | What the portal should do |
|---|---|
| `NeedsReview == true` | Show to an officer before anyone relies on it. |
| `ResolutionCategory` | Fully Resolved / Partially Resolved / Action Initiated / Pending / Inconclusive. |
| `ResolutionScore` | 0-100, or `null` for Inconclusive. It combines status probabilities, complaint relevance, and department role; treat as indicative, not calibrated. |
| `DepartmentResults[i].StatusSource` | `remark`, `attachment` or `none`. Show "from attachment" to the officer. |
| `DepartmentResults[i].RelevanceProbability` | Probability that the remark/document addresses the complaint. Low relevance should be reviewed. |
| `Warnings`, `Evidence` | Display as the explanation. |

For `/api/v1/classify`, pass `ClassifyRequest.ComplaintText` along with `Texts` to receive per-remark relevance
probabilities. The field is optional for clients that only need standalone status predictions.

Errors arrive as `SamadhanApiException` with `StatusCode`, `Code` (`unauthorized`, `validation_error`,
`payload_too_large`, `model_unavailable`) and `RequestId`. Log `RequestId`; it matches the service log line.

## 5. .NET Framework (4.x) notes

- Reference the library as above. Add `System.Text.Json` from NuGet.
- Enable TLS 1.2 if you call over HTTPS: `ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;`
- Do not call `.Result` / `.Wait()` on the async methods inside ASP.NET request threads (deadlock risk). Use `async`/`await`.
- Share one `HttpClient`/`SamadhanClient` for the life of the application.

## 6. Prefer a generated client?

`docs/openapi.json` is the full typed contract. `nswag openapi2csclient /input:docs/openapi.json /output:SamadhanApi.cs`
(or Kiota) generates one. The hand-written client above is smaller and gives clearer errors, but either works.

## 7. Try it without the portal

```
set SAMADHAN_URL=http://127.0.0.1:8000/
dotnet run --project dotnet/Samadhan.Sample -- data\demo_attachments\action_report_scanned.pdf
```
