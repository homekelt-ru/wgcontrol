export default function Sparkline({
  points,
  width = 96,
  height = 30,
  color = "#38bdf8",
}: {
  points: [number, number][];
  width?: number;
  height?: number;
  color?: string;
}) {
  if (!points || points.length === 0) {
    return <div className="sparkline-empty">нет данных</div>;
  }
  const max = Math.max(1, ...points.map((p) => p[1]));
  const pad = 3;
  const w = width - pad * 2;
  const h = height - pad * 2;
  const xs = points.map((p) => p[0]);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const spanX = maxX - minX || 1;
  const coords = points.map(([x, y]) => {
    const px = pad + ((x - minX) / spanX) * w;
    const py = pad + h - (y / max) * h;
    return [px, py] as const;
  });
  const line = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${line} L${(pad + w).toFixed(1)},${(pad + h).toFixed(1)} L${pad},${(pad + h).toFixed(1)} Z`;
  const last = coords[coords.length - 1];
  return (
    <svg width={width} height={height} className="sparkline" viewBox={`0 0 ${width} ${height}`}>
      <path d={area} fill={color} opacity="0.14" />
      <path d={line} fill="none" stroke={color} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      {last && <circle cx={last[0]} cy={last[1]} r="2.2" fill={color} />}
    </svg>
  );
}
