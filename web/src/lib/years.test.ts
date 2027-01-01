import { expect, it } from "vitest";
import { yearsAt } from "./years";

it.each([
  ["2026-12-31T14:59:59Z", 2026, 2025],
  ["2026-12-31T15:00:00Z", 2027, 2025],
  ["2027-03-31T14:59:59Z", 2027, 2025],
  ["2027-03-31T15:00:00Z", 2027, 2026],
])("%s", (now, current, filed) => expect(yearsAt(new Date(now))).toEqual({ current, filed }));
