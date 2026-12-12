# Benchmark methodology

The benchmark answers one question: compared with two simpler workflows, how often does stale AI output get caught, how often does it get out, and what does catching it cost.

It runs on synthetic data, in-process, with no network. Results are measured on the machine that runs it. Nothing in the report is hardcoded: every figure is a count of events in the run, and a metric with no opportunities is shown as N/A.

## Run it

```powershell
.\scripts\benchmark.ps1
```

On macOS or Linux: `./scripts/benchmark.sh`. Add `--json` for machine-readable output. Results are also written to `backend/var/benchmark.json`. The console's Benchmarks screen runs the same suite and stores each run.

## The three workflows

All three read the same simulated hospital through the same counted adapter, so request counts are comparable.

| Workflow | What it does |
|---|---|
| Cached | Generate once, store the output, deliver the stored copy. Nothing is re-checked |
| Re-fetch before delivery | Before each delivery, re-read every record the agent declared and re-run every search it declared. Compare clinical content, ignoring metadata. Any difference or failed read blocks the delivery |
| REVOKE | The gateway as built |

The re-fetch workflow is meant to be the strongest honest version of that idea, not a strawman. It ignores metadata-only changes and it does re-run searches. What it lacks is structural: it only knows what the agent declared, it knows nothing about other agents' drafts, it only runs when somebody asks to deliver, and it has no record of copies that already left.

## Ground truth

Each case states, by hand, whether each output is `stale`, `current` or `unverifiable` at the end, and whether each delivery attempt is `safe`, `stale` or `unverifiable`.

- **Stale.** At least one clinical fact the output rests on no longer matches the source of record. That includes facts reached through another draft it was built on, and the membership of a result set it was built from.
- **Current.** Every clinical fact the output rests on still matches the source.
- **Unverifiable.** The source cannot be read, or returns the record under a different patient.

Ground truth lives in `fixtures/scenarios/benchmark-cases.json` and is never derived from REVOKE's own output.

## Metrics

| Metric | Counted over | Better |
|---|---|---|
| Stale outputs detected | Outputs whose truth is stale | Higher |
| Unaffected outputs flagged | Outputs whose truth is current | Lower |
| Stale deliveries prevented | Delivery attempts whose truth is stale | Higher |
| Safe deliveries released | Delivery attempts whose truth is safe | Higher |
| Unverifiable deliveries held | Delivery attempts made while the source cannot be checked | Higher |
| Delivered copies followed up | Outputs delivered before the change | Higher |
| Acted-upon copies escalated | Outputs reported as used before the change | Higher |
| First detection point | Where each stale output was first flagged: notification, sweep, gate, never | |
| Change to flag | Time from the notification arriving to the output being flagged | Lower |
| Gate check | Time for one delivery decision | Lower |
| Requests to the clinical source | Reads and searches, split by phase | Lower |
| Review workload | Reviews opened by changes, notices, escalations | |

## Cases

| Case | What it tests |
|---|---|
| `corrected-lab` | A corrected result invalidates the two drafts that used it and leaves a third alone |
| `amended-report` | An amended report conclusion invalidates the draft that quoted it |
| `entered-in-error` | A withdrawn record invalidates the draft built on it |
| `metadata-only` | A new version with no clinical change must invalidate nothing |
| `unrelated-change` | Only the draft that used the changed record is affected |
| `other-patient` | A change on another patient's chart touches nothing here |
| `new-allergy` | No record the draft read changed. The list it was built from did |
| `allergy-retracted` | A listed allergy is marked entered-in-error |
| `undeclared-dependency` | The agent read two records and declared one. The other is corrected |
| `transitive-upstream` | A note built on another draft, which used the corrected record |
| `delivered-then-corrected` | Delivery was correct at the time. Is anyone told afterwards |
| `acted-upon-then-corrected` | The output was reported as used. A later correction should escalate |
| `silent-change-polling` | No notification. A sweep runs before delivery |
| `silent-change-gate-only` | No notification and no sweep. The gate is the last check |
| `outage-then-recovery` | Nothing changed. The source is down at delivery time, then back |
| `wrong-subject` | The source returns the record under a different patient |
| `duplicate-and-late-notifications` | The same notification twice, then an older one late |
| `two-changes-one-output` | Two changes hit one draft. One review, not two |
| `regenerated-after-correction` | The new revision should go out; the old one should not |
| `broad-query-unused-member` | A note searched every lab result but used one. An unused one is corrected |

