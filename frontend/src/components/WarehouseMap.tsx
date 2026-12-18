import { useEffect, useRef } from "react";
import type { Cell, Robot, RobotStatus, Telemetry, WarehouseMap as MapData } from "../types";

export const STATUS_COLOR: Record<RobotStatus, string> = {
  IDLE: "#7d8b9c",
  BIDDING: "#c08bff",
  ASSIGNED: "#4cc2ff",
  MOVING: "#2fd6a1",
  PICKING: "#ffb02e",
  DELIVERING: "#5b8cff",
  CHARGING: "#e7e34e",
  FAILED: "#ff5470",
};

const PATH_COLORS = ["#2fd6a1", "#4cc2ff", "#ffb02e", "#c08bff", "#ff7ab6", "#9be15d"];

interface Props {
  map: WarehouseMap | null;
  frame: Telemetry | null;
  selected: string | null;
  onSelectRobot: (id: string | null) => void;
  placing: boolean;
  onPlaceObstacle: (cell: Cell) => void;
}
type WarehouseMap = MapData;

const key = (c: Cell) => `${c[0]},${c[1]}`;

interface Effect { x: number; y: number; t0: number; color: string; text: string }
interface Fx {
  trails: Record<string, { x: number; y: number; t: number }[]>;
  effects: Effect[];
  doneSeen: Set<string> | null;
  status: Record<string, RobotStatus>;
  carrying: Record<string, boolean>;
  lastTick: number;
  now: number;
}
const newFx = (): Fx => ({ trails: {}, effects: [], doneSeen: null, status: {}, carrying: {}, lastTick: -1, now: 0 });
const TRAIL_MS = 2600;
const EFFECT_MS = 1500;

/** Detects deliveries, pickups and failures between frames and spawns short-lived map effects. */
function updateFx(f: Telemetry | null, fx: Fx, now: number) {
  fx.now = now;
  if (!f) return;
  if (f.tick < fx.lastTick) Object.assign(fx, newFx(), { now });       // simulation was reset
  fx.lastTick = f.tick;
  const done = new Set(f.tasks.filter((t) => t.status === "DONE").map((t) => t.id));
  if (fx.doneSeen === null) {
    fx.doneSeen = done;                                                    // first frame: no flood of effects
  } else {
    for (const t of f.tasks) {
      if (t.status === "DONE" && !fx.doneSeen.has(t.id)) {
        fx.effects.push({ x: t.dropoff[0], y: t.dropoff[1], t0: now, color: "#2fd6a1", text: "+1 delivered" });
      }
    }
    fx.doneSeen = done;
  }
  for (const r of f.robots) {
    const prev = fx.status[r.id];
    if (prev !== undefined && prev !== "FAILED" && r.status === "FAILED") {
      fx.effects.push({ x: r.position[0], y: r.position[1], t0: now, color: "#ff5470", text: `${r.id} FAILED` });
    }
    const carrying = r.payload > 0;
    if (fx.carrying[r.id] === false && carrying) {
      fx.effects.push({ x: r.position[0], y: r.position[1], t0: now, color: "#ffb02e", text: "picked up" });
    }
    fx.status[r.id] = r.status;
    fx.carrying[r.id] = carrying;
  }
  fx.effects = fx.effects.filter((e) => now - e.t0 < EFFECT_MS);
}

export default function WarehouseMapView({ map, frame, selected, onSelectRobot, placing, onPlaceObstacle }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const display = useRef<Record<string, { x: number; y: number }>>({});
  const frameRef = useRef<Telemetry | null>(null);
  const sizeRef = useRef({ cell: 30, dpr: 1 });
  const propsRef = useRef({ map, selected });
  const fx = useRef<Fx>(newFx());

  frameRef.current = frame;
  propsRef.current = { map, selected };

  // responsive sizing
  useEffect(() => {
    const el = wrapRef.current;
    const cv = canvasRef.current;
    if (!el || !cv || !map) return;
    const resize = () => {
      const side = Math.max(240, Math.min(el.clientWidth, 760));
      const dpr = window.devicePixelRatio || 1;
      const cell = side / map.width;
      cv.width = Math.round(side * dpr);
      cv.height = Math.round(cell * map.height * dpr);
      cv.style.width = `${side}px`;
      cv.style.height = `${cell * map.height}px`;
      sizeRef.current = { cell, dpr };
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [map]);

  // render loop with smoothing
  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    const draw = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const cv = canvasRef.current;
      const { map: m, selected: sel } = propsRef.current;
      const f = frameRef.current;
      if (cv && m) {
        const ctx = cv.getContext("2d");
        updateFx(f, fx.current, now);
        if (ctx) paint(ctx, m, f, sel, display.current, sizeRef.current, dt, fx.current);
      }
      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, []);

  const handleClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!map) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const cell = rect.width / map.width;
    const cx = Math.floor((e.clientX - rect.left) / cell);
    const cy = Math.floor((e.clientY - rect.top) / cell);
    if (placing) {
      onPlaceObstacle([cx, cy]);
      return;
    }
    const hit = frame?.robots.find((r) => {
      const d = display.current[r.id] ?? { x: r.position[0], y: r.position[1] };
      return Math.abs(d.x + 0.5 - (e.clientX - rect.left) / cell) < 0.5 &&
             Math.abs(d.y + 0.5 - (e.clientY - rect.top) / cell) < 0.5;
    });
    onSelectRobot(hit ? hit.id : null);
  };

  return (
    <div className="map-wrap" ref={wrapRef}>
      <canvas
        ref={canvasRef}
        className={placing ? "map-canvas placing" : "map-canvas"}
        onClick={handleClick}
        role="img"
        aria-label="Warehouse floor map with six robots"
      />
      {!map && <div className="map-loading">Connecting to warehouse…</div>}
    </div>
  );
}

