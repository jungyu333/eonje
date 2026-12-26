import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  // schema.d.ts는 스펙에서 만든 파일이다 (make web-types). 손으로 고치지 않으므로 검사하지 않는다
  globalIgnores([".next/**", "next-env.d.ts", "src/api/schema.d.ts"]),
]);