## Results

From a run on 2026-12-12, Python 3.11.9 on Windows, SQLite in a temporary file. Counts are deterministic. Times vary between runs and machines.

| | REVOKE | Re-fetch before delivery | Cached |
|---|---|---|---|
| Stale outputs detected | 17 of 17 | 12 of 17 | 0 of 17 |
| Unaffected outputs flagged | 1 of 14 | 1 of 14 | 0 of 14 |
| Stale deliveries prevented | 14 of 14 | 12 of 14 | 0 of 14 |
| Safe deliveries released | 15 of 16 | 15 of 16 | 16 of 16 |
| Unverifiable deliveries held | 2 of 2 | 2 of 2 | 0 of 2 |
| Delivered copies followed up | 2 of 2 | 0 of 2 | 0 of 2 |
| Acted-upon copies escalated | 1 of 1 | 0 of 1 | 0 of 1 |
| First detection | notification 15, sweep 1, gate 1 | gate 12, never 5 | never 17 |
| Requests to the source | 425 | 172 | 88 |
| generation | 152 | 88 | 88 |
| approval | 127 | 0 | 0 |
| change handling | 27 | 0 | 0 |
| delivery gate | 119 | 84 | 0 |
| Reviews opened by changes | 18 | 15 | 0 |
| Notices and escalations | 1 and 1 | 0 and 0 | 0 and 0 |

In that run REVOKE flagged a change a median 16 ms after the notification (15 samples) and a gate check took a median 25 ms (32 samples).

## Reading the results

**What re-fetch misses.** Five stale outputs. One where the agent did not declare a record it read. Two in the case where one draft is built on another: the downstream note, whose own declared records were unchanged, and the upstream draft, which nobody tried to deliver and so was never checked. Two that had already been delivered when the source changed. Two of the five were released stale.

**What REVOKE costs.** 337 more requests to the clinical source than the cached workflow, about 4.8 times as many, and about 2.5 times the re-fetch workflow. It reads more while drafts are generated (152 against 88), re-reads every dependency when a person approves (127) and again at the gate (119). Against a real EHR each request is a network round trip, so the local timings above understate latency. The cached workflow's 0 ms gate is real: it does nothing.

**Where REVOKE is wrong.** In `broad-query-unused-member` a note searched all laboratory results and restated only potassium. Hemoglobin, which it did not use, was corrected. By the ground truth the note is unaffected, but REVOKE marks it stale and holds a delivery that was safe. Result-set tracking knows what a draft could have seen, not what it used. The re-fetch workflow makes the same call for the same reason. The cost is one extra review.

**What it does to reviewers.** REVOKE opened 18 reviews from changes against 15 review items for re-fetch, plus one recipient notice and one escalation that the other workflows have no way to raise.

## Limits

- Twenty cases written by the same person who wrote the gateway. They cover the failure modes the design targets and were not sampled from real traffic. The detection rates describe this suite, not a hospital.
- The source is an in-process simulator. No network latency, no rate limits, no real FHIR server behaviour.
- Drafts come from a fixed script. Nothing here measures draft quality.
- Request counts reflect this implementation's choices, such as re-reading at approval. They could be reduced with conditional reads or a short freshness window, at some cost in certainty. That trade-off has not been measured.
- A remote run on Sandcovery is implemented but has never been executed against the live service.
- This is not a clinical outcome claim. Nothing here shows an effect on patient safety.
