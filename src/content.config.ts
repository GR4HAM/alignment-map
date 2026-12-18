import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import {
  hypothesisSchema,
  evidenceSchema,
  experimentSchema,
  questionSchema,
} from './lib/schema';

const hypotheses = defineCollection({
  loader: glob({ pattern: 'H-*.md', base: './content/hypotheses' }),
  schema: hypothesisSchema,
});

const evidence = defineCollection({
  loader: glob({ pattern: 'E-*.md', base: './content/evidence' }),
  schema: evidenceSchema,
});

const experiments = defineCollection({
  loader: glob({ pattern: 'X-*.md', base: './content/experiments' }),
  schema: experimentSchema,
});

const questions = defineCollection({
  loader: glob({ pattern: 'Q-*.md', base: './content/questions' }),
  schema: questionSchema,
});

export const collections = {
  hypotheses,
  evidence,
  experiments,
  questions,
};
