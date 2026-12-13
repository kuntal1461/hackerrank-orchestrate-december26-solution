# Dataset Analysis

Status: Phase 0. Everything below comes from read-only inspection of `dataset/` on 2026-12-12 (repo HEAD `44cc3a7`). It uses SQLite in `-readonly` mode, Python `csv`/`sqlite3` with `mode=ro` URIs, and visual inspection of two images. No dataset file was modified.

> The performance figures are synthetic (README.md › Dataset). Each request is a separate client decision.

## 1. File inventory

| File | Kind | Rows | Notes |
|---|---|---|---|
| `marketing_requests.csv` | CSV, UTF-8 | 500 | Scored requests. `case_36`…`case_643` (not contiguous) |
| `sample_marketing_requests.csv` | CSV | 37 | `case_01`…`case_35`, `case_636`, `case_637`. No ID overlap with the scored set |
| `sample_output.csv` | CSV | 37 | Worked plans (dev/eval only, never shown to the production agent) |
| `output.csv` | CSV | 0 | Header-only template |
| `output_json.md` | MD | n/a | JSON field guide (official contract) |
| `campaign_briefs/*.md` | 30 MD | 30 | ~3.5k words total; each names its `campaign_id` |
| `ads.sqlite` | SQLite | 221 | 207 `campaign`, 14 `peer` |
| `case_scopes.sqlite` | SQLite | 1,239 | 1,194 case scopes + 45 peer scopes (`case_id IS NULL`) |
| `delivery_report.sqlite` | SQLite | 2,155 | 2025-02-18 → 2026-12-09 |
| `outcome_reports.sqlite` | SQLite | 4,571 | 2,289 funnel, 2,282 outcome |
| `secondary_reports.sqlite` | SQLite | 2,193 | |
| `ad_limits.sqlite` | SQLite | 792 | |
| `ab_tests.sqlite` | SQLite | 210 | 98 comparisons × 2 arms; 14 arms have more than one delivery |
| `video_segment_metrics.sqlite` | SQLite | 594 | 270 deliveries |
| `media/` | 28 MP4 + 60 JPG | 88 | Every file is referenced. Every reference resolves after splitting (§5) |

## 2. Request CSV schema (`marketing_requests.csv`, `sample_marketing_requests.csv`)

| Column | Type | Observed values (scored set) |
|---|---|---|
| `case_id` | text | 500 distinct |
| `campaign_id` | text | 30 distinct, 16–20 cases each |
| `question` | free text | 187–1,116 chars; 329 distinct texts (templated families). Carries request-specific rules (see §8) |
| `as_of` | ISO date | Evidence cutoff, 2026-01-13 → 2026-12-20 |
| `decision_deadline` | ISO date | 2–4 days after `as_of` (2: 98, 3: 290, 4: 112) |
| `budget_usd` | number | 120–215 in the scored set (samples include 0, 40, 50, 70). Sample file uses `180.0`-style floats |
| `objective` | enum | `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30 |
| `success_event` | text | Always matches an `outcome_reports.event` on the case's deliveries (500/500) |
| `outcome_value_usd` | number/empty | 26 or 42 when present (36 rows) |
| `incentive_cost_usd` | number/empty | 10 rows (0.55–3.00), per-order incentive to subtract |
| `secondary_metric` | text | Always exactly matches a `secondary_reports.metric` on the case's deliveries (500/500) |
| `secondary_operator` | `<=` / `>=` | 490 / 10. `>=` rows use success-oriented metrics (e.g. `*_share_of_*`, `*_success_rate`) |
| `secondary_limit_pct` | number | Percent (2–20 for `<=`, 75–95 for `>=`) |

## 3. SQLite schemas and keys

```
ads(ad_id PK, campaign_id, ad_copy, cta, media_path DEFAULT '', ad_source IN('campaign','peer'), brand; UNIQUE(campaign_id, ad_id))
case_scopes(scope_id PK, case_id NULL→peer scope, country, region, audience, platform, channel, device, os,
            language, age_band, eligible 0/1 (NULL for peer), max_spend_usd (NULL for peer / ineligible / some eligible))
delivery_report(delivery_id PK, scope_id, delivery_date, impressions, clicks, interactions, video_starts NULL for non-video,
                spend_usd, ad_id)
outcome_reports(report_id PK, delivery_id, event, stage IN('funnel','outcome'), count NULL⇔pending, reported_on, settles_on,
                measurement_definition; UNIQUE(delivery_id,event,reported_on); CHECK settles_on ⇒ count IS NULL)
secondary_reports(report_id PK, delivery_id, metric, numerator NULL⇔pending, denominator, window_days, reported_on,
                  settles_on; UNIQUE(delivery_id,metric,reported_on))
