<script lang="ts">
  // Small star/radar plot of one design's 9 technology values, normalized
  // against the full-space per-technology ranges so glyphs are comparable.
  let {
    values = [],
    ranges = [],
    labels = [],
    color = "#7adfff",
    size = 108,
    showLabels = true,
  }: {
    values: number[]; // 9 technology values (physical units)
    ranges: { min: number; max: number }[]; // per-technology full-space range
    labels: string[]; // short names, same order
    color?: string;
    size?: number; // diameter of the web itself; the labels add a margin around it
    showLabels?: boolean;
  } = $props();

  // The labels sit OUTSIDE the web, so the svg grows by a margin rather than the
  // web shrinking: wide left/right (a name runs outward from its spoke end), thin
  // top/bottom (one line of text).
  const LABEL_MAX = 9; // chars; the full name stays in the tooltip
  const padX = $derived(showLabels ? 44 : 0);
  const padY = $derived(showLabels ? 10 : 0);
  const w = $derived(size + 2 * padX);
  const h = $derived(size + 2 * padY);
  const cx = $derived(w / 2);
  const cy = $derived(h / 2);
  const r = $derived(size / 2 - (showLabels ? 6 : 10));

  const angle = (i: number) => (i / values.length) * 2 * Math.PI - Math.PI / 2;
  const clip = (s: string) =>
    s.length > LABEL_MAX ? s.slice(0, LABEL_MAX - 1) + "…" : s;
  // Past ~12 spokes neighbouring names collide, so label every k-th one; the
  // rest keep their tooltip.
  const labelStep = $derived(Math.max(1, Math.ceil(values.length / 12)));
  function labelAt(i: number) {
    const a = angle(i), c = Math.cos(a), s = Math.sin(a);
    return {
      x: cx + c * (r + 6),
      y: cy + s * (r + 6) + s * 4, // nudge top/bottom names clear of the ring
      anchor: Math.abs(c) < 0.15 ? "middle" : c > 0 ? "start" : "end",
    };
  }

  function norm(i: number): number {
    const rg = ranges[i];
    if (!rg) return 0;
    const t = (values[i] - rg.min) / (rg.max - rg.min || 1);
    return Math.max(0.04, Math.min(1, t)); // floor so 0 is still visible
  }
  function vertex(i: number, t: number): [number, number] {
    const a = angle(i);
    return [cx + Math.cos(a) * r * t, cy + Math.sin(a) * r * t];
  }
  const polygon = $derived(
    values.map((_, i) => vertex(i, norm(i)).join(",")).join(" "),
  );
</script>

<svg width={w} height={h} viewBox="0 0 {w} {h}">
  <!-- grid rings -->
  {#each [0.33, 0.66, 1] as t}
    <polygon
      points={values.map((_, i) => vertex(i, t).join(",")).join(" ")}
      class="ring"
    />
  {/each}
  <!-- spokes -->
  {#each values as _, i}
    <line x1={cx} y1={cy} x2={vertex(i, 1)[0]} y2={vertex(i, 1)[1]} class="spoke">
      <title>{labels[i]}: {values[i]?.toPrecision(4)}</title>
    </line>
  {/each}
  <!-- the design -->
  <polygon points={polygon} fill={color} fill-opacity="0.22" stroke={color} stroke-width="1.6" />
  {#each values as _, i}
    <circle cx={vertex(i, norm(i))[0]} cy={vertex(i, norm(i))[1]} r="2" fill={color}>
      <title>{labels[i]}: {values[i]?.toPrecision(4)}</title>
    </circle>
  {/each}
  <!-- axis names at the spoke ends -->
  {#if showLabels}
    {#each values as _, i}
      {#if i % labelStep === 0 && labels[i]}
        {@const l = labelAt(i)}
        <text x={l.x} y={l.y} text-anchor={l.anchor} dominant-baseline="central" class="axis-label">
          {clip(labels[i])}
          <title>{labels[i]}: {values[i]?.toPrecision(4)}</title>
        </text>
      {/if}
    {/each}
  {/if}
</svg>

<style>
  /* --grid, not --s-09: the scrims are SURFACE washes, and at their alpha a
     hairline on white came out at ~1.08:1, i.e. the whole web vanished in light
     mode. --grid is the token for chart scaffolding and is tuned per theme. */
  .ring { fill: none; stroke: var(--grid); }
  .spoke { stroke: var(--grid); }
  .axis-label { fill: var(--muted); font-size: 9px; }
</style>
