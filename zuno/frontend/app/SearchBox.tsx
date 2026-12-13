"use client";

import { useEffect, useId, useState, type FormEvent, type KeyboardEvent } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type Props = {
  initial: string;
  autoFocus?: boolean;
  onSearch: (q: string) => void;
};

/** Search box with autocomplete: ↑/↓ to move, Enter to pick, Esc to close. */
export default function SearchBox({ initial, autoFocus, onSearch }: Props) {
  const [value, setValue] = useState(initial);
  const [items, setItems] = useState<string[]>([]);
  const [active, setActive] = useState(-1);
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState(initial);  // what the user typed (not a previewed suggestion)
  const listId = useId();

  useEffect(() => { setValue(initial); setTyped(initial); }, [initial]);

  // Ask the API for suggestions, 120 ms after the user stops typing.
  useEffect(() => {
    if (!open) return;
    const q = typed;
    if (!q.trim()) { setItems([]); return; }
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      fetch(`${API}/suggest?q=${encodeURIComponent(q)}`, { signal: ctrl.signal })
        .then((r) => r.json())
        .then((d) => { setItems(d.suggestions ?? []); setActive(-1); })
        .catch(() => {});
    }, 120);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [typed, open]);

  function go(q: string) {
    setOpen(false);
    setItems([]);
    onSearch(q.trim());
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (!open || items.length === 0) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = items.length;
      const next = e.key === "ArrowDown" ? (active + 2) % (n + 1) - 1 : ((active + n + 1) % (n + 1)) - 1;
      setActive(next);
      setValue(next === -1 ? typed : items[next]);   // preview, like Google
    } else if (e.key === "Escape") {
      setOpen(false);
      setValue(typed);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    go(value);
  }

  const showList = open && items.length > 0;
  const typedNow = typed.toLowerCase();

  return (
    <form onSubmit={submit} className={`box${showList ? " open" : ""}`} role="search">
      <input
        value={value}
        onChange={(e) => { setTyped(e.target.value); setValue(e.target.value); setOpen(true); }}
        onKeyDown={onKeyDown}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
        placeholder="Search the index…"
        aria-label="Search query"
        autoFocus={autoFocus}
        autoComplete="off"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
      />
      <button type="submit" aria-label="Search">→</button>
      {showList && (
        <ul id={listId} role="listbox" className="suggest">
          {items.map((s, i) => {
            // Bold the part the user hasn't typed yet, like big engines do.
            const same = s.toLowerCase().startsWith(typedNow) ? typed.length : 0;
            return (
              <li
                key={s}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === active}
                className={i === active ? "on" : ""}
                onMouseDown={(e) => { e.preventDefault(); go(s); }}
                onMouseEnter={() => setActive(i)}
              >
                <span className="glass" aria-hidden>⌕</span>
                <span>{s.slice(0, same)}<b>{s.slice(same)}</b></span>
              </li>
            );
          })}
        </ul>
      )}
    </form>
  );
}
