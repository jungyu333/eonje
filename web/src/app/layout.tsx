import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import { Header } from "@/components/shell/Header";
import { TabBar } from "@/components/shell/TabBar";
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
  // 화면마다 제 이름을 주면 "내 충전소 | 언제충전"이 된다
  title: { default: "언제충전", template: "%s | 언제충전" },
  description: "전기차 충전소가 언제 비는지 요일과 시간대별로 보여 줍니다.",
};

// 홈 막대가 있는 휴대폰에서 화면 끝까지 쓴다. 아래 탭이 그 자리를 비운다 (TabBar의 safe-area-inset-bottom)
export const viewport: Viewport = { viewportFit: "cover" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // 그리기 전의 스크립트가 data-theme을 붙이므로 서버의 HTML과 달라진다. 그 차이를 React가 받아들이게 한다
    <html lang="ko" className={suit.variable} suppressHydrationWarning>
      <head>
        {/* 고른 값(밝게·어둡게)을 첫 그림 전에 건다. 늦으면 밝은 화면이 잠깐 보인다 */}
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <Header />
        {/* 좁은 화면에서는 아래 탭의 높이만큼 더 비운다: 마지막 줄이 탭에 가리지 않는다 */}
        <main className="mx-auto max-w-content px-4 pt-4 pb-[calc(var(--size-tabbar)+var(--space-6)+env(safe-area-inset-bottom))] md:px-5 md:pt-6 md:pb-7">
          {children}
        </main>
        <TabBar />
      </body>
    </html>
  );
}
