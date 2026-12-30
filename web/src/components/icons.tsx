export function Plus() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M7 0v14M0 7h14" />
    </svg>
  );
}

export function Cross() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M2 2l12 12M14 2L2 14" />
    </svg>
  );
}

export function Siren() {
  return (
    <svg width="28" height="28" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d="M5.5 16v-4.5a5.5 5.5 0 0 1 11 0V16M3 19.5V16h16v3.5zM11 1v2M3.4 3.9l1.5 1.5M18.6 3.9l-1.5 1.5M11 16v-4" />
    </svg>
  );
}

export function Person() {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="1.8" role="img" aria-label="계정">
      <circle cx="11" cy="7" r="4" />
      <path d="M3 20c0-4.4 3.6-7 8-7s8 2.6 8 7" />
    </svg>
  );
}

export function Chevron({ back = false, dim = false }: { back?: boolean; dim?: boolean }) {
  return (
    <svg className={dim ? "chevron dim-icon" : "chevron"} width="9" height="16" viewBox="0 0 9 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d={back ? "M8 1L1 8l7 7" : "M1 1l7 7-7 7"} />
    </svg>
  );
}

export function Check({ className }: { className?: string }) {
  return (
    <svg className={className} width="16" height="16" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="2" role="img" aria-label="일치">
      <path d="M3 9.5l4 4L15 4" />
    </svg>
  );
}

export function Close() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M2 2l12 12M14 2L2 14" />
    </svg>
  );
}

export function Megaphone() {
  return (
    <svg className="megaphone" width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
      <path d="M2 7v4h3l7 3.5v-11L5 7H2zM5.5 11.2l1 4.3h2l-.8-3.2M14.8 7a3 3 0 010 4" />
    </svg>
  );
}
