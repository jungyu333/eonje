"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { type MenuItem, menuOf } from "./menu";

/**
 * 메뉴의 링크 하나. 지금 있는 메뉴면 `aria-current="page"`를 붙인다:
 * 고른 모양(색, 밑줄)은 그 속성을 보고 CSS가 정한다. 주소를 읽어야 해서 이 부품만 브라우저에서 돈다.
 */
export function MenuLink({
  item,
  className,
  children,
}: {
  item: MenuItem;
  className?: string;
  children: ReactNode;
}) {
  const current = menuOf(usePathname()) === item.key;
  return (
    <Link href={item.href} aria-current={current ? "page" : undefined} className={className}>
      {children}
    </Link>
  );
}