ad_limits(limit_id PK, scope_id, ad_id, max_spend_usd, remaining_capacity, effective_on, reported_on, reason)
ab_tests(comparison_id, arm_id, delivery_id, assignment_method, changed_element, held_fixed, reported_on;
         PK(comparison_id, arm_id, delivery_id))
video_segment_metrics(segment_report_id PK, delivery_id, segment_start_ms, segment_end_ms, playbacks_at_start,
                      playbacks_at_end, cta_clicks, reported_on)
```

The databases declare no foreign keys. The logical keys below were verified empirically:

- `delivery_report.scope_id → case_scopes.scope_id`: 0 orphans. `delivery_report.ad_id → ads.ad_id`: 0 orphans.
- `case_scopes.case_id → request.case_id`: 537 distinct = 500 scored + 37 sample. Every scored case has 1–4 scopes (mean 2.2). **A scope belongs to exactly one case**, so scope IDs never cross cases.
- `outcome_reports / secondary_reports / ab_tests / video_segment_metrics .delivery_id → delivery_report.delivery_id`.
- `ad_limits (scope_id, ad_id)` → case scope + ad.
- `ads.campaign_id ↔ request.campaign_id ↔ brief "Campaign ID"`. Peer ads carry the **client** campaign they benchmark against (e.g. Dunkin’ `ad_17` → `campaign_03` Starbucks).
- Peer ads deliver only on peer scopes (45 deliveries). No peer ad ran on a case scope.

## 4. Relationship diagram

```mermaid
erDiagram
    MARKETING_REQUEST ||--|| CAMPAIGN_BRIEF : "campaign_id"
    MARKETING_REQUEST ||--|{ CASE_SCOPE : "case_id"
    CASE_SCOPE ||--o{ DELIVERY : "scope_id"
    ADS ||--o{ DELIVERY : "ad_id"
    CAMPAIGN_BRIEF ||--o{ ADS : "campaign_id (campaign + peer)"
    DELIVERY ||--o{ OUTCOME_REPORT : "delivery_id (funnel + outcome, snapshots)"
    DELIVERY ||--o{ SECONDARY_REPORT : "delivery_id (snapshots)"
    DELIVERY ||--o{ AB_TEST_ARM_ROW : "delivery_id"
    DELIVERY ||--o{ VIDEO_SEGMENT : "delivery_id"
    CASE_SCOPE ||--o{ AD_LIMIT : "scope_id (+ ad_id)"
    ADS ||--o{ MEDIA_ASSET : "media_path (newline list)"
    PEER_SCOPE ||--o{ DELIVERY : "scope_id (case_id NULL)"
```

Canonical join path for one request:

```
request(case_id, campaign_id, as_of)
 ├─ brief  ← campaign_briefs/*.md where Campaign ID = campaign_id
 ├─ scopes ← case_scopes WHERE case_id = ?            (eligible, max_spend_usd)
 │   ├─ deliveries ← delivery_report WHERE scope_id IN scopes AND delivery_date <= as_of
 │   │   ├─ outcome_reports   WHERE reported_on <= as_of   → latest snapshot per (delivery,event)
 │   │   ├─ secondary_reports WHERE reported_on <= as_of   → latest snapshot per (delivery,metric)
 │   │   ├─ ab_tests          WHERE reported_on <= as_of
 │   │   └─ video_segment_metrics WHERE reported_on <= as_of
 │   └─ ad_limits WHERE scope_id IN scopes AND reported_on <= as_of AND effective_on <= as_of (see §7)
 ├─ ads ← ads WHERE ad_id IN deliveries.ad_id  (+ campaign ads not yet delivered, + peer ads for campaign_id)
 └─ peer benchmarks ← peer scopes/deliveries of peer ads WHERE ads.campaign_id = campaign_id
```

## 5. Creative assets

- `ads.media_path` is `''` for 8 ads (text-only). **6 ads hold several newline-separated paths** (carousels: CHAGEE ×3 frames, DailyObjects ×8). After splitting there are 240 references, 88 distinct files, 0 missing and 0 unreferenced.
- `ad_copy` is NULL/empty for 3 ads. Use `cta` + media for those.
- Videos: 28 MP4s, 6.0–53.9 s. **All 28 carry an audio track** (`soun` handler present). Durations were parsed from the `mvhd` box because `ffmpeg`/`ffprobe` are not installed.
- Images: 60 JPGs from 338×600 up to 1080×1920.
- Several ads share one asset (e.g. `scheduled-pickup…mp4` is used by `ad_13`, `ad_146`, `ad_15`, `ad_192`, `ad_193`). The copy and CTA differ, so creative analysis must be keyed by asset and interpreted per ad.

**Inspected visually (Phase 0):** `media/chagee/tiramisu-teas-1-…-01.jpg` (one tall cup, handwritten callouts “Silky cap & cocoa dusting”, “Da Hong Pao tea”, title “tea'ramisu Da Hong Pao Milk tea with Cap”). `media/meesho/first-order-offer-….jpg` (product-only apparel photo, **no offer text in the image**: the incentive lives in the copy). **Not yet inspected:** the other 86 assets, all video frames and all audio. Video frame extraction needs a decoder (see DECISIONS ADR-006).

## 6. Metric definitions (reconstructed from counts)

These were verified against sample `case_01` (CPO 72/12=6.0, 72/8=9.0, 90/15=6.0, 90/9=10.0; uninstall 3/25=12%, 1/25=4%, 1/30=3.33%) and are consistent with samples `case_02`–`case_35`.

| Metric | Formula | Source |
|---|---|---|
| `cost_per_outcome` | Σ `delivery.spend_usd` / Σ latest confirmed `outcome_reports.count` (stage `outcome`, `event = success_event`) | delivery + outcome |
| outcomes per $100 | 100 × outcomes / spend (sample case_05) | |
| `net_value` | outcomes × (`outcome_value_usd` − `incentive_cost_usd`) − spend. Per-dollar net = net / spend (sample case_12: $5.39 vs $4.70) | request + delivery + outcome |
| `max_confirmed_outcomes` | Rank by confirmed outcome volume, subject to the secondary limit (sample case_03) | outcome |
| secondary rate | 100 × numerator / denominator, compared using `secondary_operator` to `secondary_limit_pct` | secondary |
| conversion share | outcome / funnel count (e.g. delivered orders / order starts, sample case_20: 20/37 vs 18/52) | outcome funnel |
| CTR / CTA rate | clicks / impressions; segment CTA per 100 playbacks = 100 × `cta_clicks` / `playbacks_at_start` (sample case_34: 29/549 = 5.28) | delivery, video |
| cushion | limit − rate in percentage points (sample case_21) | |
| stress test | (numerator + k) / denominator with the denominator held fixed (samples case_08, case_25, case_28) | |

Rounding in the samples: 2 decimals for rates and CPO. Allocation amounts are whole dollars (every observed cap and limit is integral).

## 7. Temporal and maturity semantics (leakage traps)

Counts across the 500 scored cases:

| Phenomenon | Count | Rule |
|---|---|---|
| Deliveries dated after `as_of` | 0 | Still filter defensively |
| Outcome rows with `reported_on > as_of` | 54 | **Exclude.** They are future information |
| Secondary rows with `reported_on > as_of` | 11 | Exclude (case_01: Seattle text's settled 0/28 row is dated 06-08, cutoff 06-05) |
| Ad-limit rows with `reported_on` or `effective_on > as_of` | 184 | Exclude (“Next booking proposal…”, “Next allocation window…”) |
| A/B rows after `as_of` | 0 | Filter defensively |
| Pending outcome rows visible at cutoff (`count NULL`, `settles_on` set) | 62 | Status `pending`. Report `settles_on`. Do not fund on it |
| Pending secondary rows visible at cutoff | 77 total in DB | `meets_limit = null` → not fundable |
| Multiple snapshots per (delivery, event) | 167 | Use the **latest authoritative `reported_on <= as_of`** (ADR-013). Signed reviews *replace* cumulative snapshots and can be lower (e.g. 140 → 70). Sequences (executed 2026-12-12): 60 pending review → final reconciliation, 60 cumulative → owner-signed pilot final, 42 cumulative → signed replacement, 2 migration pending → reconciled, 1 signed return reconciliation, 2 with an operational dashboard export after/between signed rows (case_323, case_164) that must be ignored |
| Multiple snapshots per (delivery, metric) | 76 | Latest at cutoff. Includes pending → settled and one pending between two counts. Every settled secondary row is mature (`reported_on ≥ delivery_date + window_days`) |
| Visible deliveries without a success-outcome / secondary report | 42 / 52 (of 2110) | `unavailable`, never zero |
| (ad, scope) pairs with two deliveries | 10 (all A/B arms) | Pool Σ/Σ only when valid (M02-T05) |
| Outcome count `0` | present | Measured zero → `0`, not `null` |

`measurement_definition` text that changes interpretation (top values):
“Qualification review still open for this cohort.” (pending), “Final unique qualifying outcomes after reconciliation.”, “Dashboard placeholder. The signed qualifying outcome report controls the decision.” (`dashboard_display_count`, not usable), “Session denominator for this dashboard. The final day is incomplete.” (`partial_window`), “Paid outbound clicks. Reporting window …”, “Signed review replacing the cumulative snapshot …”.

## 8. Eligibility, caps and limits

- Case scopes: 726 eligible, 468 ineligible. **332 of 500 scored cases have deliveries on ineligible scopes.** These are often the most attractive performers (sample case_02: “30 Chicago kit requests came from an ineligible audience”). Never allocate to them. They may still be cited as explanation.
- `max_spend_usd`: NULL on every ineligible scope and on 80 eligible scopes (semantics are an open question, see REQUIREMENTS OQ-3). It is `0` on 29 eligible scopes (closed: case_15 “area A has a zero spend cap”).
- `ad_limits` (792 rows, 782 linked to scored cases) cap a specific (scope, ad) **inside** the scope cap (sample case_16: London ad cap $30 within the $75 scope cap, remainder to the next ad). `remaining_capacity` is non-null on 18 rows (fulfilment units).
- **Several limit versions can exist per (scope, ad).** The `reason` text carries binding semantics: “Preliminary slot spec superseded by the signed handoff”, “Earlier provisional allocation limit”, “Approved local backup capacity”, “Signed indivisible booking … $131 total … No partial placement”, “maximum 4-second video slot … played portion must fit”, test pricing (“media floor is $22 for each arm and the experiment readout setup is $6 once … 15 distinct eligible recipients … 18 assigned per arm per day … two days after delivery … start date is day zero”). Resolving these needs language understanding plus deterministic arithmetic.

## 9. A/B comparisons

- 98 comparisons, each with exactly 2 arms (`arm_01` control, `arm_02` treatment). 96 scored cases touch at least one comparison.
- `changed_element` and `held_fixed` are prose. Some designs vary several elements (sample case_32: flavor **and** composition changed, so no single-element credit).
- 14 arms span several deliveries. Pooling is **not** always valid: e.g. `ab-test_219` arm_02 includes “Refill delivery under the treatment label. Scope recorded separately … never used the first-install assignment roster”. That delivery must be excluded from the randomized readout.
- Some assignment rows instruct verifying the treatment from the catalog and the playback window (“Use the ad catalog and the delivery playback window to verify the treatment”).

## 10. Video segment metrics

- 594 segment rows across 270 deliveries. 26 scored cases have segment data.
- Timestamps are ms from the start of the linked original video. Example: delivery_03 segments 0–3000, 3000–4000, 4000–7800, 7800–10005 ms. Sample case_01 cites `video-segment_02` “00:03–00:04”.
- Segment engagement guides *what to test*. Fund decisions use qualifying outcomes (problem_statement.md › How to use creatives and peer ads).

## 11. Peer ads

- 14 peer ads (Best Buy, Dunkin’, Lindt, Meesho, New Balance, Gong Cha, Ford Pro, Anker, Google Pixel, Square, …) with 45 deliveries on 45 peer scopes.
- Peer outcomes often use different events (`next_step_started`, “Tracked starts of the next step in the peer exercise”) or windows. Use them as a benchmark only when goal, audience and measurement window are comparable (problem_statement.md). Sample case_33: Meesho bundled free delivery with a first-order discount in a separate flight, so it is not a fair benchmark.

## 12. Sample-output conventions (dev reference only)

- `source_id` prefixes used in evidence: `case_`, `scope_`, `delivery_`, `ad_`, `outcome-report_`, `secondary-report_`, `ad-limit_`, `ab-test_`, `video-segment_`.
- `decision_metrics_json` entries add `spend_usd` and `qualifying_outcomes` beyond the minimal guide example. Pending secondary → `value: null, status: "pending", meets_limit: null`.
- `creative_recommendations_json` may add `reason` and `source_id`.
- `comparisons_json` proposed tests may add `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` (and `fits_deadline` when a result date is requested).
- The allocation pattern observed in all samples: rank eligible (ad, scope) candidates with a confirmed primary and a secondary that meets its limit, then fill each up to min(scope remaining, ad limit, budget remaining). The rest stays unallocated (e.g. case_01: 55 + 110, 15 unallocated).

## 13. Data quality and risk notes

1. **Leakage**: post-cutoff rows exist in 3 tables (§7). Every query goes through an `as_of` filter.
2. **Double counting**: funnel vs outcome events, multiple snapshots, multiple deliveries per (scope, ad) (10 pairs), pooled A/B arms with refill deliveries.
3. **Name traps**: `success_event` is exact. Dashboard and display counts are not outcomes.
4. **City-name traps**: the same region can appear in eligible and ineligible scopes with different audiences (sample case_02).
5. **Expected-answer leakage**: `sample_output.csv` must never be available to the production agent's prompts or tools.
6. **Templated questions**: 329 distinct texts for 500 cases. Identical text with different `as_of`/budget yields different answers, so nothing may be cached by question text.
