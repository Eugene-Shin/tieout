import { expect, test } from "vitest";
import { digest } from "./useFileAnalysis";

test("서버와 같은 값을 구하고 고른 순서를 가리지 않는다", async () => {
  expect(await digest([new Blob(["파일"])])).toBe("3a3372d414b5c53565da1f0d9a30c5234d20bfd615709850c520606f5133e163");
  const [a, b] = [new Blob(["a"]), new Blob(["b"])];
  expect(await digest([a, b])).toBe(await digest([b, a]));
  expect(await digest([a, b])).not.toBe(await digest([a]));
});
