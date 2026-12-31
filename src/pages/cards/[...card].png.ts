// Preview images for shared links: the site, each topic, condition and project.
// Text is drawn from the same content as the pages, so cards never go out of step with them.
import { readFileSync } from 'node:fs';
import type { APIRoute } from 'astro';
import { getCollection } from 'astro:content';
import satori from 'satori';
import sharp from 'sharp';
import type { GapRating } from '../../lib/schema';
import { gapForSharing, ratingLabel } from '../../lib/presentation';

interface Card { kicker: string; main: string; rating?: GapRating; label?: string; detail: string }

export async function getStaticPaths() {
  const topics = await getCollection('gaps');
  const cards: [string, Card][] = [
    ['home', { kicker: 'Alignment Map', main: 'What has to be true for AI to be safe?', detail: 'What some AI safety claims depend on, what the public evidence says, and research that could close the gaps.' }],
    ...topics.flatMap(({ id, data: t }): [string, Card][] => [
      [id, { kicker: t.who, main: t.claim, detail: `This depends on at least ${t.conditions.length} things. See what the evidence says about each, and research that could close the gaps.` }],
      ...t.conditions.map((c): [string, Card] => [`${id}/${c.id}`, { kicker: 'For AI to be safe, this has to be true:', main: c.plain, rating: c.rating, label: 'The critical gap', detail: gapForSharing(c.gap) }]),
      ...t.projects.map((p): [string, Card] => [`projects/${id}/${p.id}`, { kicker: 'Proposed AI safety research', main: p.title, label: 'Would find out', detail: p.short }]),
    ]),
  ];
  return cards.map(([card, props]) => ({ params: { card }, props }));
}

const font = (weight: 400 | 600) => ({ name: 'Inter', weight, style: 'normal' as const, data: readFileSync(`node_modules/@fontsource/inter/files/inter-latin-${weight}-normal.woff`) });
const fonts = [font(400), font(600)];
const mark = `data:image/svg+xml;base64,${Buffer.from(readFileSync('public/mark.svg', 'utf8').replaceAll('#5048b8', '#ffffff')).toString('base64')}`;
const colours = { fails: '#ff8d98', mixed: '#f2b563', holds: '#63d3b9', unknown: '#d9dcf0' };

type Child = object | string | false | undefined;
const box = (style: object, ...children: Child[]) => ({ type: 'div', props: { style: { display: 'flex', flexShrink: 0, ...style }, children: children.filter(Boolean) } });

function rating(r: GapRating) {
  const filled = { 'almost none': 0, little: 1, some: 2, 'a lot': 3 }[r.amount];
  const colour = colours[r.direction ?? 'unknown'];
  return box({ alignItems: 'center', fontSize: 25, marginTop: 26 },
    box({ marginRight: 14 }, 'What the evidence says:'),
    ...[1, 2, 3].map((n) => box({ width: 20, height: 20, marginRight: 5, borderRadius: 3, border: `2px solid ${colour}`, backgroundColor: n <= filled ? colour : 'transparent' })),
    box({ marginLeft: 9, color: 'white', fontWeight: 600 }, ratingLabel(r)),
    box({ marginLeft: 12, color: '#b9bedb' }, '(AI judgement)'));
}

export const GET: APIRoute<Card> = async ({ props: c }) => {
  const size = c.main.length > 105 ? 47 : c.main.length > 60 ? 52 : 58;
  const tree = box({ flexDirection: 'column', justifyContent: 'space-between', boxSizing: 'border-box', width: 1200, height: 630, padding: '48px 64px 40px', backgroundColor: '#191d37', color: '#d9dcf0', fontFamily: 'Inter' },
    box({ flexDirection: 'column' },
      box({ fontSize: 27 }, c.kicker),
      box({ marginTop: 16, color: 'white', fontSize: size, fontWeight: 600, lineHeight: 1.2, letterSpacing: -0.8 }, c.main),
      c.rating && rating(c.rating)),
    box({ flexDirection: 'column' },
      box({ flexDirection: 'column', paddingLeft: 22, borderLeft: '5px solid #f2b563', lineHeight: 1.36, fontSize: 27 },
        c.label && box({ color: '#f2b563', fontWeight: 600 }, c.label),
        box({ flexShrink: 1 }, c.detail)),
      box({ alignItems: 'center', marginTop: 28, fontSize: 24, color: 'white', fontWeight: 600 },
        { type: 'img', props: { src: mark, width: 34, height: 34, style: { marginRight: 12 } } },
        'alignmentmap.org')));
  const svg = await satori(tree as Parameters<typeof satori>[0], { width: 1200, height: 630, fonts });
  return new Response(new Uint8Array(await sharp(Buffer.from(svg)).png({ palette: true }).toBuffer()), { headers: { 'Content-Type': 'image/png' } });
};
