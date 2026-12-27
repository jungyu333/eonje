/**
 * 하나만 고르는 세 칸 (web-design.md 7장 "상세와 찾기의 부품"): 알약 테두리 안의 칸들이고 고른 칸은
 * 뒤집힌 바탕이다. 상세의 전체/급속/완속이 쓴다. 고른 칸은 `aria-current="true"`다.
 */
export const SEGMENT = "inline-flex rounded-pill border border-strong p-1";

export const SEGMENT_ITEM =
  "inline-flex min-h-touch cursor-pointer items-center rounded-pill px-4 text-caption font-bold transition-colors duration-fast ease-out hover:bg-subtle aria-[current=true]:bg-inverse aria-[current=true]:text-inverse";
