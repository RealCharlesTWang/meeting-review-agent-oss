import type { Locale } from "./locale";

const API_ROOT = "/backend/v1/recordings";

export const MAX_UPLOAD_BYTES = 128 * 1024 * 1024;

export type AudioType = "audio/wav" | "audio/mpeg" | "audio/mp4";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export interface Job {
  id: string;
  recording_id: string;
  status: JobStatus;
  attempts: number;
  error_code: string | null;
  created_at: string;
  updated_at: string;
}

interface Recording {
  id: string;
  filename: string;
  content_type: AudioType;
  size_bytes: number;
  created_at: string;
}

export interface RecordingSummary extends Recording {
  job_status: JobStatus | null;
}

export interface RecordingDetail extends Recording {
  job: Job | null;
}

export interface StoredSegment {
  id: string;
  position: number;
  speaker: string;
  start: number;
  end: number;
  text: string;
}

export interface StoredTranscript {
  recording_id: string;
  segments: StoredSegment[];
}

export interface Finding {
  text: string;
  evidence_segment_ids: string[];
}

export interface Topic extends Finding {
  title: string;
}

export interface Decision extends Finding {
  status: "proposed" | "confirmed" | "rejected" | "unresolved";
}

export interface ActionItem extends Finding {
  owner_speaker_id: string | null;
  due_raw: string | null;
}

export interface BusinessTag {
  label: string;
  evidence_segment_ids: string[];
}

export interface ReviewReport {
  summary: Finding | null;
  topics: Topic[];
  decisions: Decision[];
  action_items: ActionItem[];
  risks: Finding[];
  business_tags: BusinessTag[];
}

interface AnalysisJob extends Job {
  transcription_job_id: string;
  model: string;
  template_version: string;
}

export interface StoredReview {
  id: string;
  analysis_job_id: string;
  recording_id: string;
  transcription_job_id: string;
  model: string;
  template_version: string;
  result: ReviewReport;
  created_at: string;
}

export interface AnalysisDetail {
  job: AnalysisJob;
  report: StoredReview | null;
}

export interface RecordingCreated {
  recording_id: string;
  upload_url: string;
  upload_headers: Record<string, string>;
  expires_in_seconds: number;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const errorMessages: Record<Locale, Record<string, string>> = {
  en: {
    audio_too_large: "The recording is too large. Choose a smaller file.",
    upload_missing: "Upload the recording before submitting it.",
    upload_mismatch: "The file does not match the recording details. Choose it again.",
    recording_not_found: "This recording could not be found.",
    transcript_not_ready: "The transcript is still being processed.",
    storage_unavailable: "Recording storage is temporarily unavailable. Try again.",
    database_unavailable: "The service is temporarily unavailable. Try again shortly.",
    upload_link_invalid: "The upload link is no longer valid. Choose the file again.",
    upload_network_error: "Could not reach recording storage. Try again.",
  },
  zh: {
    audio_too_large: "录音太大，请选择较小的文件。",
    upload_missing: "录音还未上传，请完成上传后再提交。",
    upload_mismatch: "录音和建档信息不一致，请重新选择文件。",
    recording_not_found: "找不到这条录音。",
    transcript_not_ready: "转写还在处理中。",
    storage_unavailable: "录音存储暂时不可用，请重试。",
    database_unavailable: "服务暂时不可用，请稍后重试。",
    upload_link_invalid: "上传链接失效，请重新选择文件。",
    upload_network_error: "无法连接录音存储，请重试。",
  },
};

export function formatApiError(error: unknown, locale: Locale, fallback?: string): string {
  if (error instanceof ApiError) {
    const message = errorMessages[locale][error.code];
    if (message) return message;
    if (error.code === "upload_failed") {
      return locale === "zh"
        ? `录音上传失败（${error.status}），请重试。`
        : `Upload failed (${error.status}). Try again.`;
    }
    if (error.status === 422) {
      return locale === "zh"
        ? "请求内容无效，请检查文件后重试。"
        : "The request was invalid. Check the file and try again.";
    }
    if (error.status > 0) {
      return locale === "zh" ? `请求失败（${error.status}）。` : `Request failed (${error.status}).`;
    }
  }
  return fallback ?? (
    locale === "zh" ? "暂时无法连接工作台，请重试。" : "Could not reach the workspace. Try again."
  );
}

async function request(url: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(url, { cache: "no-store", ...options });
  if (response.ok) return response;

  const body = await response.json().catch(() => null);
  const code =
    typeof body?.error?.code === "string" ? body.error.code : "request_failed";
  throw new ApiError(response.status, code, `Request failed (${response.status}).`);
}

async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await request(url, options);
  return response.json() as Promise<T>;
}

