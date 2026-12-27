// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Recent } from "@/recents/recents";
import {
  clearRecents,
  forgetStation,
  readRecents,
  recordVisit,
  RECENTS_STORAGE_KEY,
  subscribeRecents,
} from "@/recents/store";

function recent(id: string): Recent {
  return { id, name: `이름 ${id}`, address: `주소 ${id}` };
}

const stops: (() => void)[] = [];

/** Listens until the end of the test. */
function listen() {
  const listener = vi.fn<() => void>();
  const stop = subscribeRecents(listener);
  stops.push(stop);
  return { listener, stop };
}

function throwing(): never {
  throw new DOMException("Access is denied for this document.", "SecurityError");
}

afterEach(() => {
  stops.splice(0).forEach((stop) => stop());
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("reading and writing", () => {
  test("a visit is stored under the agreed name and read back, newest first", () => {
    // GIVEN two stations opened one after the other
    recordVisit(recent("A"));
    recordVisit(recent("B"));

    // WHEN the list is read, from the browser and through the store
    const stored: unknown = JSON.parse(window.localStorage.getItem("eonje-recents")!);

    // THEN both are the same; another name would lose what visitors already have
    expect(RECENTS_STORAGE_KEY).toBe("eonje-recents");
    expect(stored).toEqual([recent("B"), recent("A")]);
    expect(readRecents()).toStrictEqual([recent("B"), recent("A")]);
  });

  test("without a record the list is empty, and the same one each time", () => {
    // GIVEN a first visitor
    // WHEN the list is read twice
    // THEN React does not take it for a change
    expect(readRecents()).toEqual([]);
    expect(readRecents()).toBe(readRecents());
  });

  test("the same text gives the same list, and another text a new one", () => {
    // GIVEN a stored station
    recordVisit(recent("A"));
    const before = readRecents();
    expect(readRecents()).toBe(before);

    // WHEN another tab writes, about which this one was not told yet
    window.localStorage.setItem(RECENTS_STORAGE_KEY, JSON.stringify([recent("X")]));

    // THEN the change is seen, once
    const after = readRecents();
    expect(after).not.toBe(before);
    expect(after).toStrictEqual([recent("X")]);
    expect(readRecents()).toBe(after);
  });

  test("a missing station is taken out", () => {
    // GIVEN two stations, one of which no longer exists
    recordVisit(recent("GONE"));
    recordVisit(recent("A"));

    // WHEN it is forgotten
    forgetStation("GONE");

    // THEN the other stays
    expect(readRecents()).toStrictEqual([recent("A")]);
  });

  test("a missing station that is not listed changes nothing", () => {
    // GIVEN a stored station and somebody who listens
    recordVisit(recent("A"));
    const { listener } = listen();
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const removeItem = vi.spyOn(Storage.prototype, "removeItem");

    // WHEN another one is forgotten
    forgetStation("GONE");

    // THEN nothing is written and nobody draws again
    expect(setItem).not.toHaveBeenCalled();
    expect(removeItem).not.toHaveBeenCalled();
    expect(listener).not.toHaveBeenCalled();
  });

  test.each<[string, () => void]>([
    ["clearing", () => clearRecents()],
    ["forgetting the last station", () => forgetStation("A")],
  ])("%s leaves nothing behind in the browser", (_case, empty) => {
    // GIVEN one stored station
    recordVisit(recent("A"));

    // WHEN the list becomes empty
    empty();

    // THEN not even an empty list is stored
    expect(window.localStorage.getItem(RECENTS_STORAGE_KEY)).toBeNull();
    expect(readRecents()).toEqual([]);
  });
});

describe("listening", () => {
  test.each<[string, () => void]>([
    ["a visit", () => recordVisit(recent("B"))],
    ["a forgotten station", () => forgetStation("A")],
    ["a cleared list", () => clearRecents()],
    ["a change in another tab", () => window.dispatchEvent(new Event("storage"))],
  ])("%s is told once, until the listener stops", (_case, change) => {
    // GIVEN one stored station and somebody who listens
    recordVisit(recent("A"));
    const { listener, stop } = listen();

    // WHEN the list changes
    change();

    // THEN the screen can draw again
    expect(listener).toHaveBeenCalledTimes(1);

    // WHEN it changes after the screen is gone
    stop();
    recordVisit(recent("A"));
    change();

    // THEN nobody is called
    expect(listener).toHaveBeenCalledTimes(1);
  });

  test("the listener already sees the new list", () => {
    // GIVEN somebody who reads the list when told
    const seen: Recent[][] = [];
    stops.push(subscribeRecents(() => seen.push(readRecents())));

    // WHEN a station is opened
    recordVisit(recent("A"));

    // THEN it is written before it is told
    expect(seen).toEqual([[recent("A")]]);
  });
});

describe("a browser that blocks storage", () => {
  test.each<[string, () => void]>([
    [
      "reading an item throws",
      () => void vi.spyOn(Storage.prototype, "getItem").mockImplementation(throwing),
    ],
    [
      "touching the storage throws",
      () => void vi.spyOn(window, "localStorage", "get").mockImplementation(throwing),
    ],
  ])("when %s the list is empty", (_case, block) => {
    // GIVEN a stored station that can no longer be read
    recordVisit(recent("A"));
    block();

    // WHEN the list is read
    // THEN it is as if nothing had been stored, and the same list each time
    expect(readRecents()).toEqual([]);
    expect(readRecents()).toBe(readRecents());
  });

  test("a visit that cannot be stored breaks nothing", () => {
    // GIVEN a full or blocked storage and somebody who listens
    const { listener } = listen();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(throwing);

    // WHEN a station is opened
    // THEN its screen goes on
    expect(() => recordVisit(recent("A"))).not.toThrow();
    expect(listener).toHaveBeenCalledTimes(1);
  });
});
