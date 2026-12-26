import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 이미지에 넣을 서버와 필요한 의존성만 .next/standalone에 모은다 (docker/web/Dockerfile)
  output: "standalone",
  // 응답 헤더로 Next를 쓴다는 것을 알리지 않는다
  poweredByHeader: false,
  turbopack: {
    // CSS 파일을 Tailwind가 읽는다 (Next 문서의 설치 방법 그대로)
    rules: { "*.css": { loaders: ["@tailwindcss/turbopack"] } },
  },
};

export default nextConfig;
