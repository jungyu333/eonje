import Link from "next/link";

import { Logo } from "./Logo";
import { MENU } from "./menu";
import { MenuLink } from "./MenuLink";

/**
 * 넓은 화면(PC)의 헤더: 이름과 메뉴 (web-design.md 3장). 좁은 화면에서는 보이지 않고 아래 탭이 대신한다.
 * 메뉴는 글자만 쓴다. 고른 메뉴는 메인 색 글자와 아래의 2px 줄이다.
 * 검색창은 찾기 화면과 함께 들어온다.
 */
export function Header() {
  return (
    <header className="hidden border-b md:block">
      <div className="mx-auto flex h-header max-w-content items-center gap-5 px-5">
        <Link href="/" className="mr-auto flex items-center gap-2 text-heading font-heavy">
          <Logo className="size-logo" />
          언제충전
        </Link>
        <nav aria-label="메뉴" className="flex gap-5">
          {MENU.map((item) => (
            <MenuLink
              key={item.key}
              item={item}
              className="flex h-header items-center border-b-2 border-transparent font-bold text-tertiary aria-[current=page]:border-main aria-[current=page]:text-main"
            >
              {item.label}
            </MenuLink>
          ))}
        </nav>
      </div>
    </header>
  );
}
