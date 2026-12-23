import type { Locale } from "./locale";

const dateOptions = {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
} satisfies Intl.DateTimeFormatOptions;

const recordingDate = {
  en: new Intl.DateTimeFormat("en-US", dateOptions),
  zh: new Intl.DateTimeFormat("zh-CN", dateOptions),
};

export function formatRecordingDate(value: string, locale: Locale): string {
  return recordingDate[locale].format(new Date(value));
}

export function recordingTitle(filename: string): string {
  return filename.replace(/\.(wav|mp3|m4a)$/i, "") || filename;
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

export function formatTime(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60).toString().padStart(2, "0");
  const remainder = (whole % 60).toString().padStart(2, "0");
  return hours ? `${hours}:${minutes}:${remainder}` : `${minutes}:${remainder}`;
}
