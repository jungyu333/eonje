/**
 * 글 옆에 놓는 작은 아이콘의 자리 (web-design.md 7장). 아이콘을 이 클래스의 `span`으로 감싼다.
 *
 * 자리의 높이가 글 한 줄의 높이(`1lh`)라서 아이콘이 첫 줄의 가운데에 온다: 글이 여러 줄로 넘어가도
 * 첫 줄 옆에 있고, 줄 전체의 가운데로 내려가지 않는다. 감싼 쪽은 `items-start`로 놓는다.
 */
export const ICON_SLOT = "flex h-[1lh] flex-none items-center";

/** 그 아이콘의 크기. */
export const ICON_SMALL = "size-icon-sm";
