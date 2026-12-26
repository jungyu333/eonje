/**
 * 밝게·어둡게 (design.md 9장 "화면의 기초", web-design.md 5장).
 *
 * 고른 값은 브라우저에만 남는다 (localStorage). 서버는 그 값을 모른다: 공개 화면은 누구에게나 같은 HTML이다.
 * 값이 없으면 기기 설정을 따른다. 그 일은 CSS가 한다 (tokens.css의 prefers-color-scheme):
 * 스크립트가 돌지 않아도, 화면을 연 채로 기기 설정을 바꿔도 따라간다.
 */

/** 고른 값을 남기는 자리의 이름. 바꾸면 이미 고른 사람의 값이 사라진다. */
export const THEME_STORAGE_KEY = "eonje-theme";

/** <html>에 붙는 속성. tokens.css의 선택자와 같아야 한다. */
export const THEME_ATTRIBUTE = "data-theme";

/** 고를 수 있는 값. system은 기기 설정을 따른다는 뜻이고 저장하지 않는다 (값이 없는 것과 같다). */
export const THEME_CHOICES = ["system", "light", "dark"] as const;
export type ThemeChoice = (typeof THEME_CHOICES)[number];

/** 저장된 글자를 고른 값으로 읽는다. 없거나 모르는 값이면 기기 설정을 따른다. */
export function parseThemeChoice(stored: string | null): ThemeChoice {
  return stored === "light" || stored === "dark" ? stored : "system";
}

/**
 * 화면을 그리기 전에 도는 스크립트. <head>에 그대로 넣는다 (layout.tsx).
 *
 * 저장된 값이 light나 dark일 때만 속성을 붙인다. 번들보다 먼저 돌아야 해서 import 없이 혼자 도는 글자다:
 * parseThemeChoice와 같은 규칙을 한 번 더 적었고, 둘이 같은지는 테스트가 본다.
 * localStorage를 막은 브라우저에서는 던지므로 try로 감싼다 (기기 설정을 따르게 된다).
 */
export const THEME_SCRIPT = `(function(){try{var t=localStorage.getItem(${JSON.stringify(THEME_STORAGE_KEY)});if(t==="light"||t==="dark")document.documentElement.setAttribute(${JSON.stringify(THEME_ATTRIBUTE)},t)}catch(e){}})()`;
