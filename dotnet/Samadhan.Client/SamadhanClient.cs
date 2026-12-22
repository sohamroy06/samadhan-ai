using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;

namespace Samadhan.Client
{
    /// <summary>The service answered with an error. Code is e.g. "unauthorized", "validation_error", "model_unavailable".</summary>
    public sealed class SamadhanApiException : Exception
    {
        public int StatusCode { get; }
        public string Code { get; }
        public string? RequestId { get; }
        public IReadOnlyList<string> Details { get; }

        public SamadhanApiException(int statusCode, string code, string message, string? requestId, IReadOnlyList<string>? details = null)
            : base($"{(int)statusCode} {code}: {message}" + (requestId != null ? $" [request {requestId}]" : ""))
        {
            StatusCode = statusCode; Code = code; RequestId = requestId;
            Details = details ?? new List<string>();
        }

        internal static SamadhanApiException From(int status, string body, string? headerRequestId)
        {
            string code = "error", message = string.IsNullOrWhiteSpace(body) ? "Request failed." : body;
            string? rid = headerRequestId;
            var details = new List<string>();
            try
            {
                using (var doc = JsonDocument.Parse(body))
                {
                    if (doc.RootElement.TryGetProperty("error", out var err))
                    {
                        if (err.TryGetProperty("code", out var c) && c.ValueKind == JsonValueKind.String) code = c.GetString() ?? code;
                        if (err.TryGetProperty("message", out var m) && m.ValueKind == JsonValueKind.String) message = m.GetString() ?? message;
                        if (err.TryGetProperty("request_id", out var r) && r.ValueKind == JsonValueKind.String) rid = r.GetString() ?? rid;
                        if (err.TryGetProperty("details", out var d) && d.ValueKind == JsonValueKind.Array)
                            foreach (var item in d.EnumerateArray())
                                details.Add(item.ToString());
                    }
                }
            }
            catch (JsonException) { /* body was not JSON: keep the raw text as the message */ }
            return new SamadhanApiException(status, code, message, rid, details);
        }
    }

    /// <summary>
    /// Typed client for the SAMADHAN grievance-resolution service. Thread-safe. Reuse one instance (or inject an
    /// HttpClient from IHttpClientFactory); do not create one per call.
    /// The BaseAddress must end with "/" (for example http://10.0.0.5:8000/).
    /// </summary>
    public sealed class SamadhanClient : IDisposable
    {
        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
        };

        private readonly HttpClient _http;
        private readonly bool _ownsHttp;
        private readonly string? _apiKey;

        /// <summary>Use an HttpClient you manage (for example from IHttpClientFactory). Set its BaseAddress, and either
        /// pass apiKey here or add the X-API-Key default header yourself.</summary>
        public SamadhanClient(HttpClient http, string? apiKey = null)
        {
            _http = http ?? throw new ArgumentNullException(nameof(http));
            _apiKey = string.IsNullOrWhiteSpace(apiKey) ? null : apiKey;
            _ownsHttp = false;
        }

        /// <summary>Create and own an HttpClient. Timeout defaults to 120 s because OCR of scanned files can take a while.</summary>
        public SamadhanClient(Uri baseAddress, string? apiKey = null, TimeSpan? timeout = null)
        {
            if (baseAddress == null) throw new ArgumentNullException(nameof(baseAddress));
            var s = baseAddress.ToString();
            if (!s.EndsWith("/")) baseAddress = new Uri(s + "/");
            _http = new HttpClient { BaseAddress = baseAddress, Timeout = timeout ?? TimeSpan.FromSeconds(120) };
            _apiKey = string.IsNullOrWhiteSpace(apiKey) ? null : apiKey;
            _ownsHttp = true;
        }

        public Task<HealthResult> HealthAsync(CancellationToken ct = default) =>
            SendAsync<HealthResult>(HttpMethod.Get, "api/v1/health", null, ct);

        /// <summary>The main call: one grievance with its department remarks (and attachments) in, one assessment out.</summary>
        public Task<AssessResult> AssessAsync(AssessRequest request, CancellationToken ct = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            return SendAsync<AssessResult>(HttpMethod.Post, "api/v1/assess", JsonBody(request), ct);
        }

