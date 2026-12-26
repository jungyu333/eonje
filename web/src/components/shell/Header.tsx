import Link from "next/link";

import { HeaderSearch } from "./HeaderSearch";
import { Logo } from "./Logo";
import { MENU } from "./menu";
import { MenuLink } from "./MenuLink";

/**
 * 넓은 화면(PC)의 헤더: 이름, 검색창, 메뉴 (web-design.md 3장). 좁은 화면에서는 보이지 않고 아래 탭이 대신한다.
 * 메뉴는 글자만 쓴다. 고른 메뉴는 메인 색 글자와 아래의 2px 줄이다.
 * 검색창은 `/?q=`로 간다. 걸려 있던 필터는 지운다 (web-design.md 4장 "화면 사이의 이동").
 * 찾기 화면에서는 보이지 않는다: 그 화면에 제 검색창이 있다 (HeaderSearch).
 */
export function Header() {
  return (
    <header className="hidden border-b md:block">
      <div className="mx-auto flex h-header max-w-content items-center gap-5 px-5">
        <Link href="/" className="flex shrink-0 items-center gap-2 text-heading font-heavy">
          <Logo className="size-logo" />
          언제충전
        </Link>
        <div className="min-w-0 flex-1">
          <HeaderSearch />
        </div>
        <nav aria-label="메뉴" className="flex shrink-0 gap-5">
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
