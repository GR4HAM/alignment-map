import { load } from 'js-yaml';
import phrasesYaml from '../../content/search-terms.yaml?raw';
import type { KnowledgeGraph } from './graph';
import { topic } from './presentation';

const phrases = load(phrasesYaml) as Record<string, string[]>;

export function researchKeywords(graph: KnowledgeGraph) {
  const nodes = new Map(graph.nodes.map((node) => [node.id, node]));
  const papers = new Map(graph.evidence.map(({ data }) => [data.id, data]));
  const records = [
    ...graph.evidence,
    ...graph.hypotheses,
    ...graph.questions,
    ...graph.experiments,
  ];
  const aliases = new Map(records.map(({ data }) => [data.id, data.aliases ?? []]));
  return new Map(
    graph.nodes.map((node) => {
      const paper = papers.get(node.id);
      const clusters = paper
        ? [...new Set(paper.links.map(({ target }) => nodes.get(target)!.cluster))]
        : [node.cluster];
      const identifiers = paper
        ? [paper.arxiv_id, paper.source_url, paper.publication?.doi, paper.publication?.url]
        : [];
      return [
        node.id,
        [
          node.id, node.shortLabel, node.title, node.summary,
          ...clusters.flatMap((cluster) => [cluster, topic(cluster)]),
          ...(aliases.get(node.id) ?? []),
          ...(phrases[node.id] ?? []),
          ...identifiers,
          ...(paper?.authors ?? []),
          paper?.citation,
        ].join(' '),
      ];
    }),
  );
}
