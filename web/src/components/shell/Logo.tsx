/**
 * 로고: 자명종 안의 번개 (web-design.md 2장, docs/web-design/logo.svg와 같은 그림).
 * 색은 토큰을 따른다: 어두운 화면에서는 바탕이 밝은 코발트가 된다. 옆에 이름이 있으므로 읽어 주지 않는다.
 */
export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true" className={className}>
      <rect width="64" height="64" rx="14" className="fill-main" />
      <g fill="none" strokeWidth="5" strokeLinecap="round" className="stroke-on-main">
        <path d="M12.5 19A9 9 0 0 1 24 10.5M40 10.5A9 9 0 0 1 51.5 19" />
        <path d="M20 50l-4 5M44 50l4 5" />
        <circle cx="32" cy="35" r="17.5" />
      </g>
      <path
        d="M36 6 14 36h16l-4 22 24-32H34z"
        strokeWidth="4"
        strokeLinejoin="round"
        transform="translate(32 35) scale(.4) translate(-32 -32)"
        className="fill-on-main stroke-on-main"
      />
    </svg>
  );
}