function paint(
  ctx: CanvasRenderingContext2D,
  map: MapData,
  f: Telemetry | null,
  selected: string | null,
  disp: Record<string, { x: number; y: number }>,
  size: { cell: number; dpr: number },
  dt: number,
  fx: Fx,
) {
  const { cell: C, dpr } = size;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = map.width * C;
  const H = map.height * C;
  ctx.fillStyle = "#0d1319";
  ctx.fillRect(0, 0, W, H);

  // floor grid
  ctx.strokeStyle = "rgba(120,150,180,0.08)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i <= map.width; i++) { ctx.moveTo(i * C, 0); ctx.lineTo(i * C, H); }
  for (let j = 0; j <= map.height; j++) { ctx.moveTo(0, j * C); ctx.lineTo(W, j * C); }
  ctx.stroke();

  const pad = Math.max(1, C * 0.06);
  const block = (c: Cell, fill: string, stroke?: string) => {
    ctx.fillStyle = fill;
    ctx.fillRect(c[0] * C + pad, c[1] * C + pad, C - 2 * pad, C - 2 * pad);
    if (stroke) { ctx.strokeStyle = stroke; ctx.strokeRect(c[0] * C + pad, c[1] * C + pad, C - 2 * pad, C - 2 * pad); }
  };
  const label = (c: Cell, text: string, color: string) => {
    ctx.fillStyle = color;
    ctx.font = `600 ${Math.max(8, C * 0.42)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, c[0] * C + C / 2, c[1] * C + C / 2 + 0.5);
  };

  map.shelves.forEach((c) => block(c, "#3a2f22", "#5b4630"));
  map.walls.forEach((c) => block(c, "#26303b", "#3a4757"));
  map.chargers.forEach((c) => { block(c, "#3a3714", "#8a8420"); label(c, "⚡", "#e7e34e"); });
  map.pickups.forEach((c) => { block(c, "#12392e", "#2fd6a1"); label(c, "P", "#2fd6a1"); });
  Object.entries(map.deliveries).forEach(([zone, cells]) =>
    cells.forEach((c) => { block(c, "#152a52", "#5b8cff"); label(c, zone, "#8fb0ff"); }));

  const obstacles = f ? f.obstacles : map.obstacles;
  obstacles.forEach((c) => {
    block(c, "#4a1620", "#ff5470");
    ctx.strokeStyle = "#ff5470";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(c[0] * C + pad * 2, c[1] * C + pad * 2);
    ctx.lineTo((c[0] + 1) * C - pad * 2, (c[1] + 1) * C - pad * 2);
    ctx.moveTo((c[0] + 1) * C - pad * 2, c[1] * C + pad * 2);
    ctx.lineTo(c[0] * C + pad * 2, (c[1] + 1) * C - pad * 2);
    ctx.stroke();
  });

  if (!f) return;

  // planned paths
  f.robots.forEach((r, i) => {
    if (!r.path.length || r.status === "FAILED") return;
    const color = PATH_COLORS[i % PATH_COLORS.length];
    const d = disp[r.id] ?? { x: r.position[0], y: r.position[1] };
    ctx.strokeStyle = color;
    ctx.globalAlpha = r.id === selected ? 0.95 : 0.45;
    ctx.lineWidth = r.id === selected ? 3 : 2;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo((d.x + 0.5) * C, (d.y + 0.5) * C);
    r.path.forEach((p) => ctx.lineTo((p[0] + 0.5) * C, (p[1] + 0.5) * C));
    ctx.stroke();
    ctx.setLineDash([]);
    const end = r.path[r.path.length - 1];
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc((end[0] + 0.5) * C, (end[1] + 0.5) * C, C * 0.12, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 1;
  });

  // fading motion trails (under the robots)
  f.robots.forEach((r, i) => {
    const pts = (fx.trails[r.id] ??= []).filter((p) => fx.now - p.t < TRAIL_MS);
    fx.trails[r.id] = pts;
    if (pts.length < 2) return;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = PATH_COLORS[i % PATH_COLORS.length];
    ctx.lineWidth = C * 0.16;
    for (let j = 1; j < pts.length; j++) {
      ctx.globalAlpha = 0.5 * (1 - (fx.now - pts[j].t) / TRAIL_MS);
      ctx.beginPath();
      ctx.moveTo((pts[j - 1].x + 0.5) * C, (pts[j - 1].y + 0.5) * C);
      ctx.lineTo((pts[j].x + 0.5) * C, (pts[j].y + 0.5) * C);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  });

  // robots (smoothed toward their authoritative cell)
  const k = 1 - Math.exp(-dt * 14);
  f.robots.forEach((r, i) => drawRobot(ctx, r, i, disp, k, C, r.id === selected));
  f.robots.forEach((r) => {
    const d = disp[r.id];
    const trail = fx.trails[r.id];
    const last = trail[trail.length - 1];
    if (d && (!last || Math.hypot(last.x - d.x, last.y - d.y) > 0.06)) trail.push({ x: d.x, y: d.y, t: fx.now });
  });

  // task label above a working robot
  ctx.font = `600 ${Math.max(8, C * 0.3)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
  ctx.textAlign = "center";
  ctx.textBaseline = "alphabetic";
  f.robots.forEach((r) => {
    const d = disp[r.id];
    if (!d || !r.current_task || r.status === "FAILED") return;
    ctx.fillStyle = "rgba(11,16,22,0.8)";
    const w = C * 1.05;
    ctx.fillRect((d.x + 0.5) * C - w / 2, d.y * C - C * 0.28, w, C * 0.3);
    ctx.fillStyle = "#dbe5ef";
    ctx.fillText(r.current_task, (d.x + 0.5) * C, d.y * C - C * 0.05);
  });

  // pulses + floating text for deliveries, pickups and failures
  fx.effects.forEach((e) => {
    const p = (fx.now - e.t0) / EFFECT_MS;
    ctx.globalAlpha = Math.max(0, 1 - p);
    ctx.strokeStyle = e.color;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc((e.x + 0.5) * C, (e.y + 0.5) * C, C * (0.35 + p * 1.1), 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = e.color;
    ctx.font = `700 ${Math.max(9, C * 0.38)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
    ctx.fillText(e.text, (e.x + 0.5) * C, (e.y - 0.4 - p * 0.9) * C);
    ctx.globalAlpha = 1;
  });
}

function drawRobot(
  ctx: CanvasRenderingContext2D, r: Robot, idx: number,
  disp: Record<string, { x: number; y: number }>, k: number, C: number, selected: boolean,
) {
  const d = (disp[r.id] ??= { x: r.position[0], y: r.position[1] });
  d.x += (r.position[0] - d.x) * k;
  d.y += (r.position[1] - d.y) * k;
  const cx = (d.x + 0.5) * C;
  const cy = (d.y + 0.5) * C;
  const s = C * 0.74;
  const color = STATUS_COLOR[r.status];
  const rad = s * 0.28;

  ctx.save();
  if (r.status === "FAILED") ctx.globalAlpha = 0.85;
  if (selected) { ctx.shadowColor = color; ctx.shadowBlur = 14; }
  ctx.fillStyle = "#0b1016";
  roundRect(ctx, cx - s / 2, cy - s / 2, s, s, rad);
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.strokeStyle = color;
  ctx.lineWidth = selected ? 3 : 2;
  roundRect(ctx, cx - s / 2, cy - s / 2, s, s, rad);
  ctx.stroke();

  // battery bar along the bottom
  const bw = s - 6;
  ctx.fillStyle = "rgba(255,255,255,0.12)";
  ctx.fillRect(cx - bw / 2, cy + s / 2 - 5, bw, 3);
  ctx.fillStyle = r.battery < 20 ? "#ff5470" : r.battery < 50 ? "#ffb02e" : "#2fd6a1";
  ctx.fillRect(cx - bw / 2, cy + s / 2 - 5, bw * Math.max(0, Math.min(1, r.battery / 100)), 3);

  ctx.fillStyle = color;
  ctx.font = `700 ${Math.max(8, C * 0.36)}px ui-monospace, SFMono-Regular, Menlo, monospace`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(r.id.slice(1), cx, cy - 1);

  if (r.payload > 0) {           // carried package
    ctx.fillStyle = "#ffb02e";
    ctx.fillRect(cx + s / 2 - 7, cy - s / 2 - 1, 7, 7);
  }
  if (r.status === "FAILED") {
    ctx.strokeStyle = "#ff5470";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx - s / 2, cy - s / 2); ctx.lineTo(cx + s / 2, cy + s / 2);
    ctx.moveTo(cx + s / 2, cy - s / 2); ctx.lineTo(cx - s / 2, cy + s / 2);
    ctx.stroke();
  }
  ctx.restore();
  void idx;
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

export { key as cellKey };
