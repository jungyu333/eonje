import type { Metadata } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import { THEME_SCRIPT } from "@/theme/theme";

import "./globals.css";

// 글꼴 파일은 저장소에 있다 (src/fonts/). 굵기가 한 파일에 다 들어 있다 (variable font)
const suit = localFont({
  src: "../fonts/SUIT-Variable.woff2",
  // tokens.css의 --font-main이 이 변수를 읽는다
  variable: "--font-suit",
  weight: "100 900",
  display: "swap",
});

export const metadata: Metadata = {
  title: "언제충전",
  description: "전기차 충전소가 언제 비는지 요일과 시간대별로 보여 줍니다.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // 그리기 전의 스크립트가 data-theme을 붙이므로 서버의 HTML과 달라진다. 그 차이를 React가 받아들이게 한다
    <html lang="ko" className={suit.variable} suppressHydrationWarning>
      <head>
        {/* 고른 값(밝게·어둡게)을 첫 그림 전에 건다. 늦으면 밝은 화면이 잠깐 보인다 */}
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
