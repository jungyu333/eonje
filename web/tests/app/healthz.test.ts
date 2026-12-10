import { expect, test } from "vitest";

import { GET } from "@/app/healthz/route";

test("healthz answers 200 with status ok", async () => {
  // GIVEN the healthz route handler
  // WHEN it is called
  const response = GET();

  // THEN it answers 200 with the ok body
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ status: "ok" });
});

test("healthz answers with a JSON content type", () => {
  // GIVEN the healthz route handler
  // WHEN it is called
  const response = GET();

  // THEN the body is declared as JSON
  const contentType = response.headers.get("content-type") ?? "";
  expect(contentType.split(";")[0].trim()).toBe("application/json");
});
