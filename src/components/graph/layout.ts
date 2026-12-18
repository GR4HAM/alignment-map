import type { Node } from '@xyflow/react';
import type { GraphNodePayload, GraphEdgePayload } from '../../lib/graph';
import { topic as prettyCluster } from '../../lib/presentation';

type EntityType = GraphNodePayload['entityType'];

// Below this zoom level, cards collapse to a large ID so they stay legible.
export const COMPACT_ZOOM = 0.55;

// ---- Layout constants -------------------------------------------------------
// Rows inside each cluster box, top to bottom: what's asked → what's claimed →
// what's tested → the evidence.
const TYPE_ORDER: EntityType[] = ['question', 'hypothesis', 'experiment', 'evidence'];
export const CARD_W: Record<EntityType, number> = {
  question: 245,
  hypothesis: 245,
  experiment: 235,
  evidence: 225,
};
export const ROW_H: Record<EntityType, number> = {
  question: 134,
  hypothesis: 158,
  experiment: 132,
  evidence: 120,
};
const SLOT_W = 268;
const MAX_COLS = 6;
// Keeps one-node clusters wide enough for their label.
const MIN_CLUSTER_COLS = 2;
const TIER_GAP = 34;
const PAD_X = 26;
const PAD_TOP = 56;
const PAD_BOTTOM = 22;
const CLUSTER_GAP = 56;
const MIN_SHELF_WIDTH = 3400;
interface LayoutResult {
  nodes: Node[];
  centers: Map<string, { x: number; y: number }>;
  bounds: { x: number; y: number; width: number; height: number } | null;
}

/**
 * Deterministic layout: one box per cluster, with fixed rows by entity type.
 * Within each row, nodes are ordered by the average position of their
 * neighbours (barycenter heuristic) to reduce edge crossings. Rows wider than
 * MAX_COLS wrap column-major so left-to-right order is preserved. Cluster boxes
 * are shelf-packed to keep the overall canvas roughly landscape.
 */
