"use client";

import { AudioLines, CircleAlert, Clock3, FileText, Link2, LoaderCircle, Sparkles, Trash2 } from "lucide-react";
import type { ReactNode } from "react";

import type { AnalysisDetail, Job, StoredSegment } from "../lib/api";
import { formatTime } from "../lib/display";
import type { Locale } from "../lib/locale";
import { useLocale } from "./locale-provider";
import styles from "./meeting-panels.module.css";

type TranscriptPanelProps = {
  segments: StoredSegment[] | null;
  job: Job | null;
  selectedId: string | null;
  onSeek: (segment: StoredSegment) => void;
};

type ReviewPanelProps = {
  analysis: AnalysisDetail | null;
  transcriptReady: boolean;
  segments: StoredSegment[] | null;
  onEvidence: (segment: StoredSegment) => void;
  onRequestAnalysis: () => void;
  onDeleteAnalysis: () => void;
  requesting: boolean;
};

const COPY = {
  en: {
    transcript: "Transcript",
    transcriptCount: (speakers: number, segments: number) =>
      `${speakers} ${speakers === 1 ? "speaker" : "speakers"} · ${segments} ${segments === 1 ? "segment" : "segments"}`,
    seekSegment: (speaker: string, time: string) => `Seek to ${speaker} at ${time}`,
    transcriptionFailed: "Transcription failed",
    transcriptionError: "Check the recording and try again.",
    noSegments: "No speech segments",
    transcriptionProgress: {
      queued: "Waiting to transcribe",
      running: "Transcribing recording",
      succeeded: "Loading transcript",
    },
    awaitingUpload: "Waiting for upload",
    evidence: "Transcript evidence",
    jumpToEvidence: (speaker: string, time: string) => `Jump to evidence from ${speaker} at ${time}`,
    review: "Review report",
    deleteReport: "Delete report",
    summary: "Summary",
    topics: "Topics",
    decisions: "Decisions",
    actionItems: "Action items",
    owner: "Owner",
    due: "Due",
    risks: "Risks",
    businessTags: "Business tags",
    noFindings: "None recorded",
    decisionLabels: {
      proposed: "Proposed",
      confirmed: "Confirmed",
      rejected: "Rejected",
      unresolved: "Unresolved",
    },
    reviewFailed: "Review failed",
    reviewError: "Could not generate the review report.",
    reviewQueued: "Waiting to generate report",
    generatingReview: "Generating report",
    transcriptReady: "Transcript ready",
    generateReview: "Generate review report",
    awaitingTranscript: "Waiting for transcription",
  },
  zh: {
    transcript: "分角色转写",
    transcriptCount: (speakers: number, segments: number) => `${speakers} 位说话人 · ${segments} 个片段`,
    seekSegment: (speaker: string, time: string) => `定位 ${speaker} 在 ${time} 的发言`,
    transcriptionFailed: "转写失败",
    transcriptionError: "后台任务处理失败，请检查录音后重试。",
    noSegments: "暂无语音片段",
    transcriptionProgress: {
      queued: "等待转写",
      running: "正在转写录音",
      succeeded: "读取转写",
    },
    awaitingUpload: "等待录音上传",
    evidence: "原文证据",
    jumpToEvidence: (speaker: string, time: string) => `跳到 ${speaker} 在 ${time} 的原文证据`,
    review: "复盘报告",
    deleteReport: "删除报告",
    summary: "摘要",
    topics: "议题",
    decisions: "决策",
    actionItems: "待办",
    owner: "负责人",
    due: "期限",
    risks: "风险",
    businessTags: "业务标签",
    noFindings: "暂无记录",
    decisionLabels: {
      proposed: "提议",
      confirmed: "已确认",
      rejected: "已否决",
      unresolved: "待定",
    },
    reviewFailed: "复盘失败",
    reviewError: "分析任务处理失败。",
    reviewQueued: "等待复盘",
    generatingReview: "正在生成报告",
    transcriptReady: "转写已就绪",
    generateReview: "生成复盘报告",
    awaitingTranscript: "等待转写完成",
  },
};

const JOB_ERRORS: Record<string, Record<Locale, string>> = {
  analysis_invalid_report: {
    en: "The report failed structure or evidence validation.",
    zh: "报告未通过结构或证据校验。",
  },
  asr_audio_too_large: {
    en: "The file exceeds the transcription size limit.",
    zh: "录音大小超过转写限制。",
  },
  asr_audio_too_long: {
    en: "The recording exceeds the transcription duration limit.",
    zh: "录音时长超过转写限制。",
  },
  asr_invalid_audio: {
    en: "Could not decode the audio. Check the file and upload it again.",
    zh: "录音无法解码，请检查文件后重新上传。",
  },
  asr_unsupported_media_type: {
    en: "Upload a WAV, MP3, or M4A recording.",
    zh: "请上传 WAV、MP3 或 M4A 录音。",
  },
  deepseek_http_401: {
    en: "Could not authenticate with DeepSeek.",
    zh: "DeepSeek 凭据验证失败。",
  },
  deepseek_http_402: {
    en: "The DeepSeek account has insufficient funds.",
    zh: "DeepSeek 账户余额不足。",
  },
  deepseek_timeout: {
    en: "The DeepSeek request timed out.",
    zh: "DeepSeek 请求超时。",
  },
  worker_lease_expired: {
    en: "The background job timed out.",
    zh: "后台任务处理超时。",
  },
};

