import { MapPinOff } from "lucide-react";
import Link from "next/link";

import { ForgetStation } from "@/components/station/ForgetStation";
import { BlockedScreen } from "@/components/state/BlockedScreen";
import { BLOCKED_ACTION } from "@/components/ui/button";

/**
 * 없는 충전소 (web-design.md 4장 "막힌 곳과 나가는 길"). 없어졌는지 주소가 틀렸는지는 모른다:
 * API가 가르지 않는다. 서빙하지 않는 지역의 충전소도 이것이다. 응답은 `404`다.
 */
export default function StationNotFound() {
  return (
    <>
      <ForgetStation />
      <BlockedScreen
        icon={MapPinOff}
        title="이 충전소를 찾을 수 없어요"
        description="없어졌거나 주소가 바뀌었을 수 있어요."
      >
        <Link href="/" className={BLOCKED_ACTION}>
          충전소 찾기
        </Link>
      </BlockedScreen>
    </>
  );
}
