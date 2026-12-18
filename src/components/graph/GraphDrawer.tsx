import type { GraphNodePayload, GraphEdgePayload } from '../../lib/graph';
import { edgeColors, edgeLabel, reviewMeta, topic, trustLabel } from '../../lib/presentation';
import { X } from 'lucide-react';

interface Props {
  node: GraphNodePayload;
  edges: GraphEdgePayload[];
  nodes: GraphNodePayload[];
  baseUrl: string;
  jumpTo: (n: GraphNodePayload) => void;
  close: () => void;
}

export function GraphDrawer({ node, edges, nodes, baseUrl, jumpTo, close }: Props) {
  return (
    <aside className="graph-drawer" aria-label="Node summary">
      <div className="spread">
        <span className="mono">{node.id}</span>
        <span className={'badge badge-' + reviewMeta(node.trustTier, node.hasAudit).cssKey}>
          {trustLabel(node.trustTier, node.hasAudit)}
        </span>
        <button onClick={close} aria-label="Close drawer">
          <X size={20} />
        </button>
      </div>
      <h3>{node.title}</h3>
      <div className="meta">
        {topic(node.cluster)} · {node.status.replaceAll('_', ' ')}
      </div>
      {node.summary !== node.title && <p>{node.summary}</p>}
      <a className="btn btn-primary" href={baseUrl.replace(/\/$/, '') + '/' + node.url}>
        Open full page →
      </a>
      <strong>Direct connections ({edges.length})</strong>
      {edges.map((edge) => {
        const outgoing = edge.source === node.id;
        const other = nodes.find((n) => n.id === (outgoing ? edge.target : edge.source))!;
        return (
          <button key={edge.id} className="related" onClick={() => jumpTo(other)}>
            <div style={{ color: edgeColors[edge.relation] }}>
              {outgoing ? '→' : '←'} {edgeLabel(edge)} {edge.humanLocked ? '· locked' : ''}
            </div>
            <span className="mono">{other.id}</span> · {other.shortLabel}
          </button>
        );
      })}
    </aside>
  );
}
