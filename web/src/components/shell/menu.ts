/**
 * 메뉴의 항목과 "지금 어느 메뉴에 있는가"의 규칙 (web-design.md 4장 "화면 지도").
 *
 * PC의 헤더와 휴대폰의 아래 탭이 같은 목록을 쓴다. v1은 둘이다:
 * "둘러보기"는 그 탭의 화면이 생길 때 가운데에 들어온다.
 */
export const MENU_KEYS = ["find", "my"] as const;
export type MenuKey = (typeof MENU_KEYS)[number];

export type MenuItem = { key: MenuKey; label: string; href: string };

export const MENU: readonly MenuItem[] = [
  { key: "find", label: "찾기", href: "/" },
  { key: "my", label: "내 충전소", href: "/my" },
];

/**
 * 주소가 속한 메뉴. 충전소 상세(`/stations/...`)는 찾기에 속한다 (화면 지도의 표).
 * 어느 메뉴에도 속하지 않는 주소(없는 주소 등)는 null이다: 아무 메뉴도 고른 것으로 보이지 않는다.
 */
export function menuOf(pathname: string): MenuKey | null {
  if (pathname === "/" || pathname === "/stations" || pathname.startsWith("/stations/")) {
    return "find";
  }
  if (pathname === "/my" || pathname.startsWith("/my/")) {
    return "my";
  }
  return null;
}
