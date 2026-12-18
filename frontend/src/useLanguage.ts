import { useState } from "react";

export function useLanguage() {
  const [lang, setLang] = useState(() => localStorage.getItem("briefit_language") || "en");
  return [lang, (value: string) => {
    localStorage.setItem("briefit_language", value);
    setLang(value);
  }] as const;
}
