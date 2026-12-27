import { describe, expect, test } from "vitest";

import { directionsHref } from "@/station/links";

const PREFIX = "https://map.kakao.com/link/to/";
const AT = { lat: 37.5172, lng: 127.0473 };

/** The name as the map reads it: everything between the prefix and the first comma, decoded. */
function nameIn(href: string | null): string {
  if (href === null || !href.startsWith(PREFIX)) throw new Error(`not a directions link: ${href}`);
  return decodeURIComponent(href.slice(PREFIX.length).split(",")[0]!);
}

describe("directionsHref", () => {
  test("the link has the name, the latitude and the longitude in this order", () => {
    // GIVEN a station with a name and a place
    // WHEN the link is made
    const href = directionsHref({ name: "강남 A", ...AT });

    // THEN Korean letters and spaces are percent-encoded, and the latitude comes first
    expect(href).toBe(`${PREFIX}%EA%B0%95%EB%82%A8%20A,37.5172,127.0473`);
  });

  test.each([
    ["latitude", { lat: null, lng: 127.0473 }],
    ["longitude", { lat: 37.5172, lng: null }],
    ["place", { lat: null, lng: null }],
  ])("without a %s there is no link", (_case, place) => {
    // GIVEN a station that cannot be put on the map
    // WHEN the link is made
    // THEN the screen has nothing to lead to
    expect(directionsHref({ name: "강남", ...place })).toBeNull();
  });

  test.each([
    ["a comma", "강남,역삼", "강남 역삼"],
    ["a slash", "강남/역삼", "강남 역삼"],
    ["several of them with spaces", "강남 , / 역삼", "강남 역삼"],
    ["a run of spaces", "강남   역삼", "강남 역삼"],
    ["one at each end", "/강남,", "강남"],
  ])("a name with %s stays one part of the address", (_case, name, expected) => {
    // GIVEN a name with characters that divide this address
    // WHEN the link is made
    const href = directionsHref({ name, ...AT });

    // THEN they are one space, and the two coordinates are still where the map looks for them
    expect(nameIn(href)).toBe(expected);
    expect(href!.split(",").slice(1)).toStrictEqual(["37.5172", "127.0473"]);
  });

  test.each([
    ["missing", null],
    ["empty", ""],
    ["only spaces", "   "],
    ["only commas and slashes", ",/ ,"],
  ])("a name that is %s becomes a word for any station", (_case, name) => {
    // GIVEN a station the map would show without a name
    // WHEN the link is made
    // THEN the destination still has one
    expect(nameIn(directionsHref({ name, ...AT }))).toBe("충전소");
  });

  test("the other characters of a name reach the map unchanged", () => {
    // GIVEN a name with parentheses and characters that would end the path of an address
    const name = "강남구청(지하 2층) #3 100%?";

    // WHEN the link is made
    const href = directionsHref({ name, ...AT });

    // THEN none of them is lost or read as a part of the address
    expect(nameIn(href)).toBe(name);
    expect(new URL(href!).search).toBe("");
    expect(new URL(href!).hash).toBe("");
  });
});