export function layoutByCluster(
  visible: GraphNodePayload[],
  edges: GraphEdgePayload[],
  showClusterBoxes: boolean,
): LayoutResult {
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, []);
    if (!adj.has(e.target)) adj.set(e.target, []);
    adj.get(e.source)!.push(e.target);
    adj.get(e.target)!.push(e.source);
  }

  const byCluster = new Map<string, GraphNodePayload[]>();
  for (const n of visible) {
    if (!byCluster.has(n.cluster)) byCluster.set(n.cluster, []);
    byCluster.get(n.cluster)!.push(n);
  }

  interface Block {
    cluster: string;
    count: number;
    w: number;
    h: number;
    x: number;
    y: number;
    placed: Array<{ node: GraphNodePayload; relX: number; relY: number }>;
  }

  const blocks: Block[] = [];

  for (const [cluster, members] of byCluster) {
    const tiers = new Map<EntityType, GraphNodePayload[]>();
    for (const t of TYPE_ORDER) {
      tiers.set(
        t,
        members.filter((n) => n.entityType === t).sort((a, b) => a.id.localeCompare(b.id)),
      );
    }

    const frac = new Map<string, number>();
    const assign = (list: GraphNodePayload[]) =>
      list.forEach((n, i) => frac.set(n.id, list.length === 1 ? 0.5 : i / (list.length - 1)));
    const reorder = (list: GraphNodePayload[]) =>
      list
        .map((n, i) => {
          let sum = 0;
          let cnt = 0;
          for (const m of adj.get(n.id) ?? []) {
            const f = frac.get(m);
            if (f !== undefined && m !== n.id) {
              sum += f;
              cnt += 1;
            }
          }
          const fallback = frac.get(n.id) ?? (list.length === 1 ? 0.5 : i / (list.length - 1));
          return { n, k: cnt ? sum / cnt : fallback };
        })
        .sort((a, b) => a.k - b.k || a.n.id.localeCompare(b.n.id))
        .map((x) => x.n);

    assign(tiers.get('hypothesis')!);
    for (let sweep = 0; sweep < 3; sweep += 1) {
      for (const t of TYPE_ORDER) {
        if (t === 'hypothesis') continue;
        const ordered = reorder(tiers.get(t)!);
        tiers.set(t, ordered);
        assign(ordered);
      }
      const hyps = reorder(tiers.get('hypothesis')!);
      tiers.set('hypothesis', hyps);
      assign(hyps);
    }

    // Grid placement per tier.
    const tierGrids: Array<{ t: EntityType; list: GraphNodePayload[]; rows: number; cols: number }> = [];
    for (const t of TYPE_ORDER) {
      const list = tiers.get(t)!;
      if (!list.length) continue;
      const rows = Math.ceil(list.length / MAX_COLS);
      const cols = Math.ceil(list.length / rows);
      tierGrids.push({ t, list, rows, cols });
    }

    const innerW = Math.max(MIN_CLUSTER_COLS * SLOT_W, ...tierGrids.map((g) => g.cols * SLOT_W));
    const placed: Block['placed'] = [];
    let y = PAD_TOP;
    tierGrids.forEach((g, gi) => {
      const offsetX = (innerW - g.cols * SLOT_W) / 2;
      g.list.forEach((node, i) => {
        const col = Math.floor(i / g.rows);
        const row = i % g.rows;
        const cx = PAD_X + offsetX + col * SLOT_W + SLOT_W / 2;
        placed.push({ node, relX: cx - CARD_W[g.t] / 2, relY: y + row * ROW_H[g.t] });
      });
      y += g.rows * ROW_H[g.t];
      if (gi < tierGrids.length - 1) y += TIER_GAP;
    });

    blocks.push({
      cluster,
      count: members.length,
      w: innerW + PAD_X * 2,
      h: y + PAD_BOTTOM,
      x: 0,
      y: 0,
      placed,
    });
  }

  // Shelf-pack cluster boxes, largest first.
  blocks.sort((a, b) => b.count - a.count || a.cluster.localeCompare(b.cluster));
  const maxShelf = Math.max(MIN_SHELF_WIDTH, ...blocks.map((b) => b.w));
  let sx = 0;
  let sy = 0;
  let shelfH = 0;
  for (const b of blocks) {
    if (sx > 0 && sx + b.w > maxShelf) {
      sx = 0;
      sy += shelfH + CLUSTER_GAP;
      shelfH = 0;
    }
    b.x = sx;
    b.y = sy;
    sx += b.w + CLUSTER_GAP;
    shelfH = Math.max(shelfH, b.h);
  }

  const rfNodes: Node[] = [];
  const centers = new Map<string, { x: number; y: number }>();
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const b of blocks) {
    minX = Math.min(minX, b.x);
    minY = Math.min(minY, b.y);
    maxX = Math.max(maxX, b.x + b.w);
    maxY = Math.max(maxY, b.y + b.h);
    if (showClusterBoxes) {
      rfNodes.push({
        id: `cluster:${b.cluster}`,
        type: 'cluster',
        position: { x: b.x, y: b.y },
        data: { label: prettyCluster(b.cluster), count: b.count },
        style: { width: b.w, height: b.h },
        initialWidth: b.w,
        initialHeight: b.h,
        selectable: false,
        draggable: false,
        focusable: false,
        zIndex: -1,
      });
    }
  }

  for (const b of blocks) {
    for (const p of b.placed) {
      const x = b.x + p.relX;
      const y = b.y + p.relY;
      centers.set(p.node.id, {
        x: x + CARD_W[p.node.entityType] / 2,
        y: y + ROW_H[p.node.entityType] / 2,
      });
      rfNodes.push({
        id: p.node.id,
        type: 'academic',
        position: { x, y },
        // Initial sizes let the minimap draw nodes (this graph is controlled
        // without onNodesChange, so measured sizes never reach user nodes).
        initialWidth: CARD_W[p.node.entityType],
        initialHeight: ROW_H[p.node.entityType] - 28,
        data: p.node as unknown as Record<string, unknown>,
      });
    }
  }

  return {
    nodes: rfNodes,
    centers,
    bounds: blocks.length ? { x: minX, y: minY, width: maxX - minX, height: maxY - minY } : null,
  };
}
