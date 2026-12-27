import { expect, test } from "vitest";

import { SOURCE_TEXT } from "@/station/source";

test("the source names the provider and the data", () => {
  // GIVEN the license of the data, which asks for its source
  // WHEN the line is read
  // THEN it is the agreed one, to the letter
  expect(SOURCE_TEXT).toBe("자료: 한국환경공단 전기자동차 충전소 정보");
});
