import { useLayoutEffect, useRef, type ReactNode } from "react";
import { stage } from "../lib/stage";

interface PanelProps {
  id: string;
  title: string;
  note?: string;
  /** Starting position in CSS pixels, given the panel's measured size. */
  place: (w: number, h: number) => [number, number];
  order: number;
  children: ReactNode;
}

/** A floating module. Position, hover and grab all come from the stage's springs. */
export function Panel({ id, title, note, place, order, children }: PanelProps) {
  const ref = useRef<HTMLElement>(null);

  useLayoutEffect(
    () => stage.addPanel(id, ref.current!, place, order),
    // Placement only applies once; after that the panel is wherever you left it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [id],
  );

  return (
    <section
      ref={ref}
      className="panel"
      aria-label={title}
      onPointerDown={(e) => {
        if ((e.target as Element).closest("button, [data-air]")) return; // Controls handle themselves.
        if (e.button === 0 && stage.mouseDown(e.clientX, e.clientY)) e.currentTarget.setPointerCapture(e.pointerId);
      }}
    >
      <i className="ghost" />
      <i className="sheen" />
      <i className="scan" />
      <i className="corner tl" />
      <i className="corner tr" />
      <i className="corner bl" />
      <i className="corner br" />
      <header>
        <h2>{title}</h2>
        {note && <span className="mono dim">{note}</span>}
      </header>
      {children}
    </section>
  );
}
