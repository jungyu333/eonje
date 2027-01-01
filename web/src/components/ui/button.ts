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
 *
 * 하는 일마다 모양이 다르다: 켜고 끄는 것(`PILL`), 목록을 펼치는 것(`PILL_PICKER`), 둘 중 하나만 고르는
 * 것의 한 칸(`PILL_PAIR_ITEM`). 보이는 높이는 36px이고 누르는 자리는 44px이다: `after`가 44px 높이의
 * 보이지 않는 자리를 알약의 가운데에 놓는다. 위아래로 4px씩 빼는 것(inset)으로는 안 된다: 그 기준이
 * 테두리 안쪽(34px)이라 42px이 된다. 그래서 알약의 줄이 바뀌는 곳은 줄 사이를 16px로 둔다
 * (누르는 자리끼리 8px).
 * 누른 알약은 답을 기다리는 동안 바로 달라진다: 꺼진 것은 테두리가 짙어지고 켜진 것은 흐려진다.
 * "300ms 전에는 흐려지지 않는다"(`ui/pending.ts`)의 하나뿐인 예외다: 누른 것이 눌린 것으로 보여야 하고,
 * 그 알약은 어차피 곧 모양이 바뀐다.
 */
const PILL_BASE =
  "relative inline-flex h-control-sm cursor-pointer items-center border bg-base text-caption font-bold whitespace-nowrap transition-colors duration-fast ease-out after:absolute after:inset-x-0 after:top-1/2 after:h-touch after:-translate-y-1/2 hover:bg-subtle has-[[data-pending]]:border-strong data-[on=true]:border-transparent data-[on=true]:bg-inverse data-[on=true]:text-inverse data-[on=true]:hover:bg-inverse data-[on=true]:has-[[data-pending]]:opacity-pending";

/** 켜고 끄는 알약 (누구나 쓸 수 있는 곳만). 켜지면 글자 앞에 체크가 붙고 왼쪽 여백이 준다. */
export const PILL = `${PILL_BASE} gap-1 rounded-pill px-4 data-[on=true]:pl-3`;

/** 목록을 펼치는 알약 (지역, 시설): 글자 뒤에 화살표가 붙는다. 펼치면 테두리가 짙어진다. */
export const PILL_PICKER = `${PILL_BASE} group gap-1 rounded-pill pr-3 pl-4 aria-expanded:border-strong`;

/** 그 화살표. 펼치면 뒤집힌다. `PILL_PICKER` 안에 둔다. */
export const PILL_PICKER_ICON =
  "size-icon-sm transition-transform duration-fast ease-out group-aria-expanded:rotate-180";

/**
 * 둘 중 하나만 고르는 알약의 한 칸 (급속, 완속). 붙은 한 덩어리로 보인다: 첫 칸과 끝 칸의 바깥쪽만 둥글고
 * 사이의 선은 끝 칸의 왼쪽 테두리 하나다. 초점이 온 칸은 옆 칸 위로 올라온다: 그대로 두면 뒤에 오는
 * 칸의 바탕이 앞 칸의 초점 테두리를 덮는다.
 */
export const PILL_PAIR_ITEM = `${PILL_BASE} px-4 first:rounded-l-pill first:border-r-0 last:rounded-r-pill focus-visible:z-1`;

/**
 * 알약의 줄 끝에 놓는 글자 단추 ("조건 지우기"). 글자 단추(`TEXT_BUTTON`)와 같은 색이고 보이는 높이만
 * 알약에 맞춘다: 44px이면 알약의 줄이 그만큼 높아진다. 누르는 자리는 44px이다. 누르면 글자가 바로 짙어진다.
 */
export const PILL_ROW_ACTION =
  "relative inline-flex h-control-sm cursor-pointer items-center text-caption font-bold text-secondary transition-colors duration-fast ease-out after:absolute after:inset-x-0 after:top-1/2 after:h-touch after:-translate-y-1/2 hover:text-primary has-[[data-pending]]:text-primary";
