# fakeperson

Synthetic, clearly labelled fictional characters and test data for software
testing, games, simulations, creative writing and fictional datasets.

Every record carries `"synthetic": true`. Contact details can never reach a
real person, and portraits are labelled as AI-generated inside the image file.

## What it does

- **Fictional profiles** from the [Fake Name Generator API](https://www.fakenamegenerator.com/developers)
  (75 countries, 95 name sets, seeded and repeatable) or a built-in offline
  provider: name, gender, birthday and age, country and locale, fictional
  address, test email and phone, username, occupation, company, height,
  weight, and an optional fictional biography.
- **Portraits** through [fal.ai](https://fal.ai): searchable model browser,
  per-model parameters read from fal.ai's own schemas, seeds, image sizes or
  aspect ratios, reference images for character consistency, progress and
  cancellation, a cost estimate before every job and a hard spending limit.
- **Character library**: descriptions, tags, favourites, portrait galleries,
  generation settings and seed history; JSON and CSV export; local deletion.

## Safety rules built in

- **No financial or identity-document data.** fakeperson never requests card
  numbers, national IDs, passwords or vehicle data from the provider, and drops
  them (and mother's maiden name) if a response contains them.
- **Non-contactable contact details.** Emails use the domains reserved for
  documentation (`example.com`, `example.net`, `example.org`, RFC 2606).
  Phones come only from ranges regulators reserve for fiction: US/Canada
  555-0100..0199, UK 07700 900xxx, Australia (0x) 5550 xxxx, France
  01 99 00 xx xx. For other countries the phone is left out, not invented.
- **No paid job without a budget and approval.** A portrait is refused until
  `spend_limit_usd` is set, when its cost cannot be estimated from fal.ai's
  published unit price, or when it would pass the limit. Each job also needs
  `--yes` or an interactive confirmation. Jobs fal.ai reports as never run
  (cancelled while queued, server errors) are credited back.
- **Provenance.** Saved portraits embed XMP with the IPTC digital source type
  `trainedAlgorithmicMedia`, the generating model and a note that the person
  is fictional (PNG and JPEG).
- **Keys stay local.** API keys are read from the environment or a secrets
  file that must be private (`0600`); they are never printed or logged.

Not supported, by design: identity-verification bypass, forged documents,
financial identities, impersonation of real people, and deceptive validation
workflows.

## Install

```bash
nix run github:r3dg0d/fakeperson -- --help
# or
pip install git+https://github.com/r3dg0d/fakeperson
```

## Configure

`~/.config/fakeperson/secrets.env` (create it with `install -m 600 /dev/null ~/.config/fakeperson/secrets.env`):

```
FNG_API_KEY=fng_live_...
FAL_KEY=...
```

`~/.config/fakeperson/config.toml`:

```toml
[identity]
provider = "fng"        # or "local" (offline, no key)
country = "us"
name_set = "american"

[fal]
spend_limit_usd = 10.0  # total paid spend allowed; no paid job runs without it
# default_model = "fal-ai/flux/schnell"
# output_expiration_seconds = 3600   # ask fal.ai to delete hosted outputs
```

## Use

```bash
fakeperson identity -n 5 --country gb --name-set england-wales --seed demo   # preview
fakeperson identity -n 20 --save --bio --tag qa                        # batch into the library
fakeperson identity --provider local -n 3                              # offline

fakeperson models search flux                     # text-to-image models
fakeperson models search --category image-to-image kontext
fakeperson models show fal-ai/flux/schnell        # parameters and price

fakeperson portrait ID --model fal-ai/flux/schnell --size portrait_4_3 --estimate
fakeperson portrait ID --model fal-ai/flux/schnell --size portrait_4_3 --yes --progress
fakeperson portrait ID --model fal-ai/flux-pro/kontext --reference --yes   # same face, new scene

fakeperson library list --favorites
fakeperson library tag ID --add hero
fakeperson library export --format csv -o characters.csv
fakeperson library delete ID --yes

fakeperson quota      # free identities left today, fal.ai spend vs limit
fakeperson usage      # paid job ledger
```

Every command accepts `--json` (one JSON document on stdout). `portrait
--progress` writes JSON progress lines to stderr; Ctrl+C cancels the fal.ai
job (a job that already started may still finish and be charged).

Exit codes: 0 ok, 1 error, 2 usage, 3 refused (budget, approval or quota),
4 provider error, 130 interrupted or cancelled.

## Data

`~/.local/share/fakeperson/` (directories `0700`, files `0600`):
`library/<id>/character.json`, `library/<id>/portraits/`, and `spend.jsonl`,
the local ledger of paid jobs.

## Limits and notes

- Fake Name Generator's free tier gives 100 identities and 1,000 validations a
  day (up to 100 identities per request); `fakeperson quota` shows what is
  left. Addresses are realistic and may match real places; they are labelled
  synthetic.
- fal.ai's cost estimate uses the unit price fal.ai publishes per model
  (per image or per megapixel, rounded up). The ledger records estimates;
  fal.ai's own billing is authoritative.
- Reference images use the earlier portrait's fal.ai URL, which expires after
  `output_expiration_seconds`; after that, seed reuse keeps consistency.
- Local image generation (on your GPU) is not included yet: it needs PyTorch
  and several gigabytes of model weights, which fakeperson will not download
  without showing their size, licence and hardware needs first.

## Attribution

Identity data from Fake Name Generator (https://www.fakenamegenerator.com/),
licensed under CC BY 4.0; addresses for some countries from GeoNames
(https://www.geonames.org/), CC BY 4.0. Every generated profile and export
carries this attribution. Fake Name Generator is a trademark of its owner;
this project is not endorsed by it.

## Development

```bash
nix develop
pytest
ruff check . && ruff format --check .
mypy src
```

## License

MIT, see [LICENSE](LICENSE).
