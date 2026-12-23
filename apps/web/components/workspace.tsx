"use client";

import {
  AudioLines,
  Check,
  ChevronRight,
  CircleAlert,
  CloudUpload,
  FileAudio,
  Menu,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  deleteAnalysis,
  deleteRecording,
  formatApiError,
  getAnalysis,
  getAudioUrl,
  getRecording,
  getRecordings,
  getTranscript,
  requestAnalysis,
  type AnalysisDetail,
  type Job,
  type RecordingDetail,
  type RecordingSummary,
  type StoredSegment,
} from "../lib/api";
import { formatRecordingDate, formatSize, recordingTitle } from "../lib/display";
import { AudioPlayer, type AudioControls } from "./audio-player";
import { DeleteDialog } from "./delete-dialog";
import { useLocale } from "./locale-provider";
import { ReviewPanel, TranscriptPanel } from "./meeting-panels";
import { UploadDialog } from "./upload-dialog";
import { type WorkspaceCopy, workspaceCopy } from "./workspace-copy";

type Snapshot = {
  recording: RecordingDetail;
  segments: StoredSegment[] | null;
  analysis: AnalysisDetail | null;
};

const statusTone = { succeeded: "success", failed: "danger", running: "active", queued: "active" };

function statusText(job: Job | null, analysis: AnalysisDetail | null, copy: WorkspaceCopy) {
  if (analysis) {
    const { status } = analysis.job;
    return { text: copy.analysisStatus[status], tone: statusTone[status] };
  }
  if (job) return { text: copy.transcriptionStatus[job.status], tone: statusTone[job.status] };
  return { text: copy.historyStatus.idle, tone: "idle" };
}

export function WorkspaceLoading({ detail = false }: { detail?: boolean }) {
  const { locale } = useLocale();
  const copy = workspaceCopy[locale];
  return <p className="initial-loading" role="status">{detail ? copy.loadingRecording : copy.loadingRecordings}</p>;
}

function QueueProgress({ snapshot, copy }: { snapshot: Snapshot; copy: WorkspaceCopy }) {
  const transcription = snapshot.recording.job;
  const analysis = snapshot.analysis?.job;
  const steps = [
    { id: "upload", status: transcription ? "succeeded" : undefined, icon: CloudUpload },
    { id: "transcription", status: transcription?.status, icon: AudioLines },
    { id: "analysis", status: analysis?.status, icon: Sparkles },
  ] as const;
  return (
    <ol className="pipeline" aria-label={copy.processingProgress}>
      {steps.map(({ id, status, icon: Icon }) => (
        <li key={id} className="pipeline-step" data-status={status ?? "idle"}>
          <span className="pipeline-icon">
            {status === "succeeded" ? <Check size={13} strokeWidth={2.5} /> : <Icon size={13} />}
          </span>
          <strong>{copy.pipeline[id]}</strong>
          <span className="pipeline-state">{copy.pipelineStatus[status ?? "idle"]}</span>
        </li>
      ))}
    </ol>
  );
}

function Placeholder({ title, message, action }: {
  title: string;
  message?: string;
  action?: React.ReactNode;
}) {
  return (
    <section className="placeholder">
      <span className="placeholder-icon"><AudioLines size={28} /></span>
      <h1>{title}</h1>
      {message && <p>{message}</p>}
      {action}
    </section>
  );
}

