"use client";

import { Trash2 } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { formatApiError } from "../lib/api";
import styles from "./delete-dialog.module.css";
import { useLocale } from "./locale-provider";

const COPY = {
  en: {
    cancel: "Cancel",
    deleting: "Deleting…",
    recording: {
      heading: "Delete recording",
      description: (title: string) => (
        <>Permanently delete the audio, transcript, review report, and processing jobs for <strong>{title}</strong>.</>
      ),
      confirm: "Confirm delete recording",
      failed: "Could not delete the recording. Check your connection and try again.",
    },
    report: {
      heading: "Delete report",
      description: (title: string) => (
        <>Permanently delete the review report and its processing job for <strong>{title}</strong>.</>
      ),
      confirm: "Confirm delete report",
      failed: "Could not delete the report. Check your connection and try again.",
    },
  },
  zh: {
    cancel: "取消",
    deleting: "正在删除…",
    recording: {
      heading: "删除录音",
      description: (title: string) => (
        <>将永久删除「<strong>{title}</strong>」的原音、转写、复盘报告及相关任务。</>
      ),
      confirm: "确认删除录音",
      failed: "删除录音失败，请检查网络连接后重试。",
    },
    report: {
      heading: "删除报告",
      description: (title: string) => (
        <>将永久删除「<strong>{title}</strong>」的复盘报告和生成任务。</>
      ),
      confirm: "确认删除报告",
      failed: "删除报告失败，请检查网络连接后重试。",
    },
  },
};

export function DeleteDialog({ target, title, onClose, onConfirm }: {
  target: "recording" | "report";
  title: string;
  onClose: () => void;
  onConfirm: (signal: AbortSignal) => Promise<void>;
}) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const action = copy[target];
  const dialog = useRef<HTMLDialogElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const request = useRef<AbortController | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ cause: unknown } | null>(null);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    cancelButton.current?.focus();
    return () => {
      request.current?.abort();
      element?.close();
    };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setError(null);
    setBusy(true);
    try {
      await onConfirm(controller.signal);
      if (!controller.signal.aborted) onClose();
    } catch (cause) {
      if (!controller.signal.aborted) setError({ cause });
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-labelledby={headingId}
      aria-describedby={descriptionId}
      onCancel={(event) => {
        event.preventDefault();
        if (!request.current) onClose();
      }}
    >
      <form onSubmit={submit} aria-busy={busy}>
        <div className={styles.heading}>
          <span className={styles.icon}><Trash2 size={20} aria-hidden="true" /></span>
          <h2 id={headingId}>{action.heading}</h2>
        </div>
        <p className={styles.description} id={descriptionId}>
          {action.description(title)}
        </p>
        {error && <p className={styles.error} role="alert">{formatApiError(error.cause, locale, action.failed)}</p>}
        <div className={styles.actions}>
          <button ref={cancelButton} type="button" className="button secondary" disabled={busy} onClick={onClose}>
            {copy.cancel}
          </button>
          <button type="submit" className={`button ${styles.confirm}`} disabled={busy}>
            {busy ? copy.deleting : action.confirm}
          </button>
        </div>
      </form>
    </dialog>
  );
}
