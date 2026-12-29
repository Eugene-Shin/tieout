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
