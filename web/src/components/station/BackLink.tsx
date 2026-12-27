"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { TEXT_BUTTON } from "@/components/ui/button";
import { ICON_SMALL } from "@/components/ui/icon";

/**
 * 상세의 "뒤로" (web-design.md 4장 "막힌 곳과 나가는 길"). 브라우저의 뒤로와 같다: 왔던 목록이 조건,
 * 페이지, 내려 본 자리 그대로 열린다.
 *
 * 이 사이트 안에서 온 것이 아니면 (공유된 링크나 검색으로 바로 들어왔다) 찾기(`/`)로 간다: 밖으로
 * 내보내지 않는다. 그래서 `/`로 가는 링크이고, 이 탭의 기록에 앞의 화면이 있을 때만 뒤로 가기로 바꾼다.
 * 기록을 볼 수 없는 브라우저에서는 링크 그대로 `/`로 간다.
 */
export function BackLink() {
  const router = useRouter();
  return (
    <Link
      href="/"
      onClick={(event) => {
        // 새 탭으로 여는 것(Ctrl, Cmd, 가운데 단추)은 링크에 맡긴다
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !cameFromHere()) {
          return;
        }
        event.preventDefault();
        router.back();
      }}
      className={TEXT_BUTTON}
    >
      <ArrowLeft aria-hidden className={ICON_SMALL} />
      뒤로
    </Link>
  );
}

/**
 * 이 탭에서 이 화면의 앞이 우리 사이트의 화면인가. 브라우저의 `navigation`은 같은 사이트의 이어진
 * 기록만 보여 준다: 지금이 그 첫째가 아니면 앞의 것도 우리 화면이다.
 */
function cameFromHere(): boolean {
  const index = window.navigation?.currentEntry?.index;
  return typeof index === "number" && index > 0;
}
