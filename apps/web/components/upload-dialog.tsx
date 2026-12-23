"use client";

import { CloudUpload, FileAudio, LoaderCircle, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { DragEvent, FormEvent } from "react";

import {
  ApiError,
  audioType,
  createRecording,
  formatApiError,
  MAX_UPLOAD_BYTES,
  putRecording,
  startProcessing,
} from "../lib/api";
import type { RecordingCreated } from "../lib/api";
import { useLocale } from "./locale-provider";
import styles from "./upload-dialog.module.css";

type ActivePhase = "creating" | "uploading" | "submitting";
type ValidationError = "multiple" | "format" | "empty" | "size" | "filename";
type UploadError =
  | { kind: "validation"; code: ValidationError }
  | { kind: "request"; phase: ActivePhase; cause: unknown };

const COPY = {
  en: {
    title: "Upload recording",
    description: "We'll transcribe the audio and use DeepSeek to generate a review report.",
    close: "Close upload",
    choose: "Choose an audio file",
    dropzone: "Choose or drop a recording",
    formats: "WAV, MP3, or M4A, up to 128 MiB",
    replace: "Choose a different file",
    progress: "Upload progress",
    cancel: "Cancel",
    busy: "Processing…",
    submit: "Upload and review",
    phase: {
      creating: "Creating recording entry",
      uploading: "Uploading recording",
      submitting: "Starting transcription and review",
    },
    validationErrors: {
      multiple: "Choose one recording at a time.",
      format: "Choose a WAV, MP3, or M4A recording.",
      empty: "This recording is empty. Choose another file.",
      size: "The file exceeds the 128 MiB limit.",
      filename: "Shorten the file name and select it again.",
    },
    requestErrors: {
      creating: "Could not create the recording entry. Check your connection and try again.",
      uploading: "Could not upload the recording. Check your connection and try again.",
      submitting: "Could not start transcription and review. Check your connection and try again.",
    },
  },
  zh: {
    title: "上传录音",
    description: "上传后自动转写，转写文本将交给 DeepSeek 生成复盘。",
    close: "关闭上传",
    choose: "选择录音文件",
    dropzone: "点击选择或拖入录音",
    formats: "WAV、MP3 或 M4A，最大 128 MiB",
    replace: "点击可更换",
    progress: "录音上传进度",
    cancel: "取消",
    busy: "处理中…",
    submit: "上传并复盘",
    phase: {
      creating: "正在创建录音记录",
      uploading: "正在上传录音",
      submitting: "正在提交转写与复盘任务",
    },
    validationErrors: {
      multiple: "每次请选择一段录音。",
      format: "请选择 WAV、MP3 或 M4A 录音。",
      empty: "录音文件为空，请重新选择。",
      size: "录音大小不能超过 128 MiB。",
      filename: "文件名过长，请缩短后重新选择。",
    },
    requestErrors: {
      creating: "创建录音记录失败，请检查连接后重试。",
      uploading: "上传录音失败，请检查连接后重试。",
      submitting: "提交转写与复盘任务失败，请检查连接后重试。",
    },
  },
};

interface Props {
  onClose: () => void;
  onUploaded: (recordingId: string) => void;
}

function fileSize(bytes: number): string {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MiB`
    : `${Math.max(1, Math.round(bytes / 1024))} KiB`;
}

export function UploadDialog({ onClose, onUploaded }: Props) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const dialogRef = useRef<HTMLDialogElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const draft = useRef<{ recording: RecordingCreated; uploaded: boolean } | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [phase, setPhase] = useState<"idle" | ActivePhase>("idle");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<UploadError | null>(null);
  const [dragging, setDragging] = useState(false);
  const busy = phase !== "idle";

  useEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    return () => {
      activeRequest.current?.abort();
      dialog?.close();
    };
  }, []);

  function selectFiles(files: FileList | null) {
    if (!files?.length || activeRequest.current) return;
    const selected = files[0];
    draft.current = null;
    setFile(null);
    setProgress(0);
    if (files.length > 1) return setError({ kind: "validation", code: "multiple" });
    if (!audioType(selected)) return setError({ kind: "validation", code: "format" });
    if (!selected.size) return setError({ kind: "validation", code: "empty" });
    if (selected.size > MAX_UPLOAD_BYTES) return setError({ kind: "validation", code: "size" });
    if (selected.name.trim().length > 255) return setError({ kind: "validation", code: "filename" });
    setError(null);
    setFile(selected);
  }

  function dropFile(event: DragEvent<HTMLButtonElement>) {
    event.preventDefault();
    setDragging(false);
    selectFiles(event.dataTransfer.files);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || activeRequest.current) return;
    const contentType = audioType(file);
    if (!contentType) return;

    const controller = new AbortController();
    activeRequest.current = controller;
    setError(null);
    let step: ActivePhase = "creating";
    try {
      if (!draft.current) {
        setPhase(step);
        const recording = await createRecording(file, contentType, controller.signal);
        draft.current = { recording, uploaded: false };
      }

      const current = draft.current;
      if (!current.uploaded) {
        step = "uploading";
        setPhase(step);
        setProgress(0);
        await putRecording(current.recording, file, {
          signal: controller.signal,
          onProgress: setProgress,
        });
        current.uploaded = true;
      }

      step = "submitting";
      setPhase(step);
      const recordingId = current.recording.recording_id;
      await startProcessing(recordingId, { analyze: true, signal: controller.signal });
      onUploaded(recordingId);
    } catch (caught) {
      if (controller.signal.aborted) return;
      if (caught instanceof ApiError) {
        if (caught.code === "upload_link_invalid" || caught.code === "upload_mismatch") {
          draft.current = null;
          setFile(null);
        } else if (caught.code === "upload_missing" && draft.current) {
          draft.current.uploaded = false;
        }
      }
      setError({ kind: "request", phase: step, cause: caught });
    } finally {
      activeRequest.current = null;
      if (!controller.signal.aborted) setPhase("idle");
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      aria-labelledby="upload-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <form onSubmit={submit} className={styles.form}>
        <header className={styles.header}>
          <div>
            <h2 id="upload-title">{copy.title}</h2>
            <p>{copy.description}</p>
          </div>
          <button type="button" className={styles.iconButton} disabled={busy} onClick={onClose} aria-label={copy.close}>
            <X size={19} />
          </button>
        </header>

        <input
          ref={fileInput}
          type="file"
          accept=".wav,.mp3,.m4a,audio/wav,audio/mpeg,audio/mp4"
          aria-label={copy.choose}
          hidden
          onChange={(event) => {
            selectFiles(event.target.files);
            event.target.value = "";
          }}
        />
        <button
          type="button"
          className={`${styles.dropzone}${dragging ? ` ${styles.dragging}` : ""}`}
          disabled={busy}
          onClick={() => fileInput.current?.click()}
          onDragOver={(event) => {
            event.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={(event) => {
            const nextTarget = event.relatedTarget;
            if (!(nextTarget instanceof Node) || !event.currentTarget.contains(nextTarget)) setDragging(false);
          }}
          onDrop={dropFile}
        >
          <span className={styles.fileIcon}>
            {file ? <FileAudio size={25} /> : <CloudUpload size={25} />}
          </span>
          <strong className={styles.filename}>{file?.name ?? copy.dropzone}</strong>
          <span className={styles.fileNote}>
            {file ? `${fileSize(file.size)} · ${copy.replace}` : copy.formats}
          </span>
        </button>

        {busy && (
          <div className={styles.live} aria-live="polite">
            <span>{copy.phase[phase]}</span>
            {phase === "uploading" && (
              <>
                <span>{progress}%</span>
                <progress aria-label={copy.progress} max={100} value={progress} />
              </>
            )}
          </div>
        )}
        {error && (
          <p className={styles.error} role="alert">
            {error.kind === "validation"
              ? copy.validationErrors[error.code]
              : formatApiError(error.cause, locale, copy.requestErrors[error.phase])}
          </p>
        )}

        <footer className={styles.actions}>
          <button type="button" className={styles.cancel} disabled={busy} onClick={onClose}>
            {copy.cancel}
          </button>
          <button type="submit" className={styles.submit} disabled={!file || busy}>
            {busy && <LoaderCircle className={styles.spinner} size={16} aria-hidden />}
            {busy ? copy.busy : copy.submit}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