function RecordingWorkspace({ recordingId, onRecordingDeleted }: {
  recordingId: string;
  onRecordingDeleted: (recordingId: string, cleanupPending: boolean) => void;
}) {
  const { locale } = useLocale();
  const copy = workspaceCopy[locale];
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loadError, setLoadError] = useState<{ cause: unknown } | null>(null);
  const [analysisError, setAnalysisError] = useState<{ cause: unknown } | null>(null);
  const [reportDeleted, setReportDeleted] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<"recording" | "report" | null>(null);
  const [requestingAnalysis, setRequestingAnalysis] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [jump, setJump] = useState<{ id: string } | null>(null);
  const [mobileView, setMobileView] = useState<"transcript" | "review">("transcript");
  const player = useRef<AudioControls>(null);
  const detailRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    detailRequest.current = controller;
    let timer: ReturnType<typeof setTimeout>;
    let segments: StoredSegment[] | null = null;
    let report: AnalysisDetail | null = null;

    async function poll() {
      try {
        const recording = await getRecording(recordingId, controller.signal);
        if (recording.job?.status === "succeeded") {
          const [transcript, analysis] = await Promise.all([
            segments === null ? getTranscript(recordingId, controller.signal) : null,
            report?.job.status === "succeeded" ? report : getAnalysis(recordingId, controller.signal),
          ]);
          if (transcript) segments = transcript.segments;
          report = analysis;
        }
        if (controller.signal.aborted) return;
        setSnapshot({ recording, segments, analysis: report });
        setLoadError(null);
        const asrStatus = recording.job?.status;
        const analysisStatus = report?.job.status;
        if (
          !asrStatus ||
          asrStatus === "queued" ||
          asrStatus === "running" ||
          analysisStatus === "queued" ||
          analysisStatus === "running"
        ) {
          timer = setTimeout(poll, 1100);
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.code === "recording_not_found") setSnapshot(null);
        setLoadError({ cause: error });
      }
    }

    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [recordingId, refresh]);

  useEffect(() => {
    if (!jump) return;
    const frame = requestAnimationFrame(() => {
      const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth";
      const segment = document.getElementById(`segment-${jump.id}`);
      segment?.focus({ preventScroll: true });
      segment?.scrollIntoView({ block: "nearest", behavior });
    });
    return () => cancelAnimationFrame(frame);
  }, [jump]);

  function jumpTo(segment: StoredSegment) {
    setMobileView("transcript");
    setJump({ id: segment.id });
    player.current?.seek(segment.start);
  }

  async function generateReview() {
    setRequestingAnalysis(true);
    setAnalysisError(null);
    setReportDeleted(false);
    try {
      await requestAnalysis(recordingId);
      setRefresh((value) => value + 1);
    } catch (error) {
      setAnalysisError({ cause: error });
    } finally {
      setRequestingAnalysis(false);
    }
  }

  async function confirmDeletion(signal: AbortSignal) {
    if (deleteTarget === "recording") {
      const result = await deleteRecording(recordingId, signal);
      if (signal.aborted) return;
      detailRequest.current?.abort();
      setSnapshot(null);
      onRecordingDeleted(recordingId, result === "cleanup_pending");
    } else if (deleteTarget === "report") {
      await deleteAnalysis(recordingId, signal);
      if (signal.aborted) return;
      detailRequest.current?.abort();
      setSnapshot((current) => current && { ...current, analysis: null });
      setAnalysisError(null);
      setReportDeleted(true);
      setRefresh((value) => value + 1);
    }
  }

  if (!snapshot) {
    return loadError ? (
      <Placeholder
        title={copy.recordingUnavailable}
        message={formatApiError(loadError.cause, locale)}
        action={
          <button type="button" className="button secondary" onClick={() => setRefresh((value) => value + 1)}>
            <RefreshCw size={15} /> {copy.reload}
          </button>
        }
      />
    ) : <WorkspaceLoading detail />;
  }

  const { recording, segments, analysis } = snapshot;
  const currentStatus = statusText(recording.job, analysis, copy);
  const speakerCount = segments ? new Set(segments.map((segment) => segment.speaker)).size : null;
  const extension = recording.filename.split(".").at(-1)?.toUpperCase();
  const error = analysisError ?? loadError;

  return (
    <>
      <article className="recording-card">
        <div className="recording-heading">
          <span className="recording-icon"><AudioLines size={28} strokeWidth={1.8} /></span>
          <div className="recording-heading-copy">
            <h1 title={recording.filename}>{recordingTitle(recording.filename)}</h1>
            <p className="recording-meta">
              <span>{formatRecordingDate(recording.created_at, locale)}</span>
              <span>{extension} · {formatSize(recording.size_bytes)}</span>
              {speakerCount !== null && <span>{copy.speakerCount(speakerCount)}</span>}
            </p>
          </div>
          <div className="recording-actions">
            <span className="recording-status" data-tone={currentStatus.tone} role="status">
              <span className="status-dot" />
              {currentStatus.text}
            </span>
            <button
              className="icon-button refresh-button"
              type="button"
              aria-label={copy.refreshRecording}
              title={copy.refreshRecording}
              onClick={() => setRefresh((value) => value + 1)}
            >
              <RefreshCw size={16} />
            </button>
            <button type="button" className="button danger-outline" onClick={() => setDeleteTarget("recording")}>
              <Trash2 size={15} aria-hidden="true" /> {copy.deleteRecording}
            </button>
          </div>
        </div>
        <QueueProgress snapshot={snapshot} copy={copy} />
        {recording.job && <AudioPlayer ref={player} source={getAudioUrl(recordingId)} />}
      </article>

      {error && (
        <div className="inline-error" role="alert">
          <CircleAlert size={17} />
          <span>{formatApiError(error.cause, locale)}</span>
          {loadError && (
            <button type="button" className="text-button" onClick={() => setRefresh((value) => value + 1)}>
              {copy.retry}
            </button>
          )}
        </div>
      )}

      {reportDeleted && <p className="inline-notice" role="status">{copy.reportDeleted}</p>}

      <nav className="mobile-panel-switch" aria-label={copy.recordingContent}>
        <button
          type="button"
          aria-pressed={mobileView === "transcript"}
          onClick={() => setMobileView("transcript")}
        >
          <AudioLines size={16} /> {copy.transcript}
        </button>
        <button
          type="button"
          aria-pressed={mobileView === "review"}
          onClick={() => setMobileView("review")}
        >
          <Sparkles size={16} /> {copy.reviewReport}
        </button>
      </nav>

      <div className="panel-grid" data-view={mobileView}>
        <div className="transcript-column">
          <TranscriptPanel
            segments={segments}
            job={recording.job}
            selectedId={jump?.id ?? null}
            onSeek={jumpTo}
          />
        </div>
        <div className="review-column">
          <ReviewPanel
            analysis={analysis}
            transcriptReady={recording.job?.status === "succeeded"}
            segments={segments}
            onEvidence={jumpTo}
            onRequestAnalysis={generateReview}
            onDeleteAnalysis={() => setDeleteTarget("report")}
            requesting={requestingAnalysis}
          />
        </div>
      </div>
      {deleteTarget && (
        <DeleteDialog
          target={deleteTarget}
          title={recordingTitle(recording.filename)}
          onClose={() => setDeleteTarget(null)}
          onConfirm={confirmDeletion}
        />
      )}
    </>
  );
}

