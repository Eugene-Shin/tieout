import { expect, test } from "vitest";
import { momentText } from "./admin";

test("시각은 어디서 열어도 한국 시각으로 적는다", () => {
  expect(momentText("2026-12-30T15:05:00Z")).toBe("2026-12-31 00:05");
});
