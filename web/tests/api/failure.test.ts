import { expect, test } from "vitest";

import { ApiFailure, dataOrThrow } from "@/api/failure";

/** What `run` throws, so that its fields can be looked at. */
function thrownBy(run: () => unknown): unknown {
  try {
    run();
  } catch (thrown) {
    return thrown;
  }
  throw new Error("nothing was thrown");
}

test("a success gives its data back as it is", () => {
  // GIVEN a successful result
  const data = { results: [{ code: "11680", label: "강남구", station_count: 3 }] };

  // WHEN the data is taken out
  const taken = dataOrThrow({ ok: true, data });

  // THEN it is the same object
  expect(taken).toBe(data);
});

test("a success whose data is null gives null", () => {
  // GIVEN a successful result around null
  // WHEN the data is taken out
  const taken = dataOrThrow({ ok: true, data: null });

  // THEN null is a value like any other, not a failure
  expect(taken).toBeNull();
});

test("a failure is thrown with its status and reason", () => {
  // GIVEN the backend's own error
  // WHEN the data is taken out
  const thrown = thrownBy(() => dataOrThrow({ ok: false, status: 500, reason: "server_error" }));

  // THEN the thrown value tells which failure it was
  expect(thrown).toBeInstanceOf(ApiFailure);
  expect(thrown).toMatchObject({ name: "ApiFailure", status: 500, reason: "server_error" });
});

test("a failure without an answer is thrown with no status", () => {
  // GIVEN a backend that was not reached
  // WHEN the data is taken out
  const thrown = thrownBy(() => dataOrThrow({ ok: false, status: null, reason: "unreachable" }));

  // THEN the status stays null instead of becoming a made-up number
  expect(thrown).toBeInstanceOf(ApiFailure);
  expect(thrown).toHaveProperty("status", null);
});

test("invalid input is thrown without the fields that were wrong", () => {
  // GIVEN a failure that names the wrong parameters
  const fields = { page: ["A valid integer is required."] };

  // WHEN the data is taken out
  const thrown = thrownBy(() => dataOrThrow({ ok: false, status: 400, reason: "invalid", fields }));

  // THEN only the status and the reason travel with the thrown value
  expect(thrown).toBeInstanceOf(ApiFailure);
  expect(thrown).not.toHaveProperty("fields");
});
