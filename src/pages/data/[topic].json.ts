// Each gap topic as JSON, for reuse by other tools.
import type { APIRoute } from 'astro';
import { getCollection } from 'astro:content';
import type { GapTopic } from '../../lib/schema';
import { CONTENT_LICENCE, SITE_CONFIG, withBase } from '../../site.config';

export const getStaticPaths = async () => (await getCollection('gaps')).map(({ id, data }) => ({ params: { topic: id }, props: { t: data } }));

export const GET: APIRoute<{ t: GapTopic }> = ({ params, props, site }) => new Response(JSON.stringify({
  source: new URL(withBase(`/gaps/${params.topic}/`), site).href,
  credit: SITE_CONFIG.name,
  license: CONTENT_LICENCE,
  note: 'Evidence ratings are AI judgements, and no person has yet checked every claim against its source. Projects are proposals that have not been run.',
  ...props.t,
}, null, 1), { headers: { 'Content-Type': 'application/json' } });
