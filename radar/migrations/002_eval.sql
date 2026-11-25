CREATE TABLE IF NOT EXISTS gold_item (
  case_id text PRIMARY KEY,
  origin text CHECK (origin IN ('sample', 'retro', 'weekly', 'legacy91')),
  split text CHECK (split IN ('dev', 'holdout')),
  stratum jsonb,
  title text NOT NULL,
  description text,
  url text,
  source_kind text,
  published_at timestamptz,
  event_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gold_label (
  case_id text PRIMARY KEY REFERENCES gold_item,
  label text CHECK (label IN ('must', 'useful', 'skip', 'unknown')),
  note text,
  labeled_at timestamptz NOT NULL DEFAULT now()
);
