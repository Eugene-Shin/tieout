"use client";

import type { CatalogRule } from "@/lib/rules";
import { useGet } from "@/lib/useGet";

export function useRules() {
  return useGet<CatalogRule[]>("/api/rules");
}
