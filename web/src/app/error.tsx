"use client";

import { CloudOff, RotateCw } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";

import { BlockedScreen } from "@/components/state/BlockedScreen";
import { BLOCKED_ACTION, BLOCKED_ACTION_QUIET } from "@/components/ui/button";
import { ICON_SMALL } from "@/components/ui/icon";

/**
 * 화면을 그리다 던져진 오류를 받는다 (서버가 답하지 못했다, 연결이 끊겼다).
 * 사과하지 않고 무슨 일인지와 나가는 길만 말한다 (web-design.md 8장). 틀(헤더, 탭)은 남는다.
 * 오류의 글은 보여 주지 않는다: 서버에서 온 오류는 Next가 글을 지우고 식별자(digest)만 남긴다.
 */
export default function ErrorScreen({
  error,
  retry,
  reset,
}: {
  error: unknown;
  /** 이 화면의 내용을 서버에서 다시 받는다. */
  retry: () => void;
  /** 다시 받지 않고 오류만 지운다. */
  reset: () => void;
}) {
  // Next는 주소의 길(pathname)이 바뀔 때만 오류를 지운다. 찾기 화면은 조건이 쿼리에 있어서
  // `/?q=강남`의 오류에서 `/`로 가면 길이 같다: 주소만 바뀌고 이 화면이 그대로 남았다 (리뷰에서
  // 나왔다. 헤더의 로고와 "찾기"도 그랬다). 쿼리가 처음과 달라지면 오류를 지워 새로 받은 화면을
  // 그리게 한다. 새 화면도 실패하면 이 화면이 다시 그려진다
  const query = useSearchParams().toString();
  const shownAt = useRef(query);
  // 조건 없는 찾기(`/`)에서 난 오류에는 "충전소 찾기"를 그리지 않는다: 이미 그 주소라 눌러도 길도
  // 쿼리도 같고, 아무 일도 일어나지 않는다. 나가는 길은 "다시 불러오기" 하나다
  const atFind = usePathname() === "/" && query === "";
  useEffect(() => {
    if (query !== shownAt.current) {
      reset();
    }
  }, [query, reset]);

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
      {!atFind && (
        <Link href="/" className={BLOCKED_ACTION_QUIET}>
          충전소 찾기
        </Link>
      )}
    </BlockedScreen>
  );
}
