export type Locale = "en" | "zh";

export const LOCALE_COOKIE = "meeting-review-locale";

export const siteCopy = {
  en: {
    title: "Meeting Review",
    description: "Upload recordings and explore speaker-labeled transcripts and evidence-linked reviews.",
  },
  zh: {
    title: "会议复盘",
    description: "上传录音，查看分角色转写和有原文依据的复盘报告。",
  },
};

export function resolveLocale(value: string | undefined): Locale {
  return value === "zh" ? "zh" : "en";
}

export function htmlLanguage(locale: Locale): "en" | "zh-CN" {
  return locale === "zh" ? "zh-CN" : "en";
}
