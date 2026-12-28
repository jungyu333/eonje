import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 이미지에 넣을 서버와 필요한 의존성만 .next/standalone에 모은다 (docker/web/Dockerfile)
  output: "standalone",
  // 응답 헤더로 Next를 쓴다는 것을 알리지 않는다
  poweredByHeader: false,
  // 개발 서버는 시작한 이름(localhost)이 아닌 주소의 개발용 요청을 막는다. 127.0.0.1로 열면 화면은
  // 나오는데 단추가 동작하지 않았다 (make web-run이 안내하는 주소다). 빌드한 서버와는 상관없다
  allowedDevOrigins: ["127.0.0.1"],
  turbopack: {
    // CSS 파일을 Tailwind가 읽는다 (Next 문서의 설치 방법 그대로)
    rules: { "*.css": { loaders: ["@tailwindcss/turbopack"] } },
  },
};

export default nextConfig;
