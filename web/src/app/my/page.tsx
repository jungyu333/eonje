import type { Metadata } from "next";

import { MyRecents } from "@/components/my/MyRecents";
import { ThemeSwitch } from "@/components/my/ThemeSwitch";

export const metadata: Metadata = { title: "내 충전소" };

/**
 * 내 충전소 (`/my`. web-design.md 4장 "와이어프레임"): 화면 이름의 오른쪽에 화면 바꾸기, 그 아래 최근 본 충전소.
 * 서버가 아는 것이 없는 화면이다: 기록과 고른 밝기는 브라우저에만 있다. 로그인 없이 열린다.
 * 출처는 여기에 없다: 자료를 보여 주는 상세의 맨 아래와 ⓘ 안에 있다.
 */
export default function MyPage() {
  return (
    <>
      <div className="mb-4 flex items-center justify-between gap-3">
        <h1 className="text-title font-heavy">내 충전소</h1>
        <ThemeSwitch />
      </div>
      <MyRecents />
    </>
  );
}
