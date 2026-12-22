using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Samadhan.Client
{
    // ------------------------------------------------------------------ requests
    public sealed class AttachmentIn
    {
        [JsonPropertyName("filename")] public string Filename { get; set; } = "";
        [JsonPropertyName("content_base64")] public string ContentBase64 { get; set; } = "";

        /// <summary>Wrap the bytes of a file stored by the portal (PDF, scan, image, DOCX or TXT).</summary>
        public static AttachmentIn FromBytes(string filename, byte[] content) =>
            new AttachmentIn { Filename = filename, ContentBase64 = Convert.ToBase64String(content) };
    }

    public sealed class DepartmentIn
    {
        [JsonPropertyName("department")] public string Department { get; set; } = "";
        /// <summary>"Lead" or "Supporting" (optional).</summary>
        [JsonPropertyName("role")] public string? Role { get; set; }
        [JsonPropertyName("remarks")] public string Remarks { get; set; } = "";
        /// <summary>Up to 3 files. Read automatically (OCR for scans).</summary>
        [JsonPropertyName("attachments")] public List<AttachmentIn> Attachments { get; set; } = new List<AttachmentIn>();
        /// <summary>Text you already got from ExtractAsync. Use it to avoid reading the same file twice.</summary>
        [JsonPropertyName("attachment_text")] public string? AttachmentText { get; set; }
    }

    public class AssessRequest
    {
        [JsonPropertyName("complaint_text")] public string ComplaintText { get; set; } = "";
        [JsonPropertyName("place")] public string? Place { get; set; }
        [JsonPropertyName("records")] public List<DepartmentIn> Records { get; set; } = new List<DepartmentIn>();
    }

    public sealed class CreateGrievanceRequest : AssessRequest
    {
        /// <summary>Stable portal ID used to make repeated deliveries idempotent.</summary>
        [JsonPropertyName("external_id")] public string? ExternalId { get; set; }
    }

    public sealed class ClassifyRequest
    {
        [JsonPropertyName("texts")] public List<string> Texts { get; set; } = new List<string>();
        [JsonPropertyName("complaint_text")] public string ComplaintText { get; set; } = "";
    }

    // ----------------------------------------------------------------- responses
    public sealed class LanguageInfo
    {
        [JsonPropertyName("script")] public string Script { get; set; } = "";
        [JsonPropertyName("latin_share")] public double LatinShare { get; set; }
        [JsonPropertyName("english_ok")] public bool EnglishOk { get; set; }
    }

    public sealed class FileReport
    {
        [JsonPropertyName("filename")] public string Filename { get; set; } = "";
        [JsonPropertyName("method")] public string? Method { get; set; }
        [JsonPropertyName("pages")] public int Pages { get; set; }
        [JsonPropertyName("scanned_pages")] public int ScannedPages { get; set; }
        [JsonPropertyName("chars")] public int Chars { get; set; }
        [JsonPropertyName("truncated")] public bool Truncated { get; set; }
        [JsonPropertyName("language")] public LanguageInfo? Language { get; set; }
        [JsonPropertyName("warnings")] public List<string> Warnings { get; set; } = new List<string>();
        [JsonPropertyName("error")] public string? Error { get; set; }
    }

    public sealed class AttachmentSummary
    {
        [JsonPropertyName("files")] public List<FileReport> Files { get; set; } = new List<FileReport>();
        [JsonPropertyName("chars")] public int Chars { get; set; }
        [JsonPropertyName("language")] public LanguageInfo? Language { get; set; }
        /// <summary>True if the attachment decided this department's status.</summary>
        [JsonPropertyName("used")] public bool Used { get; set; }
        [JsonPropertyName("status")] public string? Status { get; set; }
        [JsonPropertyName("probability")] public double? Probability { get; set; }
        [JsonPropertyName("relevance_probability")] public double? RelevanceProbability { get; set; }
        [JsonPropertyName("confident")] public bool? Confident { get; set; }
        [JsonPropertyName("mixed")] public bool? Mixed { get; set; }
        [JsonPropertyName("snippet")] public string? Snippet { get; set; }
        [JsonPropertyName("windows_considered")] public int? WindowsConsidered { get; set; }
        /// <summary>Why the attachment could not be used, if so.</summary>
        [JsonPropertyName("issue")] public string? Issue { get; set; }
    }

    public sealed class DepartmentResult
    {
        [JsonPropertyName("department")] public string Department { get; set; } = "";
        [JsonPropertyName("role")] public string? Role { get; set; }
        /// <summary>Completed, In Progress, Referred, Unclear, or Pending (no remarks and no usable attachment).</summary>
        [JsonPropertyName("status")] public string Status { get; set; } = "";
        /// <summary>"remark", "attachment" or "none".</summary>
        [JsonPropertyName("status_source")] public string StatusSource { get; set; } = "";
        [JsonPropertyName("probability")] public double Probability { get; set; }
        [JsonPropertyName("probs")] public Dictionary<string, double>? Probs { get; set; }
        [JsonPropertyName("relevance_probability")] public double? RelevanceProbability { get; set; }
        [JsonPropertyName("remarks")] public string Remarks { get; set; } = "";
        [JsonPropertyName("remarks_empty")] public bool RemarksEmpty { get; set; }
        [JsonPropertyName("low_certainty")] public bool LowCertainty { get; set; }
        [JsonPropertyName("attachment_referenced")] public bool AttachmentReferenced { get; set; }
        [JsonPropertyName("bare_claim")] public bool BareClaim { get; set; }
        [JsonPropertyName("conflict")] public bool Conflict { get; set; }
        [JsonPropertyName("attachment")] public AttachmentSummary? Attachment { get; set; }
    }

    public sealed class AssessResult
    {
        /// <summary>0-100, or null when the remarks cannot be understood (category Inconclusive).</summary>
        [JsonPropertyName("resolution_score")] public int? ResolutionScore { get; set; }
        /// <summary>Fully Resolved, Partially Resolved, Action Initiated, Pending or Inconclusive.</summary>
        [JsonPropertyName("resolution_category")] public string ResolutionCategory { get; set; } = "";
        [JsonPropertyName("confidence")] public double Confidence { get; set; }
        /// <summary>When true, show it to an officer before anyone relies on it.</summary>
        [JsonPropertyName("needs_review")] public bool NeedsReview { get; set; }
        [JsonPropertyName("evidence")] public List<string> Evidence { get; set; } = new List<string>();
        [JsonPropertyName("warnings")] public List<string> Warnings { get; set; } = new List<string>();
        [JsonPropertyName("department_results")] public List<DepartmentResult> DepartmentResults { get; set; } = new List<DepartmentResult>();
        [JsonPropertyName("complaint_text")] public string ComplaintText { get; set; } = "";
        [JsonPropertyName("model_version")] public string ModelVersion { get; set; } = "";
        [JsonPropertyName("review_threshold")] public double ReviewThreshold { get; set; }
        [JsonPropertyName("relevance_threshold")] public double? RelevanceThreshold { get; set; }
        [JsonPropertyName("attachment_mode")] public string AttachmentMode { get; set; } = "";
        [JsonPropertyName("notes")] public List<string> Notes { get; set; } = new List<string>();
        [JsonPropertyName("elapsed_ms")] public int ElapsedMs { get; set; }
    }

    public sealed class StoredDepartment
    {
        [JsonPropertyName("department")] public string Department { get; set; } = "";
        [JsonPropertyName("role")] public string? Role { get; set; }
        [JsonPropertyName("remarks")] public string Remarks { get; set; } = "";
    }

    public sealed class StoredGrievance
    {
        [JsonPropertyName("id")] public string Id { get; set; } = "";
        [JsonPropertyName("external_id")] public string? ExternalId { get; set; }
        [JsonPropertyName("complaint_text")] public string ComplaintText { get; set; } = "";
        [JsonPropertyName("place")] public string? Place { get; set; }
        [JsonPropertyName("records")] public List<StoredDepartment> Records { get; set; } = new List<StoredDepartment>();
        [JsonPropertyName("assessment")] public AssessResult Assessment { get; set; } = new AssessResult();
        [JsonPropertyName("created_at")] public string CreatedAt { get; set; } = "";
        [JsonPropertyName("updated_at")] public string UpdatedAt { get; set; } = "";
        [JsonPropertyName("cached")] public bool Cached { get; set; }
    }

    public sealed class StoredGrievancePage
    {
        [JsonPropertyName("items")] public List<StoredGrievance> Items { get; set; } = new List<StoredGrievance>();
        [JsonPropertyName("total")] public int Total { get; set; }
        [JsonPropertyName("limit")] public int Limit { get; set; }
        [JsonPropertyName("offset")] public int Offset { get; set; }
    }

    public sealed class ClassifyItem
    {
        [JsonPropertyName("status")] public string Status { get; set; } = "";
        [JsonPropertyName("probability")] public double Probability { get; set; }
        [JsonPropertyName("probs")] public Dictionary<string, double> Probs { get; set; } = new Dictionary<string, double>();
        [JsonPropertyName("relevance_probability")] public double? RelevanceProbability { get; set; }
        [JsonPropertyName("needs_review")] public bool NeedsReview { get; set; }
    }

    public sealed class ClassifyResult
    {
        [JsonPropertyName("results")] public List<ClassifyItem> Results { get; set; } = new List<ClassifyItem>();
        [JsonPropertyName("threshold")] public double Threshold { get; set; }
        [JsonPropertyName("relevance_threshold")] public double? RelevanceThreshold { get; set; }
        [JsonPropertyName("model_version")] public string ModelVersion { get; set; } = "";
        [JsonPropertyName("elapsed_ms")] public int ElapsedMs { get; set; }
    }

    public sealed class ExtractResult
    {
        [JsonPropertyName("filename")] public string Filename { get; set; } = "";
        /// <summary>Text with phone, email and ID numbers masked. Pass it back as DepartmentIn.AttachmentText.</summary>
        [JsonPropertyName("text")] public string Text { get; set; } = "";
        [JsonPropertyName("method")] public string Method { get; set; } = "";
        [JsonPropertyName("pages")] public int Pages { get; set; }
        [JsonPropertyName("scanned_pages")] public int ScannedPages { get; set; }
        [JsonPropertyName("chars")] public int Chars { get; set; }
        [JsonPropertyName("truncated")] public bool Truncated { get; set; }
        [JsonPropertyName("language")] public LanguageInfo Language { get; set; } = new LanguageInfo();
        [JsonPropertyName("warnings")] public List<string> Warnings { get; set; } = new List<string>();
    }

    public sealed class ModelInfo
    {
        [JsonPropertyName("version")] public string Version { get; set; } = "";
        [JsonPropertyName("base_model")] public string BaseModel { get; set; } = "";
        [JsonPropertyName("ensemble_size")] public int EnsembleSize { get; set; }
        [JsonPropertyName("labels")] public List<string> Labels { get; set; } = new List<string>();
        [JsonPropertyName("max_len")] public int MaxLen { get; set; }
        [JsonPropertyName("input_mode")] public string InputMode { get; set; } = "";
        [JsonPropertyName("relevance_threshold")] public double? RelevanceThreshold { get; set; }
    }

    public sealed class HealthResult
    {
        [JsonPropertyName("model_loaded")] public bool ModelLoaded { get; set; }
        [JsonPropertyName("error")] public string? Error { get; set; }
        [JsonPropertyName("model")] public ModelInfo? Model { get; set; }
        [JsonPropertyName("review_threshold")] public double ReviewThreshold { get; set; }
        [JsonPropertyName("attachment_mode")] public string AttachmentMode { get; set; } = "";
        [JsonPropertyName("attachments_need_review")] public bool AttachmentsNeedReview { get; set; }
        /// <summary>Keys such as "ocr" (bool), "ocr_languages" (array), "pdf" (bool).</summary>
        [JsonPropertyName("capabilities")] public Dictionary<string, JsonElement> Capabilities { get; set; } = new Dictionary<string, JsonElement>();
        [JsonPropertyName("auth_required")] public bool AuthRequired { get; set; }
        /// <summary>Only filled when the demo UI is enabled.</summary>
        [JsonPropertyName("model_dir")] public string? ModelDir { get; set; }
        [JsonPropertyName("supabase_enabled")] public bool SupabaseEnabled { get; set; }
        [JsonPropertyName("supabase_source_requested")] public bool SupabaseSourceRequested { get; set; }
        [JsonPropertyName("supabase_warning")] public string? SupabaseWarning { get; set; }
    }
}