function PanelState({
  icon,
  title,
  description,
  children,
}: {
  icon: ReactNode;
  title: string;
  description?: string;
  children?: ReactNode;
}) {
  return (
    <div className={styles.state} role="status">
      <span className={styles.stateIcon} aria-hidden="true">{icon}</span>
      <p className={styles.stateTitle}>{title}</p>
      {description && <p className={styles.stateDescription}>{description}</p>}
      {children}
    </div>
  );
}

function SpeakerMark({ index, speaker }: { index: number; speaker: string }) {
  return <span className={styles.speakerMark} data-tone={index % 5}>{speaker}</span>;
}

export function TranscriptPanel({ segments, job, selectedId, onSeek }: TranscriptPanelProps) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const speakers = Array.from(new Set(segments?.map((segment) => segment.speaker)));

  return (
    <section className={styles.panel} id="transcript-panel" aria-labelledby="transcript-title">
      <header className={styles.panelHeader}>
        <span className={styles.headerIcon}><AudioLines size={19} aria-hidden="true" /></span>
        <div>
          <h2 id="transcript-title">{copy.transcript}</h2>
          {segments && segments.length > 0 && (
            <p>{copy.transcriptCount(speakers.length, segments.length)}</p>
          )}
        </div>
      </header>

      {segments && segments.length > 0 ? (
        <ol className={styles.segments}>
          {segments.map((segment) => {
            const active = selectedId === segment.id;
            return (
              <li
                key={segment.id}
                id={`segment-${segment.id}`}
                data-segment-id={segment.id}
                data-selected={active ? "true" : undefined}
                className={styles.segment}
                tabIndex={-1}
                aria-current={active ? "true" : undefined}
              >
                <div className={styles.segmentHeader}>
                  <SpeakerMark speaker={segment.speaker} index={speakers.indexOf(segment.speaker)} />
                  <button
                    type="button"
                    className={styles.timeButton}
                    onClick={() => onSeek(segment)}
                    aria-label={copy.seekSegment(segment.speaker, formatTime(segment.start))}
                  >
                    <Clock3 size={11} aria-hidden="true" />
                    {formatTime(segment.start)}<span className={styles.timeDivider}>–</span>{formatTime(segment.end)}
                  </button>
                </div>
                <p>{segment.text}</p>
              </li>
            );
          })}
        </ol>
      ) : job?.status === "failed" ? (
        <PanelState
          icon={<CircleAlert size={22} />}
          title={copy.transcriptionFailed}
          description={JOB_ERRORS[job.error_code ?? ""]?.[locale] ?? copy.transcriptionError}
        />
      ) : segments ? (
        <PanelState icon={<AudioLines size={22} />} title={copy.noSegments} />
      ) : job?.status === "running" || job?.status === "queued" || job?.status === "succeeded" ? (
        <PanelState
          icon={<LoaderCircle size={22} className={styles.spinner} />}
          title={copy.transcriptionProgress[job.status]}
        />
      ) : (
        <PanelState icon={<AudioLines size={22} />} title={copy.awaitingUpload} />
      )}
    </section>
  );
}

function EvidenceLinks({
  ids,
  segments,
  onEvidence,
}: {
  ids: string[];
  segments: Map<string, StoredSegment>;
  onEvidence: (segment: StoredSegment) => void;
}) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const linked = ids.flatMap((id) => {
    const segment = segments.get(id);
    return segment ? [segment] : [];
  });
  if (linked.length === 0) return null;

  return (
    <ul className={styles.evidence} aria-label={copy.evidence}>
      {linked.map((segment) => (
        <li key={segment.id}>
          <button
            type="button"
            className={styles.evidenceButton}
            data-evidence-id={segment.id}
            onClick={() => onEvidence(segment)}
            aria-label={copy.jumpToEvidence(segment.speaker, formatTime(segment.start))}
            title={`${segment.speaker} · ${formatTime(segment.start)}`}
          >
            <Link2 size={13} aria-hidden="true" />
            {formatTime(segment.start)}
          </button>
        </li>
      ))}
    </ul>
  );
}

