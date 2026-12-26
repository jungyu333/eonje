"use client";

import { usePathname } from "next/navigation";

import { SearchBox } from "@/components/find/SearchBox";

/**
 * 헤더의 검색창. 찾기 화면(`/`)에서는 그리지 않는다: 그 화면에 검색창이 있어 둘이 위아래로 겹쳐 보였다.
 * 주소를 읽어야 해서 브라우저에서 돈다.
 */
export function HeaderSearch() {
  if (usePathname() === "/") {
    return null;
  }
  return <SearchBox id="header-search" compact />;
}
