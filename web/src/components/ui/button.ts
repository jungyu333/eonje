/**
 * 단추의 모양 (web-design.md 7장). 누르면 일이 일어나는 것은 <button>, 다른 화면으로 가는 것은 링크다:
 * 둘이 같은 모양이어야 해서 부품이 아니라 클래스의 묶음으로 둔다.
 */

/** 으뜸 단추: 메인 색 바탕. 화면에 하나다. */
export const PRIMARY_BUTTON =
  "inline-flex min-h-7 cursor-pointer items-center gap-2 rounded-pill bg-action px-5 font-bold text-action transition-colors duration-fast ease-out hover:bg-action-hover active:bg-action-active";

/** 으뜸 단추의 작은 모양: 다른 것과 한 줄에 놓일 때 (상세의 길찾기). 높이는 손가락의 크기(44px)까지만 줄인다. */
export const PRIMARY_BUTTON_SMALL =
  "inline-flex min-h-touch cursor-pointer items-center gap-1 rounded-pill bg-action px-4 text-caption font-bold text-action transition-colors duration-fast ease-out hover:bg-action-hover active:bg-action-active";

/** 버금 단추: 테두리만 있다 (이전, 다음). */
export const SECONDARY_BUTTON =
  "inline-flex min-h-7 cursor-pointer items-center gap-2 rounded-pill border border-strong bg-base px-5 font-bold transition-colors duration-fast ease-out hover:bg-subtle";

/** 못 누르는 단추: 갈 곳이 없는 쪽 (첫 페이지의 이전). 크기는 버금 단추와 같아 자리가 밀리지 않는다. */
export const DISABLED_BUTTON =
  "inline-flex min-h-7 cursor-not-allowed items-center rounded-pill border border-transparent bg-disabled px-5 font-bold text-disabled";

/** 글 속의 링크: 메인 색 글자에 밑줄 (web-design.md 7장 "그 밖"). 누르는 자리는 44px이다. */
export const LINK =
  "inline-flex min-h-touch items-center font-bold text-main underline underline-offset-4";

/** 글자 단추: 테두리와 바탕이 없다 (web-design.md 7장). 흐린 색이고 올려 두면 짙어진다. 누르는 자리는 44px이다. */
export const TEXT_BUTTON =
  "inline-flex min-h-touch cursor-pointer items-center gap-1 text-caption font-bold text-secondary transition-colors duration-fast ease-out hover:text-primary";

/**
 * 막힌 화면의 나가는 길 (web-design.md 7장 "막힌 화면"). 알약이 아니라 글자다: 링크의 색이고 밑줄이
 * 없으며 올려 두면 밑줄이 생긴다. 누르는 자리는 44px이다. <button>과 링크가 함께 쓴다.
 */
export const BLOCKED_ACTION =
  "inline-flex min-h-touch cursor-pointer items-center gap-1 px-2 text-caption font-bold text-main underline-offset-4 hover:underline";

/** 그 둘째 길: 흐린 색이다 (오류의 "충전소 찾기"). 다시 불러도 안 될 때 나갈 곳이다. */
export const BLOCKED_ACTION_QUIET =
  "inline-flex min-h-touch cursor-pointer items-center gap-1 px-2 text-caption font-bold text-secondary transition-colors duration-fast ease-out hover:text-primary";

/**
 * 알약: 필터 (web-design.md 7장 "필터"). 고른 것은 뒤집힌 바탕(밝은 화면에서 먹색)이다.
 * 메인 색을 쓰지 않는다: 필터는 여럿을 고르는데 으뜸 단추와 띠의 색까지 같으면 화면이 온통 파랗다.
 * 고른 것은 `aria-current`(링크)나 `aria-expanded`가 아니라 `data-on`으로 표시한다: 링크와 단추가 함께 쓴다.
 */
export const PILL =
  "inline-flex min-h-touch cursor-pointer items-center rounded-pill border bg-base px-4 text-caption font-bold whitespace-nowrap transition-colors duration-fast ease-out hover:bg-subtle data-[on=true]:border-transparent data-[on=true]:bg-inverse data-[on=true]:text-inverse data-[on=true]:hover:bg-inverse";
