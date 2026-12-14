import { useEffect, useRef, useState } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";

export interface ChartSeries {
  label: string;
  color: string;
  points: [number, number | null][];
}

export default function UPlotChart({
  series,
  height = 220,
  format = (v: number) => String(v),
  minY = 0,
}: {
  series: ChartSeries[];
  height?: number;
  format?: (value: number) => string;
  minY?: number;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<uPlot | null>(null);
  const [width, setWidth] = useState(600);
  const [themeTick, setThemeTick] = useState(0);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => setWidth(Math.max(200, el.clientWidth));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const observer = new MutationObserver(() => setThemeTick((t) => t + 1));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    if (chartRef.current) {
      chartRef.current.destroy();
      chartRef.current = null;
    }
    const xsSet = new Set<number>();
    series.forEach((s) => s.points.forEach((p) => xsSet.add(p[0])));
    const xs = Array.from(xsSet).sort((a, b) => a - b);
    if (xs.length === 0) return;

    const data: (number | null)[][] = [xs];
    for (const s of series) {
      const map = new Map<number, number | null>(s.points);
      data.push(xs.map((x) => (map.has(x) ? (map.get(x) as number | null) : null)));
    }

    const styles = getComputedStyle(document.documentElement);
    const cssVar = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
    const axisColor = cssVar("--chart-axis", "#7c879c");
    const gridColor = cssVar("--chart-grid", "rgba(148,163,184,0.10)");
    const ticksColor = cssVar("--chart-ticks", "rgba(148,163,184,0.18)");

    const opts: uPlot.Options = {
      width,
      height,
      padding: [12, 14, 0, 0],
      cursor: { drag: { x: false, y: false }, points: { show: false } },
      legend: { show: false },
      scales: {
        x: { time: true },
        y: { range: (_u, _min, max) => [minY, max <= 0 ? 1 : max * 1.15] },
      },
      axes: [
        {
          stroke: axisColor,
          font: "11px system-ui, sans-serif",
          grid: { stroke: gridColor },
          ticks: { stroke: ticksColor, width: 1 },
        },
        {
          stroke: axisColor,
          font: "11px system-ui, sans-serif",
          size: 76,
          grid: { stroke: gridColor },
          ticks: { stroke: ticksColor, width: 1 },
          values: (_u, vals) => vals.map((v) => format(v)),
        },
      ],
      series: [
        { label: "Время" },
        ...series.map((s) => ({
          label: s.label,
          stroke: s.color,
          width: 2,
          fill: `${s.color}18`,
          points: { show: false },
        })),
      ],
    };
    const chart = new uPlot(opts, data as unknown as uPlot.AlignedData, el);
    chartRef.current = chart;
    return () => {
      chart.destroy();
      if (chartRef.current === chart) chartRef.current = null;
    };
  }, [series, width, height, format, minY, themeTick]);

  const hasData = series.some((s) => s.points.length > 0);
  return (
    <div className="chart-wrap">
      <div className="chart-legend">
        {series.map((s) => (
          <span key={s.label} className="legend-item">
            <i style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>
      {hasData ? <div ref={containerRef} className="uplot-host" /> : <div className="chart-empty">Нет данных за выбранный период</div>}
    </div>
  );
}