function recordingPath(recordingId: string): string {
  return `${API_ROOT}/${encodeURIComponent(recordingId)}`;
}

export async function getRecordings(signal?: AbortSignal): Promise<RecordingSummary[]> {
  const payload = await api<{ recordings: RecordingSummary[] }>(`${API_ROOT}?limit=100`, { signal });
  return payload.recordings;
}

export function getRecording(recordingId: string, signal?: AbortSignal): Promise<RecordingDetail> {
  return api(recordingPath(recordingId), { signal });
}

export function getTranscript(recordingId: string, signal?: AbortSignal): Promise<StoredTranscript> {
  return api(`${recordingPath(recordingId)}/transcript`, { signal });
}

export async function getAnalysis(recordingId: string, signal?: AbortSignal): Promise<AnalysisDetail | null> {
  try {
    return await api(`${recordingPath(recordingId)}/analysis`, { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.code === "analysis_not_requested") {
      return null;
    }
    throw error;
  }
}

export function requestAnalysis(recordingId: string, signal?: AbortSignal): Promise<AnalysisJob> {
  return api(`${recordingPath(recordingId)}/analysis`, { method: "POST", signal });
}

export async function deleteRecording(
  recordingId: string,
  signal?: AbortSignal,
): Promise<"deleted" | "cleanup_pending"> {
  const response = await request(recordingPath(recordingId), { method: "DELETE", signal });
  return response.status === 202 ? "cleanup_pending" : "deleted";
}

export async function deleteAnalysis(recordingId: string, signal?: AbortSignal): Promise<void> {
  await request(`${recordingPath(recordingId)}/analysis`, { method: "DELETE", signal });
}

export function startProcessing(
  recordingId: string,
  options: { analyze?: boolean; signal?: AbortSignal } = {},
): Promise<Job> {
  const query = options.analyze ? "?analyze=true" : "";
  return api(`${recordingPath(recordingId)}/process${query}`, { method: "POST", signal: options.signal });
}

export function getAudioUrl(recordingId: string): string {
  return `${recordingPath(recordingId)}/audio`;
}

export function audioType(file: File): AudioType | undefined {
  const extension = /\.([^.]+)$/.exec(file.name)?.[1].toLowerCase();
  switch (extension) {
    case "wav": return "audio/wav";
    case "mp3": return "audio/mpeg";
    case "m4a": return "audio/mp4";
  }
}

export function createRecording(file: File, contentType: AudioType, signal?: AbortSignal): Promise<RecordingCreated> {
  return api(API_ROOT, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename: file.name, content_type: contentType, size_bytes: file.size }),
    signal,
  });
}

export function putRecording(
  recording: RecordingCreated,
  file: File,
  options: { signal?: AbortSignal; onProgress?: (percent: number) => void } = {},
): Promise<void> {
  const { signal, onProgress } = options;
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Upload cancelled", "AbortError"));
      return;
    }

    const request = new XMLHttpRequest();
    request.open("PUT", recording.upload_url);
    // Sending the File makes the browser supply its signed Content-Length header.
    for (const [name, value] of Object.entries(recording.upload_headers)) {
      if (name.toLowerCase() !== "content-length") request.setRequestHeader(name, value);
    }

    const abort = () => request.abort();
    request.addEventListener("loadend", () => signal?.removeEventListener("abort", abort));
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress?.(Math.round((event.loaded / event.total) * 100));
      }
    });
    request.addEventListener("load", () => {
      // A PUT retried after a lost response can find the original object already saved.
      // The processing endpoint verifies its size and content type before enqueueing.
      if ((request.status >= 200 && request.status < 300) || request.status === 412) {
        onProgress?.(100);
        resolve();
        return;
      }
      const expired = request.status === 403;
      reject(new ApiError(
        request.status,
        expired ? "upload_link_invalid" : "upload_failed",
        expired ? "The upload link is no longer valid." : `Upload failed (${request.status}).`,
      ));
    });
    request.addEventListener("error", () => {
      reject(new ApiError(0, "upload_network_error", "Could not reach recording storage."));
    });
    request.addEventListener("abort", () => reject(new DOMException("Upload cancelled", "AbortError")));
    signal?.addEventListener("abort", abort, { once: true });
    request.send(file);
  });
}
