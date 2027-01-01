// When a page last changed in a way search engines should revisit it for, used in the sitemap and structured data.
// Topic dates cover new evidence. Add a page here when its title, layout or text changes a lot without new evidence.
const EDITED = {
  '/': '2027-01-02',
  '/projects/': '2027-01-02',
  '/gaps/misuse/': '2027-01-02',
  '/gaps/monitoring/': '2027-01-02',
  '/gaps/pre-release-testing/': '2027-01-02',
  '/gaps/pre-release-testing/sandbagging/': '2027-01-02',
  '/gaps/safety-training/': '2027-01-02',
};

/** The latest of the page's own edit date and the topic dates given. Undefined if there are none. */
export const lastChanged = (pathname, base = '/', dates = []) =>
  [EDITED[pathname.slice(base.replace(/\/$/, '').length)], ...dates].filter(Boolean).sort().at(-1);
export const editedPages = Object.keys(EDITED);
