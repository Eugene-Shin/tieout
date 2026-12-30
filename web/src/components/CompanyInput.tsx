"use client";

import { type InputHTMLAttributes, type KeyboardEvent, useEffect, useState } from "react";
import type { Company } from "@/lib/api";
import { useGet } from "@/lib/useGet";
import { reportUse } from "@/lib/uses";

const TYPING_MS = 200;

/** 회사명을 적으면 상장사를 찾아 준다. 고르지 않고 이름만 적어도 된다. */
export function CompanyInput({
  id,
  value,
  onChange,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, "onChange"> & {
  id: string;
  value: string;
  onChange: (text: string, company: Company | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [wanted, setWanted] = useState("");
  const text = value.trim();
  useEffect(() => {
    const timer = setTimeout(() => setWanted(text), TYPING_MS);
    return () => clearTimeout(timer);
  }, [text]);
  const { data } = useGet<Company[]>(open && wanted ? `/api/companies?q=${encodeURIComponent(wanted)}` : null);
  const found = open && text ? (data ?? []) : [];

  const choose = (company: Company) => {
    onChange(company.name, company);
    reportUse("SUGGESTION");
    setOpen(false);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing || !found.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((now) => (now + step + found.length) % found.length);
    } else if (event.key === "Enter" && found[active]) {
      event.preventDefault();
      choose(found[active]);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  };

  return (
    <div className="field">
      <input
        {...input}
        id={id}
        role="combobox"
        aria-expanded={found.length > 0}
        aria-controls={`${id}-list`}
        aria-activedescendant={found[active] ? `${id}-${active}` : undefined}
        aria-autocomplete="list"
        maxLength={100}
        autoComplete="off"
        value={value}
        onChange={(event) => {
          onChange(event.target.value, null);
          setOpen(true);
          setActive(-1);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
      />
      {found.length > 0 && (
        <ul id={`${id}-list`} role="listbox" className="suggestions" aria-label="상장사">
          {found.map((company, index) => (
            <li
              key={company.corpCode}
              id={`${id}-${index}`}
              role="option"
              aria-selected={index === active}
              // 누르는 순간 입력칸이 초점을 잃어 목록이 닫히지 않게 한다.
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(company)}
            >
              <span>
                {company.name}
                {company.delisted && <small> 상장폐지</small>}
              </span>
              <span className="num">{company.stockCode}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
