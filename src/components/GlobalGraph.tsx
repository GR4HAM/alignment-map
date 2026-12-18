import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  MarkerType,
  type Edge,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { GraphEdgePayload, GraphNodePayload } from '../lib/graph';

interface GlobalGraphProps {
  nodes: GraphNodePayload[];
  edges: GraphEdgePayload[];
  clusters: string[];
  baseUrl: string;
}

import { layoutByCluster, COMPACT_ZOOM } from './graph/layout';
import { nodeTypes } from './graph/Nodes';
import { GraphDrawer } from './graph/GraphDrawer';
import { topic as prettyCluster, edgeColors as EDGE_COLORS, edgeLabel, reviewKey } from '../lib/presentation';

export default function GlobalGraph({ nodes, edges, clusters, baseUrl }: GlobalGraphProps) {
  const [scope, setScope] = useState(() => {
    const focus = new URLSearchParams(location.search).get('focus');
    const question = new URLSearchParams(location.search).get('question');
    if (nodes.some((n) => n.entityType === 'question' && n.id === question)) return question!;
    return focus
      ? 'all'
      : (nodes
          .filter((n) => n.entityType === 'question')
          .map((n) => n.id)
          .sort()[0] ?? 'all');
  });
  const [showHypotheses, setShowHypotheses] = useState(true);
  const [showEvidence, setShowEvidence] = useState(false);
  const [showExperiments, setShowExperiments] = useState(true);
  const [showQuestions, setShowQuestions] = useState(true);
  const [clusterFilter, setClusterFilter] = useState<string>('all');
  const [tierFilter, setTierFilter] = useState<string>('all');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [focusNonce, setFocusNonce] = useState(0);
  const pendingFocusRef = useRef<string | null>(null);
  const [rfInstance, setRfInstance] = useState<ReactFlowInstance | null>(null);
  const [zoomedOut, setZoomedOut] = useState(false);

  // The default view follows a single question through its claims to relevant findings.
  const scopeIds = useMemo(() => {
    if (scope === 'all') return null;
    const ids = new Set([scope]);
    edges.filter((e) => e.source === scope).forEach((e) => ids.add(e.target));
    const claims = new Set(ids);
    for (const edge of edges) {
      if (claims.has(edge.target) && ['experiment', 'evidence'].includes(edge.category)) ids.add(edge.source);
    }
    return ids;
  }, [scope, edges]);

  // Nodes matching the cluster/trust filters, before layer toggles are applied.
  // Layer chip counts are derived from this so they reflect the current scope.
  const scopedNodes = useMemo(
    () =>
      nodes.filter((n) => {
        if (scopeIds && !scopeIds.has(n.id)) return false;
        if (clusterFilter !== 'all' && n.cluster !== clusterFilter) return false;
        if (tierFilter !== 'all' && reviewKey(n.trustTier, n.hasAudit) !== tierFilter) return false;
        return true;
      }),
    [nodes, clusterFilter, tierFilter, scopeIds],
  );

  const layerCounts = useMemo(() => {
    const counts = { hypothesis: 0, evidence: 0, experiment: 0, question: 0 };
    for (const n of scopedNodes) {
      if (n.entityType in counts) counts[n.entityType as keyof typeof counts] += 1;
    }
    return counts;
  }, [scopedNodes]);

  // Layout depends only on what is visible, not on selection/hover, so
  // clicking a node never reshuffles the graph.
  const { layout, visibleEdges, visibleIds } = useMemo(() => {
    const visibleNodes = scopedNodes.filter((n) => {
      if (n.entityType === 'hypothesis' && !showHypotheses) return false;
      if (n.entityType === 'evidence' && !showEvidence) return false;
      if (n.entityType === 'experiment' && !showExperiments) return false;
      if (n.entityType === 'question' && !showQuestions) return false;
      return true;
    });
    const ids = new Set(visibleNodes.map((n) => n.id));
    const vEdges = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
    const clusterCount = new Set(visibleNodes.map((n) => n.cluster)).size;
    return {
      layout: layoutByCluster(visibleNodes, vEdges, clusterCount > 1),
      visibleEdges: vEdges,
      visibleIds: ids,
    };
  }, [scopedNodes, edges, showHypotheses, showEvidence, showExperiments, showQuestions]);

  // Fit to the whole layout when it changes, or centre on a searched-for node.
  // The first fit is instant so the page never opens on an un-fitted view.
  const hasFitRef = useRef(false);
  useEffect(() => {
    if (!rfInstance) return;
    const raf = requestAnimationFrame(() => {
      const duration = hasFitRef.current && !matchMedia('(prefers-reduced-motion: reduce)').matches ? 260 : 0;
      hasFitRef.current = true;
      const target = pendingFocusRef.current;
      const center = target ? layout.centers.get(target) : undefined;
      if (center) {
        pendingFocusRef.current = null;
        rfInstance.setCenter(
          center.x + (innerWidth > 800 ? 180 : 0),
          center.y + (innerWidth <= 650 ? 130 : 0),
          { zoom: 1, duration },
        );
      } else if (layout.bounds) {
        rfInstance.fitBounds(layout.bounds, { padding: 0.06, duration });
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [rfInstance, layout, focusNonce]);

  const focusActive = selectedId !== null && visibleIds.has(selectedId);

  const focusSet = useMemo(() => {
    if (!focusActive || !selectedId) return null;
    const s = new Set<string>([selectedId]);
    for (const e of visibleEdges) {
      if (e.source === selectedId) s.add(e.target);
      if (e.target === selectedId) s.add(e.source);
    }
    return s;
  }, [focusActive, selectedId, visibleEdges]);

  const flowNodes = useMemo(
    () =>
      layout.nodes.map((n) => {
        if (n.type !== 'academic') return n;
        return {
          ...n,
          selected: n.id === selectedId,
          className: focusSet && !focusSet.has(n.id) ? 'rf-dimmed' : undefined,
        };
      }),
    [layout, selectedId, focusSet],
  );

  const labelAnchor = hoveredNodeId ?? (focusActive ? selectedId : null);

  const flowEdges: Edge[] = useMemo(
    () =>
      visibleEdges.map((e) => {
        const color = EDGE_COLORS[e.relation] || '#64748b';
        const isDashed =
          e.relation === 'competes_for_decision' ||
          e.relation === 'conflicts_with';
        const touchesAnchor = labelAnchor !== null && (e.source === labelAnchor || e.target === labelAnchor);
        const showLabel = touchesAnchor || e.id === hoveredEdgeId;
        const inFocus = !focusActive || e.source === selectedId || e.target === selectedId;
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          label: showLabel ? (e.humanLocked ? `${edgeLabel(e)} 🔒` : edgeLabel(e)) : undefined,
          type: 'smoothstep',
          animated: false,
          zIndex: showLabel ? 1 : 0,
          style: {
            stroke: color,
            strokeWidth: showLabel ? 2.4 : e.category === 'hypothesis' ? 2 : 1.6,
            strokeDasharray: isDashed ? '5 4' : undefined,
            opacity: inFocus ? 1 : 0.1,
            transition: 'opacity 0.15s ease',
          },
          labelStyle: {
            fill: color,
            fontSize: zoomedOut ? 30 : 11,
            fontWeight: 600,
            fontFamily: 'var(--font-sans)',
          },
          labelBgStyle: {
            fill: '#ffffff',
            fillOpacity: 0.92,
          },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color,
            width: 16,
            height: 16,
          },
        };
      }),
    [visibleEdges, labelAnchor, hoveredEdgeId, focusActive, selectedId, zoomedOut],
  );

  const searchMatches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return nodes
      .filter(
        (n) =>
          n.id.toLowerCase().includes(q) ||
          n.shortLabel.toLowerCase().includes(q) ||
          n.title.toLowerCase().includes(q),
      )
      .sort((a, b) => {
        const aId = a.id.toLowerCase().startsWith(q) ? 0 : 1;
        const bId = b.id.toLowerCase().startsWith(q) ? 0 : 1;
        return aId - bId || a.id.localeCompare(b.id);
      })
      .slice(0, 8);
  }, [nodes, query]);

  function jumpTo(n: GraphNodePayload) {
    if (scopeIds && !scopeIds.has(n.id)) setScope('all');
    // Relax any filter that would hide the node, then select and centre it.
    if (clusterFilter !== 'all' && n.cluster !== clusterFilter) setClusterFilter('all');
    if (tierFilter !== 'all' && reviewKey(n.trustTier, n.hasAudit) !== tierFilter) setTierFilter('all');
    if (n.entityType === 'hypothesis') setShowHypotheses(true);
    if (n.entityType === 'evidence') setShowEvidence(true);
    if (n.entityType === 'experiment') setShowExperiments(true);
    if (n.entityType === 'question') setShowQuestions(true);
    setSelectedId(n.id);
    pendingFocusRef.current = n.id;
    setFocusNonce((v) => v + 1);
    setQuery('');
    setSearchOpen(false);
  }

  useEffect(() => {
    const id = new URLSearchParams(location.search).get('focus');
    const target = nodes.find((n) => n.id === id);
    if (target) jumpTo(target);
  }, [nodes]);
  useEffect(() => {
    if (selectedId && !visibleIds.has(selectedId)) setSelectedId(null);
  }, [visibleIds, selectedId]);

  const selectedNode = useMemo(() => nodes.find((n) => n.id === selectedId) || null, [nodes, selectedId]);

  const selectedEdges = useMemo(() => {
    if (!selectedId) return [];
    return edges.filter((e) => e.source === selectedId || e.target === selectedId);
  }, [edges, selectedId]);

  return (
    <div
      className="graph-shell"
      onKeyDown={(e) => {
        if (e.key === 'Escape') setSelectedId(null);
        if (e.key === 'Enter' && e.target instanceof Element) {
          const id = e.target.closest('.react-flow__node')?.getAttribute('data-id');
          const node = nodes.find((n) => n.id === id);
          if (node) jumpTo(node);
        }
      }}
    >
      <div className="graph-toolbar">
        <div className="graph-toolbar-group scope">
          <select
            aria-label="Map scope"
            value={scope}
            onChange={(e) => {
              setScope(e.target.value);
              setClusterFilter('all');
              setTierFilter('all');
              setSelectedId(null);
              setShowQuestions(true);
              setShowHypotheses(true);
              setShowExperiments(true);
              setShowEvidence(false);
            }}
          >
            <option value="all">Entire network</option>
            {nodes
              .filter((n) => n.entityType === 'question')
              .sort((a, b) => a.id.localeCompare(b.id))
              .map((n) => (
                <option key={n.id} value={n.id}>
                  {n.shortLabel}
                </option>
              ))}
          </select>
          {scope !== 'all' && (
            <button
              className="text-link"
              onClick={() => {
                setScope('all');
                setTierFilter('all');
                setClusterFilter('all');
                setSelectedId(null);
              }}
            >
              Show entire network
            </button>
          )}
        </div>
        <div className="graph-toolbar-group">
          <span style={{ fontWeight: 600, color: 'var(--ink)' }}>Layers:</span>
          <button
            type="button"
            className={`toggle-chip ${showHypotheses ? 'active' : ''}`}
            aria-pressed={showHypotheses}
            onClick={() => setShowHypotheses((v) => !v)}
          >
            Hypotheses ({layerCounts.hypothesis})
          </button>
          <button
            type="button"
            className={`toggle-chip ${showEvidence ? 'active' : ''}`}
            aria-pressed={showEvidence}
            onClick={() => setShowEvidence((v) => !v)}
          >
            Evidence ({layerCounts.evidence})
          </button>
          <button
            type="button"
            className={`toggle-chip ${showExperiments ? 'active' : ''}`}
            aria-pressed={showExperiments}
            onClick={() => setShowExperiments((v) => !v)}
          >
            Experiments ({layerCounts.experiment})
          </button>
          <button
            type="button"
            className={`toggle-chip ${showQuestions ? 'active' : ''}`}
            aria-pressed={showQuestions}
            onClick={() => setShowQuestions((v) => !v)}
          >
            Questions ({layerCounts.question})
          </button>
        </div>

        <div className="graph-toolbar-group">
          <div className="graph-search">
            <input
              type="search"
              value={query}
              placeholder="Search ID or title…"
              aria-label="Search nodes"
              onChange={(e) => {
                setQuery(e.target.value);
                setSearchOpen(true);
              }}
              onFocus={() => setSearchOpen(true)}
              onBlur={() => setTimeout(() => setSearchOpen(false), 120)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && searchMatches[0]) jumpTo(searchMatches[0]);
                if (e.key === 'Escape') {
                  setQuery('');
                  setSearchOpen(false);
                }
              }}
            />
            {searchOpen && query.trim() && (
              <ul className="graph-search-results" role="listbox">
                {searchMatches.length === 0 && <li className="graph-search-empty">No matches</li>}
                {searchMatches.map((n) => (
                  <li key={n.id}>
                    <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => jumpTo(n)}>
                      <strong className="mono">{n.id}</strong>
                      <span>{n.shortLabel}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <label>
            <span style={{ color: 'var(--ink-muted)' }}>Cluster:</span>
            <select
              value={clusterFilter}
              onChange={(e) => {
                setScope('all');
                setClusterFilter(e.target.value);
              }}
            >
              <option value="all">All clusters</option>
              {clusters.map((c) => (
                <option key={c} value={c}>
                  {prettyCluster(c)}
                </option>
              ))}
            </select>
          </label>

          <label>
            <span style={{ color: 'var(--ink-muted)' }}>Trust:</span>
            <select value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
              <option value="all">All tiers</option>
              <option value="2">Tier 2 · Human Verified</option>
              <option value="unrecorded">Tier 1 · Review pending</option>
              <option value="1">Tier 1 · AI Cross-Checked</option>
              <option value="3">Tier 3 · Disputed</option>
            </select>
          </label>
        </div>
      </div>

      <div className="graph-canvas-wrap">
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={nodeTypes}
          onInit={setRfInstance}
          onMove={(_, vp) => setZoomedOut(vp.zoom < COMPACT_ZOOM)}
          minZoom={0.08}
          maxZoom={1.75}
          onNodeClick={(_, node) => {
            if (node.type === 'academic') jumpTo(node.data as unknown as GraphNodePayload);
          }}
          onNodeMouseEnter={(_, node) => {
            if (node.type === 'academic') setHoveredNodeId(node.id);
          }}
          onNodeMouseLeave={() => setHoveredNodeId(null)}
          onEdgeMouseEnter={(_, edge) => setHoveredEdgeId(edge.id)}
          onEdgeMouseLeave={() => setHoveredEdgeId(null)}
          onPaneClick={() => setSelectedId(null)}
          nodesDraggable={false}
          nodesConnectable={false}
        >
          <Background color="#e5e7eb" gap={20} />
          <Controls showInteractive={false} />
          {scope === 'all' && (
            <MiniMap
              nodeColor={(n) => {
                if (n.type === 'cluster') return 'transparent';
                const p = n.data as unknown as GraphNodePayload;

                if (p.entityType === 'evidence') return '#0284c7';
                if (p.entityType === 'experiment') return 'var(--supports)';
                if (p.entityType === 'question') return 'var(--accent)';
                return '#64748b';
              }}
              nodeStrokeColor={(n) => (n.type === 'cluster' ? '#cbd5e1' : 'transparent')}
              style={{ border: '1px solid var(--border)', borderRadius: 6 }}
            />
          )}
        </ReactFlow>

        {flowNodes.length === 0 && (
          <div
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              pointerEvents: 'none',
              color: 'var(--ink-muted)',
              fontSize: '0.92rem',
              textAlign: 'center',
              padding: '1rem',
            }}
          >
            No nodes match the current layer, cluster, and trust filters.
          </div>
        )}

        {selectedNode && (
          <GraphDrawer
            key={selectedNode.id}
            node={selectedNode}
            edges={selectedEdges}
            nodes={nodes}
            baseUrl={baseUrl}
            jumpTo={jumpTo}
            close={() => setSelectedId(null)}
          />
        )}
      </div>
      <div className="graph-legend row">
        <span className="badge">Hypothesis</span>
        <span className="badge badge-question">Question</span>
        <span className="badge badge-experiment">Experiment</span>
        <span className="badge badge-evidence">Paper</span>
        <span style={{ color: EDGE_COLORS.supports }}>━━ supports</span>
        <span style={{ color: EDGE_COLORS.challenges }}>━━ challenges</span>
        <span style={{ color: EDGE_COLORS.competes_for_decision }}>┅┅ competes</span>
        <span>━━ refines / depends on</span>
        <span style={{ color: EDGE_COLORS.tests }}>━━ tests / distinguishes</span>
      </div>
      <p className="graph-help">
        Select a record to see its connections. Hover over a line to read the relationship. Scroll to zoom.
      </p>
    </div>
  );
}
