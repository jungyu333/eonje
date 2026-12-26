import { expect, test } from "vitest";

import { MENU, menuOf } from "@/components/shell/menu";

test.each(["/", "/stations", "/stations/ME000001", "/stations/ME000001/chargers/01"])(
  "the address %s belongs to the find menu",
  (pathname) => {
    // GIVEN the list, or an address under /stations
    // WHEN its menu is looked up
    const menu = menuOf(pathname);

    // THEN it is the find menu
    expect(menu).toBe("find");
  },
);

test.each(["/my", "/my/alerts"])("the address %s belongs to the my menu", (pathname) => {
  // GIVEN /my or an address under it
  // WHEN its menu is looked up
  const menu = menuOf(pathname);

  // THEN it is the my menu
  expect(menu).toBe("my");
});

test.each(["/about", "/login", "/no-such-page"])(
  "the address %s belongs to no menu",
  (pathname) => {
    // GIVEN an address outside the menus, or one that does not exist
    // WHEN its menu is looked up
    const menu = menuOf(pathname);

    // THEN there is none
    expect(menu).toBeNull();
  },
);

test.each(["/stationsmap", "/mypage"])(
  "the address %s belongs to no menu although it starts with the letters of one",
  (pathname) => {
    // GIVEN a first segment that is longer than the one a menu owns
    // WHEN its menu is looked up
    const menu = menuOf(pathname);

    // THEN there is none, because whole segments are compared
    expect(menu).toBeNull();
  },
);

test("the menu is find and then my stations", () => {
  // GIVEN the menu of v1 (web-design.md section 4)
  // WHEN its labels and addresses are read in order
  const entries = MENU.map(({ label, href }) => [label, href]);

  // THEN there are two, find first
  expect(entries).toEqual([
    ["찾기", "/"],
    ["내 충전소", "/my"],
  ]);
});

test.each(MENU)("the address of the $key menu item belongs to that menu", ({ key, href }) => {
  // GIVEN a menu item
  // WHEN the menu of its own address is looked up
  const menu = menuOf(href);

  // THEN the item shows as chosen after it is pressed
  expect(menu).toBe(key);
});
