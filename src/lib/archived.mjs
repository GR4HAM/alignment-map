// Pages of the paused research map stay online but are kept out of search engines and the sitemap,
// so results lead to the critical gaps. Its front page (/questions/) and review policy (/about/) stay listed.
export const isArchived = (pathname, base = '/') =>
  /^\/(?:(?:map|directory|experiments|evidence|hypotheses)(?:\/|$)|questions\/[^/]+)/.test('/' + pathname.slice(base.replace(/\/$/, '').length + 1));
