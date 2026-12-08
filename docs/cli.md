# Command line: `csf`

`csf` is installed with the package. You can also run it as
`python -m commerce_scoring.channels.cli`.

```text
csf metrics            [--format table|json]
csf score              [--profile P] [--csv F] [--markdown-dir D] [--items J] [--enrichments J]
                       [--limit N] [--require-enriched] [--review accept|reject|none]
                       [--post-view effective|candidate] <scoring options>
csf score-dimensions   --input J|-  <scoring options>
csf serve              [--host 127.0.0.1] [--port 8080]

scoring options:       [--metrics rvi,pcc] [--phases PRE,POST] [--metrics-config J]
                       [--format table|summary|json] [--out report.json] [--debug]
```

## Score a catalog from files

```bash
csf score --profile examples/profile.json \
          --csv examples/catalog.csv --markdown-dir examples/enriched \
          --items examples/items.json --enrichments examples/enrichments.json
```

```text
item                                             rvi                     qai                     pcc                     evg
----------------------------------------------------------------------------------------------------------------------------
everyday-tote                          0.171 → 0.426           0.260 → 0.452             24.6 → 45.2          0.216 → ~0.387
trail-runner                           0.421 → 0.617           0.361 → 0.489             25.0 → 35.9          0.150 → ~0.572
…
run 271af5ac-…  phases=PRE,POST
  rvi   n=5     pre=0.2367  post=0.3133  Δ=0.0766  improved=0.8  modes=['PAIRED']
  qai   n=5     pre=0.272  post=0.3818  Δ=0.1098  improved=0.8  modes=['PAIRED']
  pcc   n=5     pre=24.958  post=36.794  Δ=11.836  improved=0.8  modes=['STATE']
  evg   n=5     pre=0.2637  post=None  Δ=None  improved=None  predicted_post=0.5005  modes=['PREDICTIVE']
```

`~` marks a forecast (EVG; the left value is the RVI-pre it starts from). The flags combine:

* `--csv` and `--markdown-dir` need the profile's `tabular` and `markdown`
  mappings.
* `--require-enriched` loads only feed items that have an enrichment file,
  which is handy for before/after studies on a sample.
* `--review none --post-view candidate` scores the proposed enrichment
  before anyone has reviewed it.
* `--review none` on its own shows POST equal to PRE, which proves that
  nothing unreviewed leaks into the effective view.
* `--metrics-config` replaces the profile's `metrics` section, for example to
  try a different RVI intent bank.

## Score bare dimensions

No entity model is needed:

```bash
csf score-dimensions --input examples/pairs.json --format summary
cat pairs.json | csf score-dimensions --input - --format json
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | unexpected error |
| 2 | invalid input (validation, unreadable file, bad JSON, bad arguments) |
| 3 | not found |

Diagnostics go to stderr. Reports go to stdout, or to `--out` as JSON, so
`csf` composes with `jq` and with CI pipelines. For example, you can fail a
build when enrichment regresses persuasion:

```bash
csf score ... --format json | jq -e '.summary.pcc.mean_delta >= 0'
```
