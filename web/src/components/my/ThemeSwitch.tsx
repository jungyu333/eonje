"use client";

import { Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";

import { THEME_ATTRIBUTE, THEME_STORAGE_KEY } from "@/theme/theme";

type Shown = "light" | "dark";

/** 같은 탭에서 화면이 바뀌었음을 알린다. */
const CHANGED = "eonje-theme-changed";
const DEVICE_DARK = "(prefers-color-scheme: dark)";

function subscribe(listener: () => void): () => void {
  const device = window.matchMedia(DEVICE_DARK);
  window.addEventListener(CHANGED, listener);
  device.addEventListener("change", listener);
  return () => {
    window.removeEventListener(CHANGED, listener);
    device.removeEventListener("change", listener);
  };
}

/** 지금 보이는 화면. 고른 값(`<html>`의 속성)이 있으면 그것이고 없으면 기기 설정이다. */
function read(): Shown {
  const chosen = document.documentElement.getAttribute(THEME_ATTRIBUTE);
  if (chosen === "light" || chosen === "dark") {
    return chosen;
  }
  return window.matchMedia(DEVICE_DARK).matches ? "dark" : "light";
}

/**
 * 화면을 밝게, 어둡게 바꾼다 (web-design.md 5장, 7장 "상세와 찾기의 부품"). 아이콘 하나다:
 * 밝은 화면에서는 달, 어두운 화면에서는 해. 누르면 바로 바뀌고 고른 쪽이 이 기기에 남는다.
 * 서버에서 그릴 때는 지금의 화면을 모르므로 자리만 잡아 둔다 (틀린 아이콘이 잠깐 보이지 않게).
 */
export function ThemeSwitch() {
  const shown = useSyncExternalStore<Shown | null>(subscribe, read, () => null);
  const next: Shown = shown === "dark" ? "light" : "dark";
  const Icon = next === "dark" ? Moon : Sun;

  const toggle = () => {
    document.documentElement.setAttribute(THEME_ATTRIBUTE, next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // 저장소가 막혔다. 이 화면에서는 바뀌고 다음에 열면 기기 설정으로 돌아간다
    }
    window.dispatchEvent(new Event(CHANGED));
  };

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={next === "dark" ? "어둡게 보기" : "밝게 보기"}
      className={`-mr-3 inline-flex size-touch flex-none cursor-pointer items-center justify-center text-secondary transition-colors duration-fast ease-out hover:text-primary ${shown === null ? "invisible" : ""}`}
    >
      <Icon aria-hidden className="size-icon" />
    </button>
  );
}
