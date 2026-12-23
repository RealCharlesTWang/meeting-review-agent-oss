"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { htmlLanguage, LOCALE_COOKIE, siteCopy, type Locale } from "../lib/locale";

type LocaleState = { locale: Locale; setLocale: (locale: Locale) => void };

const LocaleContext = createContext<LocaleState | null>(null);
const ONE_YEAR_SECONDS = 60 * 60 * 24 * 365;

export function LocaleProvider({
  initialLocale,
  children,
}: {
  initialLocale: Locale;
  children: ReactNode;
}) {
  const [locale, updateLocale] = useState(initialLocale);

  function setLocale(nextLocale: Locale) {
    const secure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${LOCALE_COOKIE}=${nextLocale}; Path=/; Max-Age=${ONE_YEAR_SECONDS}; SameSite=Lax${secure}`;
    updateLocale(nextLocale);
  }

  useEffect(() => {
    document.documentElement.lang = htmlLanguage(locale);
    document.title = siteCopy[locale].title;
  }, [locale]);

  return (
    <LocaleContext.Provider value={{ locale, setLocale }}>
      {children}
    </LocaleContext.Provider>
  );
}

export function useLocale(): LocaleState {
  const state = useContext(LocaleContext);
  if (!state) throw new Error("useLocale requires a LocaleProvider");
  return state;
}
