<script lang="ts">
  import type { Price } from "./api";
  import { shortUnit } from "./colors";
  // Constraint → consequence readout for the Profiles rail, in two parts that sit
  // at opposite ends of the panel:
  //
  //   variant="headline"  the verdict — does anything survive at all, and is the
  //                       cloud dense enough here to show it. Belongs at the TOP,
  //                       above the rows it describes.
  //   variant="limits"    the per-lever consequences in words, at the bottom.
  //
  // There used to be a "N% of the space left" number here (a volume ratio,
  // measured two different ways depending on whether axes were hidden). It was
  // removed deliberately: the two worldviews disagreed in both directions, the
  // subset one was not monotone under hiding an axis, and a single headline
  // percentage read as a far more solid claim than a Monte-Carlo ratio over a
  // 9-D polytope actually is. What remains here is only what is exact (the LP
  // feasibility verdict) or plainly countable (how many sampled designs land in
  // the region, which is a statement about the CLOUD, not about the space).
  //
  // Both render unconditionally (with a placeholder when idle). A block that
  // appeared with the first constraint would change the panel's height, which
  // resizes the parallel-coords canvas and rebuilds every axis scale mid-drag.
  export type Consequence = {
    axis: string; kind: "force" | "include" | "limit"; text: string; mag: number;
  };
  /** How many of the sampled designs satisfy the current constraints. Used only
   *  to decide whether the cloud can resolve the region — NOT as a volume. */
  export type InRegion = { k: number; n: number };

  let {
    variant = "headline",
    consequences = null,
    inRegion = null,
    flexBusy = false,
    resampling = false,
    error = null,
    inCandidates = false,
    trustK = 200,
    selectedCount = null,
    selectionClearable = true,
    budgetNote = null,
    price = null,
    costUnit = "",
    onresample,
    onclearselection,
    onexport,
  }: {
    variant?: "headline" | "limits";
    consequences?: { infeasible: boolean; items: Consequence[] } | null;
    inRegion?: InRegion | null;
    flexBusy?: boolean;
    /** true while a region resample is in flight */
    resampling?: boolean;
    /** message from a failed resample, shown in place of the prompt */
    error?: string | null;
    /** the plot is showing designs generated inside the region, not the base cloud */
    inCandidates?: boolean;
    /** below this many in-region samples the cloud can't resolve the region */
    trustK?: number;
    /** rows currently selected — shown here rather than in a row of its own,
     *  which used to appear and disappear and resize the plot below it */
    selectedCount?: number | null;
    /** false when the count comes from the budget alone — there is nothing for a
     *  "clear" link to clear, and one that did nothing would read as broken */
    selectionClearable?: boolean;
    /** e.g. "within +2.0% of optimal" — replaces the idle "whole space" line,
     *  which is simply false once a cost ceiling is on */
    budgetNote?: string | null;
    /** what the current question costs: the cheapest design that satisfies it.
     *  An LP on the same body as the ranges, so the two are always in step. */
    price?: Price | null;
    costUnit?: string;
    onresample?: () => void;
    onclearselection?: () => void;
    /** download the selected designs */
    onexport?: () => void;
  } = $props();

  // The slot this renders into is a FIXED 38px (growing it re-pitches every
  // violin), which is a lead line plus one more. Six stacked sentences used to
  // go in and all but the first one and a half were clipped with no cue. So: the
  // two largest on one line, the rest counted, the full list on hover.
  const LIM_SHOWN = 2;

  /** Thousands separators, not SI suffixes: the unit already carries a magnitude
   *  prefix (M€), so "4.4k M€" reads as gibberish where "4,400 M€" does not. The
   *  figure shown is a DELTA over the optimum, so it stays five digits or fewer. */
  const fmtBig = (v: number) =>
    Math.abs(v) < 10 ? v.toFixed(1) : Math.round(v).toLocaleString();

  const underSampled = $derived(
    !!inRegion && inRegion.k < trustK && !consequences?.infeasible
    && !inCandidates);
</script>