export function Workspace() {
  const { locale, setLocale } = useLocale();
  const copy = workspaceCopy[locale];
  const router = useRouter();
  const params = useSearchParams();
  const [recordings, setRecordings] = useState<RecordingSummary[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<{ cause: unknown } | null>(null);
  const [search, setSearch] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [deleteNotice, setDeleteNotice] = useState<"recordingCleanupPending" | "recordingDeleted" | null>(null);
  const historyRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    historyRequest.current = controller;
    let timer: ReturnType<typeof setTimeout>;

    async function updateHistory() {
      try {
        const history = await getRecordings(controller.signal);
        if (controller.signal.aborted) return;
        setRecordings(history);
        setLoadError(null);
      } catch (error) {
        if (!controller.signal.aborted) setLoadError({ cause: error });
      } finally {
        if (!controller.signal.aborted) {
          setLoaded(true);
          timer = setTimeout(updateHistory, 3500);
        }
      }
    }

    void updateHistory();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [refresh]);

  const selected = params.get("recording") || recordings[0]?.id || null;
  const matches = recordings.filter((item) => item.filename.toLowerCase().includes(search.trim().toLowerCase()));

  useEffect(() => {
    if (!historyOpen) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setHistoryOpen(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [historyOpen]);

  function selectRecording(id: string) {
    router.push(`/?recording=${encodeURIComponent(id)}`, { scroll: false });
    setHistoryOpen(false);
    setDeleteNotice(null);
    window.scrollTo({ top: 0 });
  }

  function completeRecordingDeletion(id: string, cleanupPending: boolean) {
    historyRequest.current?.abort();
    setRecordings((current) => current.filter((item) => item.id !== id));
    setRefresh((value) => value + 1);
    setDeleteNotice(cleanupPending ? "recordingCleanupPending" : "recordingDeleted");
    router.replace("/", { scroll: false });
    window.scrollTo({ top: 0 });
  }

  function openUpload() {
    setHistoryOpen(false);
    setUploadOpen(true);
  }

  return (
    <div className="workspace">
      {historyOpen && (
        <button
          className="sidebar-backdrop"
          type="button"
          aria-label={copy.closeHistory}
          onClick={() => setHistoryOpen(false)}
        />
      )}
      <aside className="sidebar" data-open={historyOpen} aria-label={copy.history}>
        <div className="sidebar-brand">
          <span className="brand-icon"><AudioLines size={22} strokeWidth={2.1} /></span>
          <span>{copy.brand}</span>
          <button
            type="button"
            className="icon-button sidebar-close"
            aria-label={copy.closeHistory}
            onClick={() => setHistoryOpen(false)}
          >
            <X size={20} />
          </button>
        </div>
        <div className="sidebar-tools">
          <div className="sidebar-heading">
            <h2>{copy.history}</h2>
            {loaded && !loadError && <span>{recordings.length}</span>}
          </div>
          <label className="history-search">
            <Search size={16} aria-hidden="true" />
            <input
              type="search"
              aria-label={copy.searchRecordings}
              placeholder={copy.searchRecordings}
              value={search}
              onChange={(event) => setSearch(event.currentTarget.value)}
            />
          </label>
        </div>
        <nav className="history-list" aria-label={copy.historyList}>
          {matches.map((item) => (
            <button
              type="button"
              key={item.id}
              className="history-entry"
              aria-current={item.id === selected ? "page" : undefined}
              onClick={() => selectRecording(item.id)}
            >
              <span className="history-icon"><FileAudio size={17} /></span>
              <span className="history-content">
                <strong title={item.filename}>{recordingTitle(item.filename)}</strong>
                <small>{item.filename.split(".").at(-1)?.toUpperCase()} · {formatRecordingDate(item.created_at, locale)}</small>
              </span>
              <span
                className="history-dot"
                data-status={item.job_status ?? "idle"}
                title={copy.historyStatus[item.job_status ?? "idle"]}
              />
            </button>
          ))}
          {loadError && <p className="history-hint" role="status">{copy.historyUnavailable}</p>}
          {!loadError && loaded && matches.length === 0 && (
            <p className="history-hint">{search ? copy.noMatches : copy.noRecordings}</p>
          )}
        </nav>
      </aside>

      <div className="workspace-main">
        <header className="topbar">
          <div className="topbar-path">
            <button
              type="button"
              className="icon-button mobile-menu"
              aria-label={copy.openHistory}
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen(true)}
            >
              <Menu size={21} />
            </button>
            <span>{copy.workspace}</span><ChevronRight size={15} aria-hidden="true" /><strong>{copy.recordingDetails}</strong>
          </div>
          <div className="topbar-actions">
            <div className="language-switch" role="group" aria-label={copy.language}>
              <button type="button" lang="en" aria-label="English" aria-pressed={locale === "en"} onClick={() => setLocale("en")}>
                EN
              </button>
              <button type="button" lang="zh" aria-label="中文" aria-pressed={locale === "zh"} onClick={() => setLocale("zh")}>
                中文
              </button>
            </div>
            <button type="button" className="button primary" onClick={openUpload}>
              <CloudUpload size={17} /> {copy.uploadRecording}
            </button>
          </div>
        </header>
        <main className="workspace-body">
          {deleteNotice && <p className="inline-notice" role="status">{copy[deleteNotice]}</p>}
          {selected ? (
            <RecordingWorkspace
              key={selected}
              recordingId={selected}
              onRecordingDeleted={completeRecordingDeletion}
            />
          ) : loaded && loadError ? (
            <Placeholder
              title={copy.recordingListUnavailable}
              message={formatApiError(loadError.cause, locale)}
              action={
                <button type="button" className="button secondary" onClick={() => setRefresh((value) => value + 1)}>
                  <RefreshCw size={15} /> {copy.reload}
                </button>
              }
            />
          ) : loaded ? (
            <Placeholder
              title={copy.firstRecording}
              message={copy.supportedFormats}
              action={
                <button type="button" className="button primary" onClick={openUpload}>
                  <CloudUpload size={17} /> {copy.uploadRecording}
                </button>
              }
            />
          ) : <WorkspaceLoading />}
        </main>
      </div>

      {uploadOpen && (
        <UploadDialog
          onClose={() => setUploadOpen(false)}
          onUploaded={(id) => {
            setUploadOpen(false);
            setRefresh((value) => value + 1);
            selectRecording(id);
          }}
        />
      )}
    </div>
  );
}
