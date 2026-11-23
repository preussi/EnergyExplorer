import { contours } from "d3-contour";
import type { DensityGrid } from "./api";

/** One filled band of a density: everything at or above `level` (0..1 of the
 *  peak). `d` is an SVG path in GRID units ([0, grid] on both axes, row 0 = the
 *  low end of y) — the caller places it with one affine transform. */
export interface DensityBand { d: string; level: number }

/** One pass of a small cross-shaped binomial blur, edge-clamped. */
function blur(a: Float64Array, g: number): Float64Array {
  const b = new Float64Array(a.length);
  for (let y = 0; y < g; y++) {
    const y0 = Math.max(0, y - 1), y1 = Math.min(g - 1, y + 1);
    for (let x = 0; x < g; x++) {
      const x0 = Math.max(0, x - 1), x1 = Math.min(g - 1, x + 1);
      b[y * g + x] = (4 * a[y * g + x] + a[y * g + x0] + a[y * g + x1]
                      + a[y0 * g + x] + a[y1 * g + x]) / 8;
    }
  }
  return b;
}

/** Smooth the grid WITHOUT bleeding it across the body's edge.
 *
 *  The body occupies only part of the grid, and outside it the density is a hard
 *  zero. A plain blur averages those zeros in, so the estimate sags all along
 *  the boundary — exactly where the eye reads the shape. Blurring the support
 *  mask the same way and dividing by it renormalises each cell by how much of
 *  its neighbourhood was actually inside (a boundary-corrected kernel). Six
 *  passes ≈ a Gaussian of 1.2 cells: enough to stop a near-flat density from
 *  contouring into blotches, small against a 64-cell extent. */
function smooth(v: Float64Array, g: number, passes = 6): Float64Array {
  let a: Float64Array = v;
  let m: Float64Array = Float64Array.from(v, (x) => (x > 0 ? 1 : 0));
  const inside = m;
  for (let p = 0; p < passes; p++) { a = blur(a, g); m = blur(m, g); }
  return a.map((x, i) => (inside[i] > 0 && m[i] > 1e-6 ? x / m[i] : 0));
}

/** Nested filled bands of a density grid. Each is drawn with a little of the
 *  same ink, so the stack darkens toward the mode — a filled-contour plot.
 *  Levels are fractions of the peak, evenly spaced: the bands then read as
 *  "at least 10% / 20% / … of the densest spot". */
export function densityBands(g: DensityGrid | null, n = 9): DensityBand[] {
  if (!g?.feasible || !g.values?.length) return [];
  const v = smooth(Float64Array.from(g.values), g.grid);
  let max = 0;
  for (const x of v) if (x > max) max = x;
  if (max <= 0) return [];
  const levels = Array.from({ length: n }, (_, i) => ((i + 0.6) / (n + 0.6)) * max);
  return contours().size([g.grid, g.grid]).thresholds(levels)(Array.from(v)).map((c, i) => ({
    level: levels[i] / max,
    d: c.coordinates
      .map((poly) => poly.map((ring) =>
        "M" + ring.map((p) => `${p[0].toFixed(2)},${p[1].toFixed(2)}`).join("L") + "Z").join(""))
      .join(""),
  })).filter((b) => b.d);
}

/** SVG transform taking grid units to pixels, given where the grid's extent
 *  lands on screen. */
export function gridTransform(
  g: DensityGrid, px: (x: number) => number, py: (y: number) => number,
): string {
  const ax = (px(g.x[1]) - px(g.x[0])) / g.grid, ay = (py(g.y[1]) - py(g.y[0])) / g.grid;
  return `matrix(${ax},0,0,${ay},${px(g.x[0])},${py(g.y[0])})`;
}
