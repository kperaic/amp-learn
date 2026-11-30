"use client";
import { useEffect, useId, useRef, useState } from "react";
import { messages } from "@/lib/i18n";
import type { Locale } from "@/lib/types";

export function ModuleDescription({ text, locale }: { text: string; locale: Locale }) {
  const t = messages(locale), id = useId(), paragraph = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);
  useEffect(() => {
    const element = paragraph.current;
    if (!element) return;
    let disposed = false;
    const measure = () => {
      if (!disposed) setOverflowing(expanded || element.scrollHeight > element.clientHeight + 1);
    };
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    void document.fonts.ready.then(measure);
    return () => { disposed = true; observer.disconnect(); };
  }, [expanded, text]);
  return (
    <div className="module-description-preview">
      <p ref={paragraph} id={id} className={`module-excerpt muted${expanded ? " is-expanded" : ""}`}>
        {text}
      </p>
      {overflowing && (
        <button type="button" className="module-description-toggle" aria-expanded={expanded} aria-controls={id}
          onClick={() => setExpanded((value) => !value)}>
          {expanded ? t.showLess : t.showMore}
        </button>
      )}
    </div>
  );
}
