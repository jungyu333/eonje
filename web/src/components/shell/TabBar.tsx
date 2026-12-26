import { Search, Star, type LucideIcon } from "lucide-react";

import { MENU, type MenuKey } from "./menu";
import { MenuLink } from "./MenuLink";

const ICONS: Record<MenuKey, LucideIcon> = { find: Search, my: Star };

/**
 * 좁은 화면(휴대폰)의 아래 탭: 아이콘과 글자 (web-design.md 6장). 넓은 화면에서는 보이지 않는다.
 * 화면 아래에 붙어 있다. 홈 막대가 있는 휴대폰에서는 그만큼 아래를 비운다 (safe-area-inset-bottom).
 * 내용이 탭에 가리지 않게 비우는 것은 layout.tsx가 한다.
 */
export function TabBar() {
  return (
    <nav
      aria-label="메뉴"
      className="fixed inset-x-0 bottom-0 z-header flex border-t bg-base pb-[env(safe-area-inset-bottom)] md:hidden"
    >
      {MENU.map((item) => {
        const Icon = ICONS[item.key];
        return (
          <MenuLink
            key={item.key}
            item={item}
            className="flex min-h-tabbar flex-1 flex-col items-center justify-center gap-1 text-micro font-bold text-tertiary aria-[current=page]:text-main"
          >
            <Icon aria-hidden="true" className="size-icon" strokeWidth={2} />
            {item.label}
          </MenuLink>
        );
      })}
    </nav>
  );
}
