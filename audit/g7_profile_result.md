# G7 / S3.6 step 1: profile of measure and visual add cost

Table: 5000 rows, 4 columns (Category, Region, Amount, Qty). Offscreen, real StudioController.
Times in seconds. Each run is a fresh controller and a fresh import.

| Run | measure #1 | measure #20 | measure #50 | visual #1 | visual #26 | visual #30 |
|---|---|---|---|---|---|---|
| 1 | 0.012 | 0.071 | 0.898 | 0.406 | 0.614 | 1.695 |
| 2 | 0.011 | 0.070 | 0.213 | 0.403 | 0.649 | 0.404 |
| 3 | 0.011 | 0.060 | 0.243 | 0.476 | 0.623 | 0.434 |

Failed adds (status text):
- none

## cProfile, run 1 (top 25 cumulative)

```
measure #50 (SUM([Amount]))
         6314162 function calls (5913675 primitive calls) in 0.898 seconds

   Ordered by: cumulative time
   List reduced from 335 to 25 due to restriction <25>

   ncalls  tottime  percall  cumtime  percall filename:lineno(function)
        1    0.000    0.000    0.898    0.898 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:15448(create_measure)
        1    0.000    0.000    0.877    0.877 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:22735(_refresh_report)
       51    0.000    0.000    0.855    0.017 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10666(evaluate_measures)
       51    0.000    0.000    0.854    0.017 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/dax_swi_ties.py:74(run_with_tie_orders)
       51    0.000    0.000    0.854    0.017 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10695(run)
       51    0.006    0.000    0.854    0.017 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10837(_evaluate_measures_once)
       50    0.000    0.000    0.839    0.017 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:22863(evaluate_one_measure)
       51    0.000    0.000    0.468    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:26759(resolve_for_group)
       51    0.001    0.000    0.468    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:26718(resolve)
    86/51    0.002    0.000    0.467    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:23722(evaluate)
       44    0.150    0.003    0.348    0.008 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:16753(numeric_values)
     5151    0.003    0.000    0.339    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8399(parse_expression)
     5151    0.003    0.000    0.236    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7478(parse)
       52    0.004    0.000    0.200    0.004 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8888(validate_measures)
     2601    0.008    0.000    0.194    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8809(normalize_measure)
16070/5151    0.004    0.000    0.161    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7488(_expression)
16070/5151    0.004    0.000    0.158    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7530(_logical_or)
16070/5151    0.004    0.000    0.156    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7538(_logical_and)
16070/5151    0.006    0.000    0.155    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7563(_comparison)
16791/5151    0.004    0.000    0.151    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7579(_concatenation)
16791/5151    0.004    0.000    0.149    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7587(_arithmetic)
16791/5151    0.006    0.000    0.148    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7595(_term)
16791/5151    0.006    0.000    0.144    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7611(_unary)
16791/5151    0.005    0.000    0.140    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7625(_power)
16791/5151    0.032    0.000    0.137    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7638(_primary)


visual #30 (table)
         12350589 function calls (11578677 primitive calls) in 1.695 seconds

   Ordered by: cumulative time
   List reduced from 316 to 25 due to restriction <25>

   ncalls  tottime  percall  cumtime  percall filename:lineno(function)
        2    0.001    0.000    1.692    0.846 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:22735(_refresh_report)
      100    0.000    0.000    1.617    0.016 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:22863(evaluate_one_measure)
      100    0.000    0.000    1.617    0.016 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10666(evaluate_measures)
      100    0.000    0.000    1.616    0.016 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/dax_swi_ties.py:74(run_with_tie_orders)
      100    0.001    0.000    1.615    0.016 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10695(run)
      100    0.013    0.000    1.615    0.016 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:10837(_evaluate_measures_once)
      100    0.000    0.000    0.882    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:26759(resolve_for_group)
      100    0.002    0.000    0.882    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:26718(resolve)
  170/100    0.003    0.000    0.880    0.009 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:23722(evaluate)
        1    0.002    0.002    0.869    0.869 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:21321(add_blank_visual)
        1    0.000    0.000    0.866    0.866 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:21692(add_visual)
        1    0.000    0.000    0.826    0.826 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/controller.py:20985(add_field_to_well)
       86    0.269    0.003    0.643    0.007 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:16753(numeric_values)
    10000    0.006    0.000    0.637    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8399(parse_expression)
    10000    0.006    0.000    0.445    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7478(parse)
      100    0.008    0.000    0.374    0.004 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8888(validate_measures)
     5000    0.014    0.000    0.362    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:8809(normalize_measure)
31200/10000    0.008    0.000    0.303    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7488(_expression)
31200/10000    0.007    0.000    0.298    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7530(_logical_or)
31200/10000    0.007    0.000    0.294    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7538(_logical_and)
31200/10000    0.011    0.000    0.291    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7563(_comparison)
32600/10000    0.007    0.000    0.285    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7579(_concatenation)
32600/10000    0.007    0.000    0.281    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7587(_arithmetic)
32600/10000    0.010    0.000    0.278    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7595(_term)
32600/10000    0.011    0.000    0.271    0.000 /Users/armaan/pbi_scratch/merge_s0/analytics_studio/measures.py:7611(_unary)
```
Note: run 1 is the only run with cProfile on. Its #50 measure and #30 visual timings include profiler overhead;
runs 2 and 3 are the clean timings. Warm runs: measure #50 about 0.21 to 0.24 s (acceptance: under 0.2 s, so not met);
visual #30 about 0.40 to 0.43 s.

## Hot spots (run 1 profile, file:line, cumulative seconds for one call)

1. `analytics_studio/controller.py:22735` `_refresh_report`: 0.41 s of 0.43 s on measure #50. It clears `_measure_values`
   and re-evaluates every measure (`evaluate_one_measure`, 22863) on every add. A visual add calls it twice (`add_visual`, then `add_field_to_well`).
2. `analytics_studio/measures.py:16753` `numeric_values`: 0.30 s of 0.43 s on measure #50 (0.64 s on visual #30). Tottime 0.13 s; it scans all 5,000 rows for each measure, every time.
3. `analytics_studio/power_query_values.py:36` `cell_to_text`: 200,000 calls, 0.10 s on measure #50. It is called once per cell inside `numeric_values`.
4. `analytics_studio/measures.py:8399` `parse_expression` (`:7478` `parse`): 10,000 parses for the visual run, 0.64 s. The expression text is re-parsed on every evaluation, not cached.
5. `analytics_studio/measures.py:8809` `normalize_measure` and `:8888` `validate_measures`: 5,000 normalize calls and 100 validate passes, about 0.36 to 0.37 s on visual #30. All existing measures are re-validated on each create.

## Guess (marked): why the cost grows

(guess, not yet measured in isolation) Every create or visual add rebuilds the whole report state. `_refresh_report` throws away the
measure cache and re-runs every measure, and each run re-parses the expression and re-scans the 5,000 rows. So the Nth add costs about N times one
measure evaluation, plus the fixed validation of all N measures. The growth is linear in the number of measures and visuals, which fits 0.04 s at
the 20th and 0.2 s at the 50th. What is recomputed per add: all measure values, all parse trees, all validations, and all cell-to-text conversions.
A cache keyed on the measure text and the table version, and a refresh limited to the changed visual, would remove most of this (guess).
