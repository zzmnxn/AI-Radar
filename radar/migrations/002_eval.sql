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

CREATE TABLE IF NOT EXISTS experiment_run (
  run_id text PRIMARY KEY, label text, variant jsonb NOT NULL, split text NOT NULL,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  status text NOT NULL, calls integer NOT NULL DEFAULT 0,
  input_tokens bigint NOT NULL DEFAULT 0, output_tokens bigint NOT NULL DEFAULT 0,
  cost_usd numeric NOT NULL DEFAULT 0, metrics jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS judgment_cache (
  cache_key text PRIMARY KEY, prompt_hash text NOT NULL, model text NOT NULL,
  case_hash text NOT NULL, output jsonb NOT NULL, input_tokens bigint NOT NULL,
  output_tokens bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS run_stage_usage (
  run_id text NOT NULL, stage text NOT NULL, calls integer NOT NULL,
  input_tokens bigint NOT NULL, output_tokens bigint NOT NULL, cost_usd numeric NOT NULL,
  PRIMARY KEY (run_id, stage)
);
CREATE TABLE IF NOT EXISTS screen_verdict (
  run_id text NOT NULL, event_id text NOT NULL, verdict text NOT NULL,
  reason text, prompt_hash text NOT NULL, PRIMARY KEY (run_id,event_id)
);
