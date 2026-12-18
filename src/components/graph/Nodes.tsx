import { Handle, Position, useStore, type NodeProps } from '@xyflow/react';
import type { GraphNodePayload } from '../../lib/graph';
import { trustLabel } from '../../lib/presentation';
import { COMPACT_ZOOM, CARD_W, ROW_H } from './layout';

function AcademicNode({ data, selected }: NodeProps) {
  const n = data as unknown as GraphNodePayload;
  const compact = useStore((s) => s.transform[2] < COMPACT_ZOOM);
  const type = n.status === 'stub' ? 'stub' : n.entityType;
  const c = n.counts;
  return (
    <div
      className={[
        'rf-node-card',
        'type-' + type,
        selected && 'selected',
        compact && 'compact',
        n.trustTier === 2 && 'tier-2',
      ]
        .filter(Boolean)
        .join(' ')}
      style={{ width: CARD_W[n.entityType], height: ROW_H[n.entityType] - 24 }}
      title={n.id + ' · ' + n.title}
    >
      <Handle type="target" position={Position.Top} />
      {compact ? (
        <span className="rf-compact-id">{n.id}</span>
      ) : (
        <>
          <div className="spread">
            <span className="mono">{n.id}</span>
            <small>
              {type === 'stub' ? 'Stub · Seeking maintainer' : trustLabel(n.trustTier, n.hasAudit)}
            </small>
          </div>
          <strong>{n.shortLabel}</strong>
          {c && type !== 'stub' && (
            <div className="rf-counts">
              {c.supports > 0 && <span className="badge-supports">{c.supports} direct support</span>}
              {c.challenges > 0 && <span className="badge-challenges">{c.challenges} direct challenge</span>}
              {c.experiments > 0 && <span>{c.experiments} exp.</span>}
            </div>
          )}
        </>
      )}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

function ClusterNode({ data }: NodeProps) {
  const { label, count } = data as { label: string; count: number };
  const compact = useStore((s) => s.transform[2] < COMPACT_ZOOM);
  return (
    <div className={`rf-cluster-box ${compact ? 'compact' : ''}`}>
      <span className="rf-cluster-label">
        {label}
        {!compact && <span className="rf-cluster-count"> · {count}</span>}
      </span>
    </div>
  );
}

export const nodeTypes = { academic: AcademicNode, cluster: ClusterNode };