        /// <summary>Assess and save a grievance. Repeated ExternalId values return the saved result without inference.</summary>
        public Task<StoredGrievance> CreateGrievanceAsync(CreateGrievanceRequest request, CancellationToken ct = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            return SendAsync<StoredGrievance>(HttpMethod.Post, "api/v1/grievances", JsonBody(request), ct);
        }

        /// <summary>Read saved assessments without invoking the model.</summary>
        public Task<StoredGrievancePage> GetGrievancesAsync(int limit = 100, int offset = 0, CancellationToken ct = default)
        {
            if (limit < 1 || limit > 500) throw new ArgumentOutOfRangeException(nameof(limit), "Limit must be between 1 and 500.");
            if (offset < 0) throw new ArgumentOutOfRangeException(nameof(offset), "Offset cannot be negative.");
            return SendAsync<StoredGrievancePage>(HttpMethod.Get,
                $"api/v1/grievances?limit={limit}&offset={offset}", null, ct);
        }

        /// <summary>Read one saved grievance and assessment without invoking the model.</summary>
        public Task<StoredGrievance> GetGrievanceAsync(string id, CancellationToken ct = default)
        {
            if (string.IsNullOrWhiteSpace(id)) throw new ArgumentException("A service grievance ID is required.", nameof(id));
            return SendAsync<StoredGrievance>(HttpMethod.Get,
                "api/v1/grievances/" + Uri.EscapeDataString(id), null, ct);
        }

        /// <summary>Reassess and replace a saved grievance after its complaint or department remarks change.</summary>
        public Task<StoredGrievance> ReassessGrievanceAsync(string id, AssessRequest request, CancellationToken ct = default)
        {
            if (string.IsNullOrWhiteSpace(id)) throw new ArgumentException("A service grievance ID is required.", nameof(id));
            if (request == null) throw new ArgumentNullException(nameof(request));
            return SendAsync<StoredGrievance>(HttpMethod.Put,
                "api/v1/grievances/" + Uri.EscapeDataString(id), JsonBody(request), ct);
        }

        /// <summary>Classify many remarks at once (max 500 per call).</summary>
        public Task<ClassifyResult> ClassifyAsync(IEnumerable<string> texts, CancellationToken ct = default)
        {
            var body = new ClassifyRequest { Texts = texts.ToList() };
            return SendAsync<ClassifyResult>(HttpMethod.Post, "api/v1/classify", JsonBody(body), ct);
        }

        /// <summary>Read the text of one file (PDF, scan, image, DOCX, TXT). Call it when a file is uploaded, keep the
        /// text, and send it later as DepartmentIn.AttachmentText so OCR is not repeated.</summary>
        public Task<ExtractResult> ExtractAsync(string fileName, byte[] content, CancellationToken ct = default)
        {
            var form = new MultipartFormDataContent();
            var file = new ByteArrayContent(content);
            file.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
            form.Add(file, "file", fileName);
            return SendAsync<ExtractResult>(HttpMethod.Post, "api/v1/extract", form, ct);
        }

        private static HttpContent JsonBody(object value) =>
            new StringContent(JsonSerializer.Serialize(value, value.GetType(), JsonOptions), Encoding.UTF8, "application/json");

        private async Task<T> SendAsync<T>(HttpMethod method, string path, HttpContent? content, CancellationToken ct)
        {
            using (var req = new HttpRequestMessage(method, path) { Content = content })
            {
                if (_apiKey != null) req.Headers.Add("X-API-Key", _apiKey);
                using (var resp = await _http.SendAsync(req, ct).ConfigureAwait(false))
                {
                    string? rid = resp.Headers.TryGetValues("X-Request-ID", out var values) ? values.FirstOrDefault() : null;
                    var body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                    if (!resp.IsSuccessStatusCode)
                        throw SamadhanApiException.From((int)resp.StatusCode, body, rid);
                    var result = JsonSerializer.Deserialize<T>(body, JsonOptions);
                    if (result == null)
                        throw new SamadhanApiException((int)resp.StatusCode, "empty_response", "The service returned an empty body.", rid);
                    return result;
                }
            }
        }

        public void Dispose()
        {
            if (_ownsHttp) _http.Dispose();
        }
    }
}
