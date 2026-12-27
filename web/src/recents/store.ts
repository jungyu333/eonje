/**
 * 최근 본 충전소를 브라우저에 두고 읽는 곳 (`localStorage`. design.md 9장 "상세 화면").
 * 서버는 이 값을 모른다: 공개 화면은 누구에게나 같은 HTML이고 이 목록은 브라우저에서 채운다.
 *
 * 저장소를 막은 브라우저(사생활 보호 모드의 일부)에서는 읽기와 쓰기가 던진다. 그때는 기록이 없는
 * 것처럼 돈다: 화면이 깨지지 않는다.
 */
import { type Recent, parseRecents, withVisit, withoutStation } from "./recents";

/** 값을 두는 자리의 이름. 바꾸면 이미 쌓인 기록이 사라진다. */
export const RECENTS_STORAGE_KEY = "eonje-recents";

/** 같은 탭 안에서 목록이 바뀌었음을 알리는 이벤트. `storage` 이벤트는 다른 탭에만 온다. */
const CHANGED = "eonje-recents-changed";

const EMPTY: Recent[] = [];
let cachedRaw: string | null | undefined;
let cachedList: Recent[] = EMPTY;

/**
 * 지금의 목록. 저장된 글자가 같으면 같은 배열을 돌려준다: `useSyncExternalStore`는 값이 바뀌지
 * 않았는데 새 배열을 받으면 끝없이 다시 그린다.
 */
export function readRecents(): Recent[] {
  let raw: string | null;
  try {
    raw = window.localStorage.getItem(RECENTS_STORAGE_KEY);
  } catch {
    raw = null;
  }
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cachedList = raw === null ? EMPTY : parseRecents(raw);
  }
  return cachedList;
}

function write(list: Recent[]): void {
  try {
    if (list.length === 0) {
      window.localStorage.removeItem(RECENTS_STORAGE_KEY);
    } else {
      window.localStorage.setItem(RECENTS_STORAGE_KEY, JSON.stringify(list));
    }
  } catch {
    // 저장소가 막혔거나 찼다. 기록은 없어도 되는 것이다
  }
  window.dispatchEvent(new Event(CHANGED));
}

/** 상세가 열렸다: 그 충전소를 맨 앞에 적는다. */
export function recordVisit(visit: Recent): void {
  write(withVisit(readRecents(), visit));
}

/** 없는 충전소였다: 목록에 있으면 뺀다. 없으면 아무것도 쓰지 않는다. */
export function forgetStation(id: string): void {
  const list = readRecents();
  if (list.some((item) => item.id === id)) {
    write(withoutStation(list, id));
  }
}

/** 기록 지우기. */
export function clearRecents(): void {
  write([]);
}

/** 목록이 바뀔 때 부른다: 이 탭에서 바뀌었든 다른 탭에서 바뀌었든. 돌려주는 함수가 그만 듣는다. */
export function subscribeRecents(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(CHANGED, listener);
    window.removeEventListener("storage", listener);
  };
}
