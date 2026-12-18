// Reorder whole Markdown sections for reading, leaving reviewed source text intact.
export default function assessmentFirst() {
  return (tree) => {
    const startsSection = (node) => node.type === 'heading' && node.depth === 2;
    const start = tree.children.findIndex(
      (node) => startsSection(node) && node.children[0]?.value?.startsWith('Current assessment'),
    );
    if (start < 1) return;
    const end = tree.children.findIndex((node, i) => i > start && startsSection(node));
    const section = tree.children.splice(start, (end < 0 ? tree.children.length : end) - start);
    tree.children.splice(tree.children.findIndex(startsSection), 0, ...section);
  };
}
