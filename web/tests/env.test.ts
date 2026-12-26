import { afterEach, expect, test, vi } from "vitest";

import { apiBaseUrl } from "@/env";

afterEach(() => {
  vi.unstubAllEnvs();
});

test("the API address is the configured one without its trailing slash", () => {
  // GIVEN an address that ends with a slash
  vi.stubEnv("API_BASE_URL", "http://backend.test:8000/");

  // WHEN the address is read
  const address = apiBaseUrl();

  // THEN a path can be appended to it without making a double slash
  expect(address).toBe("http://backend.test:8000");
});

test("the API address is the local backend when none is configured in development", () => {
  // GIVEN a development server with no address
  vi.stubEnv("API_BASE_URL", undefined);
  vi.stubEnv("NODE_ENV", "development");

  // WHEN the address is read
  const address = apiBaseUrl();

  // THEN it is where `make backend-run` listens
  expect(address).toBe("http://127.0.0.1:8000");
});

test("reading the API address fails when none is configured in production", () => {
  // GIVEN a production server with no address
  vi.stubEnv("API_BASE_URL", undefined);
  vi.stubEnv("NODE_ENV", "production");

  // WHEN the address is read
  // THEN it stops with the name of the missing variable instead of using the local address
  expect(() => apiBaseUrl()).toThrow("API_BASE_URL");
});
