import type { Metadata } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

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
    <html lang="ko" className={suit.variable}>
      <body>{children}</body>
    </html>
  );
}
