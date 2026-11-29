import type { Shape } from "./data";

// Our own little robot faces. Shape gives each bot a silhouette you can spot at a glance.
const HEAD: Record<Shape, { x: number; y: number; w: number; h: number; r: number }> = {
  round: { x: 6, y: 9, w: 28, h: 25, r: 12.5 },
  square: { x: 7, y: 10, w: 26, h: 23, r: 6 },
  tall: { x: 9, y: 7, w: 22, h: 28, r: 9 },
  wide: { x: 4, y: 12, w: 32, h: 21, r: 9 },
};

export function Avatar({ color, shape, size = 36 }: { color: string; shape: Shape; size?: number }) {
  const h = HEAD[shape];
  const eyeY = h.y + h.h * 0.48;
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden>
      <line x1="20" y1={h.y} x2="20" y2={h.y - 4} stroke={color} strokeWidth="2" strokeLinecap="round" />
      <circle cx="20" cy={h.y - 5} r="2.2" fill={color} />
      <rect x={h.x} y={h.y} width={h.w} height={h.h} rx={h.r} fill={color} />
      <rect x={h.x + 4} y={eyeY - 5} width={h.w - 8} height="10" rx="5" fill="#fff" opacity="0.95" />
      <circle cx={20 - h.w * 0.16} cy={eyeY} r="2.3" fill="#1c1c24" />
      <circle cx={20 + h.w * 0.16} cy={eyeY} r="2.3" fill="#1c1c24" />
    </svg>
  );
}
