# Capacity and cost model

`model.py` derives search-tier size, ingestion load, query load, and monthly cost from `assumptions.yaml`. It is the single source for every number in `docs/design/11-capacity-and-cost.md`.

```bash
pip install pyyaml
python model.py                      # base case → markdown on stdout
python model.py > base_case_report.md
python model.py --corpus 10e6        # a scale-ladder stage
python model.py --assumptions measured-stage-1M.yaml
```

## Workflow

1. Keep `assumptions.yaml` as the current best estimate. Each value carries a comment saying how it will be measured.
2. After each scale-ladder stage, copy it to `measured-stage-<n>.yaml`, replace the assumptions with measured values, and regenerate the report.
3. Record predicted vs measured in `docs/benchmarks/stage-<n>.md`.

## Known simplifications

- Prices are on-demand list prices (us-east-1, researched 2026-12-05). Savings Plans and Reserved Instances are not applied.
- The OpenSearch r7g.4xlarge price is estimated (2 × r7g.2xlarge). Verify it in the AWS Pricing Calculator.
- The search tier is sized for memory and disk only. Query throughput comes from benchmark B-5.
- Observability, data transfer, NAT, WAF, support, Temporal Cloud actions, and DR standby are not included.
- LLM token counts per request are assumptions until OpenTelemetry GenAI spans measure them.
