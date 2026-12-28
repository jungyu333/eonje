import type { Metadata } from "next";
import { SearchX } from "lucide-react";
import Link from "next/link";

import { BlockedScreen } from "@/components/state/BlockedScreen";
import { BLOCKED_ACTION } from "@/components/ui/button";

export const metadata: Metadata = { title: "찾는 화면이 없어요" };

/** 없는 주소. 아직 만들지 않은 화면의 주소(`/explore/...`, `/about`)도 이것이다 (web-design.md 4장). */
export default function NotFound() {
  return (
    <BlockedScreen
      icon={SearchX}
      title="찾는 화면이 없어요"
      description="주소가 바뀌었거나 잘못 들어왔을 수 있어요."
    >
      <Link href="/" className={BLOCKED_ACTION}>
        충전소 찾기
      </Link>
    </BlockedScreen>
  );
}
