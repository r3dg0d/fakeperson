# Changelog

All notable changes are documented here. Format: Keep a Changelog; versions: SemVer.

## [0.1.1] - 2026-12-22

### Fixed
- Models that fal.ai documents under another path (`openai/gpt-image-2`,
  `openai/gpt-image-2.6/...`) failed with "no submit operation in schema".
- Models billed per token could not be estimated and were refused. fakeperson
  now asks fal.ai to price the exact request (free; sends the prompt and
  settings, generates nothing) and books 25% more when the quote is approximate.

## [0.1.0] - 2026-12-09

### Added
- Fictional profiles from the Fake Name Generator API (count up to 100, country,
  name set, state, gender, age range, seeds) and an offline local provider.
- Contact sanitising: RFC 2606 email domains; phones only from regulator-reserved
  fiction ranges (NANP 555-01xx, Ofcom 07700 900xxx, ACMA (0x) 5550 xxxx,
  ARCEP 01 99 00 xx xx), otherwise omitted.
- Seeded fictional biographies.
- fal.ai integration: model search and categories, per-model parameter schemas,
  official unit pricing, queue jobs with progress, cancellation and result
  download, reference images for consistency, seed reuse.
- Spending limit and local ledger: estimate before every paid job, explicit
  approval, refusal when the cost cannot be estimated, credit-back for jobs
  fal.ai reports as never run.
- IPTC `trainedAlgorithmicMedia` XMP label in saved PNG and JPEG portraits.
- Character library: descriptions, tags, favourites, portrait galleries,
  settings, seed history, JSON/CSV export (formula-safe), deletion.
- `quota`, `usage`, `options`, `config` commands; `--json` everywhere.

### Security
- Never requests card numbers, national IDs, passwords, vehicles or provider
  portraits; drops them and mother's maiden name if returned.
- Secrets file must be a private regular file; keys are redacted from errors.
- Private 0600/0700 storage with atomic writes; symlinks refused.

## [0.0.1]

- Project skeleton. Rebuilt from scratch; the previous `fakeperson`
  repository (0.1.x, a single-backend portrait CLI) is no longer available.
