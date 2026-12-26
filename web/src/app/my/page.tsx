import type { Metadata } from "next";

export const metadata: Metadata = { title: "내 충전소" };

/** 내 충전소 (`/my`). 최근 본 충전소가 여기에 들어온다. 지금은 메뉴가 갈 자리만 있다. */
export default function MyPage() {
  return (
    <>
      <h1 className="text-title font-heavy">내 충전소</h1>
      <p className="mt-2 text-secondary">준비 중입니다.</p>
    </>
  );
}
