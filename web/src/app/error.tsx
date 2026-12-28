"use client";

import { CloudOff, RotateCw } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";

import { BlockedScreen } from "@/components/state/BlockedScreen";
import { BLOCKED_ACTION, BLOCKED_ACTION_QUIET } from "@/components/ui/button";
import { ICON_SMALL } from "@/components/ui/icon";

/**
 * 화면을 그리다 던져진 오류를 받는다 (서버가 답하지 못했다, 연결이 끊겼다).
 * 사과하지 않고 무슨 일인지와 나가는 길만 말한다 (web-design.md 8장). 틀(헤더, 탭)은 남는다.
 * 오류의 글은 보여 주지 않는다: 서버에서 온 오류는 Next가 글을 지우고 식별자(digest)만 남긴다.
 */
export default function ErrorScreen({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    // 브라우저의 콘솔에 남긴다. 서버 쪽의 까닭은 서버의 로그에 있다
    console.error(error);
  }, [error]);

  return (
    <BlockedScreen
      icon={CloudOff}
      title="불러오지 못했어요"
      description="잠시 뒤에 다시 해 보세요."
    >
      {/* 이 화면의 내용을 서버에서 다시 받아 그린다 */}
      <button type="button" onClick={() => retry()} className={BLOCKED_ACTION}>
        <RotateCw aria-hidden className={ICON_SMALL} />
        다시 불러오기
      </button>
      {/* 다시 불러도 안 될 때 나갈 곳 */}
      <Link href="/" className={BLOCKED_ACTION_QUIET}>
        충전소 찾기
      </Link>
    </BlockedScreen>
  );
}
