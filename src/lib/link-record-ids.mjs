import { readdirSync } from 'node:fs';

const folders = ['questions', 'hypotheses', 'evidence', 'experiments'];
const skip = new Set(['link', 'linkReference', 'code', 'html', 'definition']);

export default function linkRecordIds({ base = '/' } = {}) {
  const prefix = base.replace(/\/$/, '');
  const paths = new Map();
  for (const folder of folders) {
    for (const file of readdirSync(new URL('../../content/' + folder + '/', import.meta.url))) {
      if (!/^[QHEX]-\d{3}\.md$/.test(file)) continue;
      const id = file.slice(0, -3);
      paths.set(id, prefix + '/' + folder + '/' + id + '/');
    }
  }

  return (tree) => {
    function visit(node) {
      if (skip.has(node.type) || !node.children) return;
      let insideHtmlLink = false;
      node.children = node.children.flatMap((child) => {
        if (child.type === 'html') {
          for (const tag of child.value.matchAll(/<(\/?)a(?:\s[^>]*)?>/gi)) {
            insideHtmlLink = !tag[1];
          }
          return [child];
        }
        if (insideHtmlLink) return [child];
        if (child.type === 'inlineCode' && paths.has(child.value)) {
          return [{ type: 'link', url: paths.get(child.value), children: [child] }];
        }
        if (child.type !== 'text') {
          visit(child);
          return [child];
        }

        const pieces = [];
        let start = 0;
        for (const match of child.value.matchAll(/\b[QHEX]-\d{3}\b(?!-\w)/g)) {
          const id = match[0];
          const url = paths.get(id);
          if (!url) continue;
          if (start < match.index) pieces.push({ type: 'text', value: child.value.slice(start, match.index) });
          pieces.push({ type: 'link', url, children: [{ type: 'text', value: id }] });
          start = match.index + id.length;
        }
        if (!start) return [child];
        if (start < child.value.length) pieces.push({ type: 'text', value: child.value.slice(start) });
        return pieces;
      });
    }
    visit(tree);
  };
}
