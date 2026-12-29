import { useRef, useState, type PointerEvent } from 'react';

export default function Scene() {
  const next = useRef(0);
  const [touch, setTouch] = useState<{ x: number; y: number; id: number }>();

  function trace(e: PointerEvent<HTMLDivElement>) {
    const hover = e.type === 'pointermove';
    if (hover && (e.pointerType !== 'mouse' || e.timeStamp < next.current)) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width;
    const y = (e.clientY - rect.top) / rect.height;
    if (!(y > .77 && y < .96 && x > .11 && x < .57)) return;
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    next.current = e.timeStamp + 2400;
    setTouch({ x, y, id: e.timeStamp });
  }

  return (
    <div className="scene" aria-hidden="true">
      <svg width="0" height="0">
        <filter id="silk" colorInterpolationFilters="sRGB">
          <feComponentTransfer>
            <feFuncR type="linear" slope="0.98" />
            <feFuncG type="linear" slope="1.05" />
            <feFuncB type="linear" slope="1.16" />
          </feComponentTransfer>
        </filter>
      </svg>
      <div className="painting" onPointerMove={trace} onPointerDown={trace}>
        <div className="wash sun" />
        <div className="wash moon" />
        <i className="drift" />
        <i className="glint" />
        {touch && (
          <span
            key={touch.id}
            className="ripple"
            style={{ left: touch.x * 100 + '%', top: touch.y * 100 + '%' }}
          />
        )}
      </div>
    </div>
  );
}
