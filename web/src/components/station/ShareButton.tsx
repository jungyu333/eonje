"use client";

import { Share2 } from "lucide-react";
import { useEffect, useState } from "react";

/** 짧은 알림이 떠 있는 시간. */
export const TOAST_MS = 2000;

/**
 * 공유 (상세의 맨 윗줄 오른쪽. 아이콘만 있고 이름은 읽어 주는 프로그램이 읽는다. web-design.md 4장 "막힌 곳과 나가는 길"). 지금 보는 주소를 보낸다: 고른 종류(`?speed=`)까지 같다.
 * 기기의 공유 창이 있으면 그것을 열고, 없으면 주소를 복사하고 "주소를 복사했어요"가 잠깐 뜬다.
 * 둘 다 안 되는 브라우저(오래됐거나 https가 아니다)에서는 아무 일도 일어나지 않는다.
 */
export function ShareButton({ title }: { title: string }) {
  // 알림이 떠 있는 동안 복사한 횟수. 없으면 0이다. 참과 거짓이 아니라 수인 까닭: 떠 있는 동안 다시 누르면
  // 값이 바뀌어 시간이 새로 시작한다
  const [copied, setCopied] = useState(0);

  useEffect(() => {
    if (copied === 0) {
      return;
    }
    const timer = setTimeout(() => setCopied(0), TOAST_MS);
    return () => clearTimeout(timer);
  }, [copied]);

  const share = async () => {
    const url = window.location.href;
    try {
      if (typeof navigator.share === "function") {
        await navigator.share({ title, url });
        return;
      }
      await navigator.clipboard.writeText(url);
      setCopied((count) => count + 1);
    } catch {
      // 공유 창을 닫았거나 복사가 막혔다. 알릴 것이 없다
    }
  };

  return (
    <>
      <button
        type="button"
        aria-label="공유"
        onClick={share}
        className="-mr-3 inline-flex size-touch cursor-pointer items-center justify-center rounded-pill text-secondary transition-colors duration-fast ease-out hover:text-primary"
      >
        <Share2 aria-hidden className="size-icon" />
      </button>
      {/* 자리는 늘 있고 글만 들어온다: 읽어 주는 프로그램이 바뀐 글을 읽는다 */}
      <div
        role="status"
        className="pointer-events-none fixed inset-x-0 bottom-[calc(var(--size-tabbar)+var(--space-4)+env(safe-area-inset-bottom))] z-toast flex justify-center md:bottom-5"
      >
        {copied > 0 && (
          <span className="rounded-pill bg-inverse px-5 py-3 text-caption font-bold text-inverse">
            주소를 복사했어요
          </span>
        )}
      </div>
    </>
  );
}