{#if variant === "headline"}
  <div class="vol-head" class:busy={flexBusy}>
    <div class="vol-line">
      {#if !consequences}
        <span class="muted">
          {budgetNote ?? "whole space"} · drag along a row to narrow it
        </span>
      {:else if consequences.infeasible}
        <span class="cons-bad">✕ no feasible design under these constraints</span>
      {:else}
        <span class="ok" title="decided by a linear program on the polytope, not by whether samples happened to land in the region">✓ feasible designs remain</span>
      {/if}
      {#if selectedCount != null}
        <span class="sel">· {selectedCount.toLocaleString()} selected
          {#if selectionClearable}
            <button class="link" onclick={onclearselection}>clear</button>
          {/if}
          {#if onexport && selectedCount > 0}
            <button class="link" onclick={onexport}
                    title="download these {selectedCount.toLocaleString()} designs as CSV">csv</button>
          {/if}
        </span>
      {/if}
    </div>

    {#if error}
      <div class="note bad" title={error}>⚠ {error}</div>
    {:else if inCandidates}
      <div class="note muted" title="these designs were all generated inside the region, so they are not a uniform sample of the whole space">
        showing designs generated inside this region
      </div>
    {:else if underSampled}
      <!-- The FACT lives here, next to the verdict it qualifies; the ACTION moved
           to Settings → Budget. A button in this slot sat under the rule that
           closes the block and was all but invisible, and it is the one control
           here that changes what the cloud IS rather than what is shown. -->
      <div class="note muted"
           title="the base cloud is too sparse here to show this region's shape — Settings › Budget can resample inside it">
        only {inRegion!.k.toLocaleString()} of {inRegion!.n.toLocaleString()} designs land here
      </div>
    {/if}
  </div>
{:else}
  <div class="limits" class:busy={flexBusy}>
    <!-- The price of the question takes the lead line rather than a line of its
         own: "what does this cost" is the one consequence a decision-maker is
         guaranteed to ask, and the items below say what they are without a label
         over them. Keeping it to one line is what stops this fixed-height slot
         from clipping (see .lim-slot — growing it would re-pitch every violin).
         It reads as a premium over the optimum with the absolute second: the
         upstream cost figures are provisional, so the relative number is the one
         to trust. -->
    {#if consequences && !consequences.infeasible && consequences.items.length}
      {#if price?.feasible && price.premium != null}
        <div class="lim-lead price" class:free={(price.premium_pct ?? 0) < 0.005}>
          {#if (price.premium_pct ?? 0) < 0.005}
            this forces · costs nothing
          {:else}
            costs <strong>+{(price.premium_pct ?? 0).toFixed(2)}%</strong>
            <span class="abs">({fmtBig(price.delta ?? 0)} {shortUnit(costUnit)}) · forces</span>
          {/if}
        </div>
      {:else}
        <div class="lim-lead">this forces</div>
      {/if}
      <div class="lim-line" title={consequences.items.map((it) => it.text).join("\n")}>
        {#each consequences.items.slice(0, LIM_SHOWN) as it}
          <span class="lim {it.kind}">{it.text}</span>
        {/each}
        {#if consequences.items.length > LIM_SHOWN}
          <span class="more">+{consequences.items.length - LIM_SHOWN} more</span>
        {/if}
      </div>
    {:else if consequences && !consequences.infeasible}
      <div class="muted">
        {#if price?.feasible && (price.premium_pct ?? 0) >= 0.005}
          costs <strong class="price">+{(price.premium_pct ?? 0).toFixed(2)}%</strong>
          and forces nothing — you are paying for options, not decisions
        {:else}
          nothing is forced — this costs options, not decisions
        {/if}
      </div>
    {/if}
    <!-- deliberately blank when nothing is constrained: the headline at the top of
         the rail already says "whole space · drag along a row to narrow it", and
         two placeholders saying the same thing read as clutter. The slot keeps its
         fixed height either way — see .lim-slot. -->
  </div>
{/if}

<style>
  .vol-head, .limits { flex: none; transition: opacity 0.15s; }
  .vol-head.busy, .limits.busy { opacity: 0.6; }
  .muted { color: var(--muted); }

  .vol-line { display: flex; align-items: baseline; gap: 6px; font-size: 11px; }
  .ok { color: var(--muted); font-size: 11px; }
  .cons-bad { color: var(--warn); font-weight: 600; font-size: 12px; }
  .note { font-size: 10.5px; margin-top: 3px; line-height: 1.35; }
  .note.bad { color: var(--warn); }
  .sel { color: var(--muted); }
  .link { background: none; border: none; color: var(--accent); cursor: pointer; padding: 0 0 0 3px; text-decoration: underline; font-size: 10.5px; }
  .resample {
    display: block; margin-top: 4px; text-align: left; padding: 2px 9px;
    border-radius: 999px; font-size: 10.5px; line-height: 1.35;
    background: color-mix(in srgb, var(--accent) 12%, transparent); border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent);
    color: var(--accent); cursor: pointer;
  }
  .resample:disabled { opacity: 0.6; cursor: default; }

  /* wrapped sentences, not pills — in a rail the pills truncated */
  .limits { display: flex; flex-direction: column; gap: 2px; font-size: 10.5px; }
  .lim-lead {
    font-size: 9px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted);
  }
  /* the price line: amber like every other "this costs you something" mark, and
     it keeps its own line so a long absolute figure never pushes a consequence
     out of the slot */
  .price {
    color: var(--amber); text-transform: none; letter-spacing: 0;
    font-size: 10.5px; font-variant-numeric: tabular-nums;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .price strong { font-weight: 600; }
  .price .abs { color: var(--muted); }
  .price.free { color: var(--muted); }
  .lim-line {
    display: flex; gap: 10px; align-items: baseline; min-width: 0;
    white-space: nowrap; overflow: hidden;
  }
  .lim-line .lim:last-of-type { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .more { flex: none; color: var(--muted); }
  .lim { color: var(--fg); line-height: 1.35; padding-left: 7px; border-left: 2px solid var(--muted); flex: none; }
  .lim-line .lim:last-of-type { flex: 0 1 auto; }
  .lim.force, .lim.include { border-left-color: var(--amber); }
  .lim.limit { border-left-color: var(--limit); }
</style>
