import next from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

// 광고 차단 목록(EasyList 등)은 이런 이름의 요소를 숨긴다.
const BLOCKED = "/(^|[^a-z])(ads?|advert[a-z]*|banner|sponsor[a-z]*|promo[a-z]*)([^a-z]|$)/i";
const message = "광고 차단 프로그램이 숨기는 이름입니다. 다른 이름을 쓰세요.";
const names = {
  files: ["src/**/*.tsx"],
  rules: {
    "no-restricted-syntax": [
      "error",
      { selector: `JSXAttribute[name.name=/^(className|id)$/] Literal[value=${BLOCKED}]`, message },
      { selector: `JSXAttribute[name.name=/^(className|id)$/] TemplateElement[value.raw=${BLOCKED}]`, message },
    ],
  },
};

const config = [...next, ...typescript, names, { ignores: [".next/", "next-env.d.ts", "test-results/"] }];

export default config;
