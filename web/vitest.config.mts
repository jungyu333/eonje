import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    // tsconfig.json의 paths와 같아야 한다
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
      // server-only는 서버가 아닌 곳에서 읽으면 던진다. Next는 서버의 빌드에서 빈 파일로 바꿔 읽는데
      // Vitest는 그 구분을 모른다. 테스트에서는 늘 빈 파일을 읽는다
      "server-only": fileURLToPath(new URL("./node_modules/server-only/empty.js", import.meta.url)),
    },
  },
  test: {
    // 기본은 node다. 화면을 그리는 테스트는 파일 맨 위에 `// @vitest-environment jsdom`을 적는다
    environment: "node",
    setupFiles: ["tests/setup.ts"],
    include: ["tests/**/*.test.ts", "tests/**/*.test.tsx"],
  },
});
