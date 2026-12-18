import { useMemo } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  Handle,
  Position,
  MarkerType,
  type Node,
  type Edge,
  type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import dagre from '@dagrejs/dagre';
import type { GraphEdgePayload, GraphNodePayload } from '../lib/graph';

interface LocalMiniGraphProps {
  focusId: string;
  nodes: GraphNodePayload[];
  edges: GraphEdgePayload[];
  baseUrl: string;
}

import { edgeColors as EDGE_COLORS, edgeLabel, trustLabel } from '../lib/presentation';

function MiniNode({ data }: NodeProps) {
  const payload = data as unknown as GraphNodePayload & { isFocus: boolean };
  return (
    <div className={`rf-node-card type-${payload.entityType} ${payload.isFocus ? 'current-focus' : ''}`}>
      <Handle type="target" position={Position.Top} />
      <div className="spread">
        <span className="mono">{payload.id}</span>
        <span>{trustLabel(payload.trustTier, payload.hasAudit)}</span>
      </div>
      <strong>{payload.shortLabel}</strong>
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

const nodeTypes = { mini: MiniNode };

export default function LocalMiniGraph({ focusId, nodes, edges, baseUrl }: LocalMiniGraphProps) {
  const { flowNodes, flowEdges } = useMemo(() => {
    const g = new dagre.graphlib.Graph();
    g.setDefaultEdgeLabel(() => ({}));
    g.setGraph({ rankdir: 'TB', ranksep: 52, nodesep: 24, marginx: 10, marginy: 10 });

    for (const n of nodes) {
      g.setNode(n.id, { width: 190, height: 86 });
    }
    for (const e of edges) {
      g.setEdge(e.source, e.target);
    }
    dagre.layout(g);

    const rfNodes: Node[] = nodes.map((n) => {
      const pos = g.node(n.id);
      return {
        id: n.id,
        type: 'mini',
        position: { x: pos.x - 95, y: pos.y - 43 },
        data: { ...n, isFocus: n.id === focusId } as unknown as Record<string, unknown>,
      };
    });

    const rfEdges: Edge[] = edges.map((e) => {
      const color = EDGE_COLORS[e.relation] || '#64748b';
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        label: edgeLabel(e),
        type: 'smoothstep',
        style: { stroke: color, strokeWidth: 1.5 },
        labelStyle: { fill: color, fontSize: 10, fontWeight: 600 },
        labelBgStyle: { fill: '#ffffff', fillOpacity: 0.9 },
        markerEnd: { type: MarkerType.ArrowClosed, color, width: 13, height: 13 },
      };
    });

    return { flowNodes: rfNodes, flowEdges: rfEdges };
  }, [focusId, nodes, edges]);

  return (
    <div className="mini-graph">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        nodeTypes={nodeTypes}
        fitView
        minZoom={0.1}
        zoomOnScroll={false}
        preventScrolling={false}
        fitViewOptions={{ padding: 0.18 }}
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, node) => {
          const payload = node.data as unknown as GraphNodePayload;
          if (payload.id !== focusId && payload.url) {
            window.location.href = baseUrl.replace(/\/$/, '') + '/' + payload.url;
          }
        }}
      >
        <Controls showInteractive={false} />
        <Background color="#f1f5f9" gap={16} />
      </ReactFlow>
    </div>
  );
}