function ReviewSection({ title, children }: { title: string; children?: ReactNode }) {
  const { locale } = useLocale();

  return (
    <section className={styles.reviewSection}>
      <h3>{title}</h3>
      {children ?? <p className={styles.noFindings}>{COPY[locale].noFindings}</p>}
    </section>
  );
}

export function ReviewPanel({
  analysis, transcriptReady, segments, onEvidence, onRequestAnalysis, onDeleteAnalysis, requesting,
}: ReviewPanelProps) {
  const { locale } = useLocale();
  const copy = COPY[locale];
  const report = analysis?.report;
  const result = report?.result;
  const status = analysis?.job.status;
  const segmentById = new Map(segments?.map((segment) => [segment.id, segment]));
  const evidence = (ids: string[]) => <EvidenceLinks ids={ids} segments={segmentById} onEvidence={onEvidence} />;

  return (
    <section className={styles.panel} id="review-panel" aria-labelledby="review-title">
      <header className={styles.panelHeader}>
        <span className={`${styles.headerIcon} ${styles.reviewIcon}`}><Sparkles size={19} aria-hidden="true" /></span>
        <div>
          <h2 id="review-title">{copy.review}</h2>
        </div>
        {analysis && (
          <button
            type="button"
            className={`button danger-outline ${styles.reportAction}`}
            disabled={requesting}
            onClick={onDeleteAnalysis}
          >
            <Trash2 size={15} aria-hidden="true" /> {copy.deleteReport}
          </button>
        )}
      </header>

      {result ? (
        <div className={styles.report}>
          <ReviewSection title={copy.summary}>
            {result.summary && (
              <div className={styles.summary}>
                <p>{result.summary.text}</p>
                {evidence(result.summary.evidence_segment_ids)}
              </div>
            )}
          </ReviewSection>

          <ReviewSection title={copy.topics}>
            {result.topics.length > 0 ? (
              <ul className={styles.findings}>
                {result.topics.map((topic, index) => (
                  <li key={`${topic.title}-${index}`}>
                    <h4>{topic.title}</h4>
                    <p>{topic.text}</p>
                    {evidence(topic.evidence_segment_ids)}
                  </li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>

          <ReviewSection title={copy.decisions}>
            {result.decisions.length > 0 ? (
              <ul className={styles.findings}>
                {result.decisions.map((decision, index) => (
                  <li key={`${decision.text}-${index}`}>
                    <span className={styles.decision} data-status={decision.status}>{copy.decisionLabels[decision.status] ?? decision.status}</span>
                    <p>{decision.text}</p>
                    {evidence(decision.evidence_segment_ids)}
                  </li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>

          <ReviewSection title={copy.actionItems}>
            {result.action_items.length > 0 ? (
              <ul className={styles.findings}>
                {result.action_items.map((item, index) => (
                  <li key={`${item.text}-${index}`}>
                    <p>{item.text}</p>
                    {item.owner_speaker_id || item.due_raw ? (
                      <p className={styles.itemMeta}>
                        {item.owner_speaker_id && <span>{copy.owner} {item.owner_speaker_id}</span>}
                        {item.due_raw && <span>{copy.due} {item.due_raw}</span>}
                      </p>
                    ) : null}
                    {evidence(item.evidence_segment_ids)}
                  </li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>

          <ReviewSection title={copy.risks}>
            {result.risks.length > 0 ? (
              <ul className={styles.findings}>
                {result.risks.map((risk, index) => (
                  <li key={`${risk.text}-${index}`}>
                    <p>{risk.text}</p>
                    {evidence(risk.evidence_segment_ids)}
                  </li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>

          <ReviewSection title={copy.businessTags}>
            {result.business_tags.length > 0 ? (
              <ul className={styles.tags}>
                {result.business_tags.map((tag, index) => (
                  <li key={`${tag.label}-${index}`}>
                    <span>{tag.label}</span>
                    {evidence(tag.evidence_segment_ids)}
                  </li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>
        </div>
      ) : status === "failed" ? (
        <PanelState
          icon={<CircleAlert size={22} />}
          title={copy.reviewFailed}
          description={JOB_ERRORS[analysis?.job.error_code ?? ""]?.[locale] ?? copy.reviewError}
        />
      ) : status === "queued" || status === "running" || requesting ? (
        <PanelState
          icon={<LoaderCircle size={22} className={styles.spinner} />}
          title={status === "queued" ? copy.reviewQueued : copy.generatingReview}
        />
      ) : transcriptReady ? (
        <PanelState icon={<FileText size={22} />} title={copy.transcriptReady}>
          <button type="button" className={styles.requestButton} onClick={onRequestAnalysis}>{copy.generateReview}</button>
        </PanelState>
      ) : (
        <PanelState icon={<FileText size={22} />} title={copy.awaitingTranscript} />
      )}
    </section>
  );
}
