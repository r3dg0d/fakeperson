# fakeperson

Synthetic, clearly-labelled fictional characters and test data for development, games and creative work (Linux, Quickshell).

Generate **clearly synthetic** fictional characters and test data: names,
ages, fictional addresses, reserved/non-contactable test phone numbers and
email addresses, optional portraits, and a local character library.

Intended for software testing, games, simulations, creative writing and
fictional datasets. Every record is labelled `synthetic: true`.

## Status

**Early development — not usable yet.** This repository is being rebuilt
from scratch. Only the package skeleton exists today (`fakeperson --version`).
Planned work, tracked in issues and the CHANGELOG:

- Provider interface with a local offline provider and the
  [Fake Name Generator API](https://www.fakenamegenerator.com/developers)
- Optional portraits via [fal.ai](https://fal.ai) with explicit budgets
  (no paid job runs without a configured spending limit)
- Optional local image generation (no automatic model downloads)
- Character library, JSON/CSV export, Quickshell studio UI, Nix package

## What this tool will not do

No identity-verification bypass, no forged documents, no financial
identities (card/bank/SSN), no impersonation of real people, and no
deceptive validation workflows. Contact details use reserved ranges
(e.g. `example.com` domains, fictional phone ranges) wherever possible.

## Development

```bash
nix develop
pytest
ruff check .
mypy src
```

## License

MIT — see [LICENSE](LICENSE).
