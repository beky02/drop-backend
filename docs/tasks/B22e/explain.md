# B22e: EXPLAIN (ANALYZE, BUFFERS) before and after 0021 (postgres:16-alpine)

## launch: 10,000 users × 100 drops, each user in 1 drop in 1

Seeded and vacuumed in 5.9 s.
`registrations`: 1,000,000 rows, heap 97 MB, indexes 89 MB; `awards`: 67 rows.

### launch: before 0021 (head 0020)

#### My drops, active tab, first page

Execution times of 3 runs: 0.382 ms, 0.130 ms, 0.352 ms

```
Limit  (cost=26.15..26.15 rows=2 width=248) (actual time=0.205..0.207 rows=5 loops=1)
  Buffers: shared hit=26
  ->  Sort  (cost=26.15..26.15 rows=2 width=248) (actual time=0.204..0.205 rows=5 loops=1)
        Sort Key: (CASE WHEN (d.status = 'SCHEDULED'::text) THEN 1 ELSE 0 END), d.start_at, r.drop_id
        Sort Method: quicksort  Memory: 26kB
        Buffers: shared hit=26
        ->  Nested Loop  (cost=4.86..26.14 rows=2 width=248) (actual time=0.128..0.180 rows=5 loops=1)
              Buffers: shared hit=26
              ->  Hash Join  (cost=4.44..9.08 rows=2 width=239) (actual time=0.069..0.096 rows=5 loops=1)
                    Hash Cond: (p.id = d.product_id)
                    Buffers: shared hit=6
                    ->  Seq Scan on products p  (cost=0.00..4.50 rows=33 width=136) (actual time=0.011..0.028 rows=100 loops=1)
                          Filter: (cardinality(images) > 0)
                          Buffers: shared hit=3
                    ->  Hash  (cost=4.38..4.38 rows=5 width=135) (actual time=0.046..0.046 rows=5 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=3
                          ->  Seq Scan on drops d  (cost=0.00..4.38 rows=5 width=135) (actual time=0.006..0.031 rows=5 loops=1)
                                Filter: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                                Rows Removed by Filter: 95
                                Buffers: shared hit=3
              ->  Index Scan using registrations_pkey on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.014..0.014 rows=1 loops=5)
                    Index Cond: ((drop_id = d.id) AND (user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid))
                    Buffers: shared hit=20
Planning:
  Buffers: shared hit=9
Planning Time: 0.501 ms
Execution Time: 0.352 ms
```

#### My drops, finished tab, first page

Execution times of 3 runs: 1.895 ms, 1.174 ms, 0.428 ms

```
Limit  (cost=273.31..273.36 rows=21 width=248) (actual time=0.371..0.374 rows=21 loops=1)
  Buffers: shared hit=386
  ->  Sort  (cost=273.31..273.39 rows=31 width=248) (actual time=0.371..0.372 rows=21 loops=1)
        Sort Key: (CASE d.status WHEN 'CANCELLED'::text THEN COALESCE((SubPlan 1), d.start_at) WHEN 'POSTPONED'::text THEN COALESCE(d.funding_checked_at, d.start_at) ELSE COALESCE(d.closed_at, d.start_at) END) DESC, r.drop_id DESC
        Sort Method: top-N heapsort  Memory: 36kB
        Buffers: shared hit=386
        ->  Nested Loop  (cost=5.34..272.54 rows=31 width=248) (actual time=0.058..0.341 rows=95 loops=1)
              Buffers: shared hit=386
              ->  Hash Join  (cost=4.91..10.05 rows=31 width=255) (actual time=0.048..0.082 rows=95 loops=1)
                    Hash Cond: (d.product_id = p.id)
                    Buffers: shared hit=6
                    ->  Seq Scan on drops d  (cost=0.00..4.88 rows=95 width=151) (actual time=0.004..0.025 rows=95 loops=1)
                          Filter: (status = ANY ('{POSTPONED,CLOSED,AWARDED,NO_WINNER,FULFILLED,FORFEITED,CANCELLED}'::text[]))
                          Rows Removed by Filter: 5
                          Buffers: shared hit=3
                    ->  Hash  (cost=4.50..4.50 rows=33 width=136) (actual time=0.042..0.042 rows=100 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 21kB
                          Buffers: shared hit=3
                          ->  Seq Scan on products p  (cost=0.00..4.50 rows=33 width=136) (actual time=0.013..0.026 rows=100 loops=1)
                                Filter: (cardinality(images) > 0)
                                Buffers: shared hit=3
              ->  Index Scan using registrations_pkey on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.002..0.002 rows=1 loops=95)
                    Index Cond: ((drop_id = d.id) AND (user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid))
                    Buffers: shared hit=380
              SubPlan 1
                ->  Aggregate  (cost=0.00..0.01 rows=1 width=8) (actual time=0.001..0.001 rows=1 loops=5)
                      ->  Seq Scan on audit_log a  (cost=0.00..0.00 rows=1 width=8) (actual time=0.000..0.000 rows=0 loops=5)
                            Filter: ((entity = 'drop'::text) AND (entity_id = d.id) AND (action = 'drop.cancelled'::text))
Planning:
  Buffers: shared hit=19
Planning Time: 0.301 ms
Execution Time: 0.428 ms
```

#### Me's stats

Execution times of 3 runs: 68.396 ms, 51.462 ms, 31.150 ms

```
Aggregate  (cost=18606.52..18606.53 rows=1 width=24) (actual time=26.483..31.109 rows=1 loops=1)
  Buffers: shared hit=8340 read=4057 written=96
  InitPlan 1 (returns $1)
    ->  Finalize Aggregate  (cost=18604.65..18604.66 rows=1 width=8) (actual time=26.468..31.093 rows=1 loops=1)
          Buffers: shared hit=8339 read=4057 written=96
          ->  Gather  (cost=18604.44..18604.65 rows=2 width=8) (actual time=26.356..31.088 rows=3 loops=1)
                Workers Planned: 2
                Workers Launched: 2
                Buffers: shared hit=8339 read=4057 written=96
                ->  Partial Aggregate  (cost=17604.44..17604.45 rows=1 width=8) (actual time=22.314..22.315 rows=1 loops=3)
                      Buffers: shared hit=8339 read=4057 written=96
                      ->  Parallel Seq Scan on registrations  (cost=0.00..17604.33 rows=42 width=0) (actual time=1.161..22.284 rows=33 loops=3)
                            Filter: (user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid)
                            Rows Removed by Filter: 333300
                            Buffers: shared hit=8339 read=4057 written=96
  ->  Seq Scan on awards  (cost=0.00..1.84 rows=2 width=8) (actual time=0.010..0.011 rows=2 loops=1)
        Filter: (winner_user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid)
        Rows Removed by Filter: 65
        Buffers: shared hit=1
Planning Time: 0.089 ms
Execution Time: 31.150 ms
```

The sample user's counts: dropsJoined 100, wins 2, monthWins 2.

`alembic upgrade 0021_me_stats` (the CONCURRENTLY build included): 1.0 s.
`registrations_user_drop_idx`: 47 MB.

### launch: after 0021

#### My drops, active tab, first page

Execution times of 3 runs: 0.233 ms, 0.092 ms, 0.202 ms

```
Limit  (cost=26.15..26.15 rows=2 width=248) (actual time=0.060..0.061 rows=5 loops=1)
  Buffers: shared hit=26
  ->  Sort  (cost=26.15..26.15 rows=2 width=248) (actual time=0.059..0.060 rows=5 loops=1)
        Sort Key: (CASE WHEN (d.status = 'SCHEDULED'::text) THEN 1 ELSE 0 END), d.start_at, r.drop_id
        Sort Method: quicksort  Memory: 26kB
        Buffers: shared hit=26
        ->  Nested Loop  (cost=4.86..26.14 rows=2 width=248) (actual time=0.029..0.054 rows=5 loops=1)
              Buffers: shared hit=26
              ->  Hash Join  (cost=4.44..9.08 rows=2 width=239) (actual time=0.021..0.040 rows=5 loops=1)
                    Hash Cond: (p.id = d.product_id)
                    Buffers: shared hit=6
                    ->  Seq Scan on products p  (cost=0.00..4.50 rows=33 width=136) (actual time=0.002..0.015 rows=100 loops=1)
                          Filter: (cardinality(images) > 0)
                          Buffers: shared hit=3
                    ->  Hash  (cost=4.38..4.38 rows=5 width=135) (actual time=0.015..0.015 rows=5 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=3
                          ->  Seq Scan on drops d  (cost=0.00..4.38 rows=5 width=135) (actual time=0.002..0.011 rows=5 loops=1)
                                Filter: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                                Rows Removed by Filter: 95
                                Buffers: shared hit=3
              ->  Index Scan using registrations_user_drop_idx on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.002..0.002 rows=1 loops=5)
                    Index Cond: ((user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid) AND (drop_id = d.id))
                    Buffers: shared hit=20
Planning:
  Buffers: shared hit=9
Planning Time: 0.338 ms
Execution Time: 0.202 ms
```

#### My drops, finished tab, first page

Execution times of 3 runs: 0.753 ms, 0.399 ms, 0.690 ms

```
Limit  (cost=273.31..273.36 rows=21 width=248) (actual time=0.361..0.364 rows=21 loops=1)
  Buffers: shared hit=386
  ->  Sort  (cost=273.31..273.39 rows=31 width=248) (actual time=0.361..0.362 rows=21 loops=1)
        Sort Key: (CASE d.status WHEN 'CANCELLED'::text THEN COALESCE((SubPlan 1), d.start_at) WHEN 'POSTPONED'::text THEN COALESCE(d.funding_checked_at, d.start_at) ELSE COALESCE(d.closed_at, d.start_at) END) DESC, r.drop_id DESC
        Sort Method: top-N heapsort  Memory: 36kB
        Buffers: shared hit=386
        ->  Nested Loop  (cost=5.34..272.54 rows=31 width=248) (actual time=0.051..0.327 rows=95 loops=1)
              Buffers: shared hit=386
              ->  Hash Join  (cost=4.91..10.05 rows=31 width=255) (actual time=0.041..0.078 rows=95 loops=1)
                    Hash Cond: (d.product_id = p.id)
                    Buffers: shared hit=6
                    ->  Seq Scan on drops d  (cost=0.00..4.88 rows=95 width=151) (actual time=0.006..0.027 rows=95 loops=1)
                          Filter: (status = ANY ('{POSTPONED,CLOSED,AWARDED,NO_WINNER,FULFILLED,FORFEITED,CANCELLED}'::text[]))
                          Rows Removed by Filter: 5
                          Buffers: shared hit=3
                    ->  Hash  (cost=4.50..4.50 rows=33 width=136) (actual time=0.030..0.031 rows=100 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 21kB
                          Buffers: shared hit=3
                          ->  Seq Scan on products p  (cost=0.00..4.50 rows=33 width=136) (actual time=0.002..0.015 rows=100 loops=1)
                                Filter: (cardinality(images) > 0)
                                Buffers: shared hit=3
              ->  Index Scan using registrations_user_drop_idx on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.002..0.002 rows=1 loops=95)
                    Index Cond: ((user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid) AND (drop_id = d.id))
                    Buffers: shared hit=380
              SubPlan 1
                ->  Aggregate  (cost=0.00..0.01 rows=1 width=8) (actual time=0.004..0.004 rows=1 loops=5)
                      ->  Seq Scan on audit_log a  (cost=0.00..0.00 rows=1 width=8) (actual time=0.003..0.003 rows=0 loops=5)
                            Filter: ((entity = 'drop'::text) AND (entity_id = d.id) AND (action = 'drop.cancelled'::text))
Planning:
  Buffers: shared hit=19
Planning Time: 0.259 ms
Execution Time: 0.690 ms
```

#### Me's stats

Execution times of 3 runs: 0.063 ms, 0.042 ms, 0.080 ms

```
Aggregate  (cost=8.29..8.30 rows=1 width=24) (actual time=0.049..0.050 rows=1 loops=1)
  Buffers: shared hit=5
  InitPlan 1 (returns $0)
    ->  Aggregate  (cost=6.42..6.43 rows=1 width=8) (actual time=0.028..0.028 rows=1 loops=1)
          Buffers: shared hit=4
          ->  Index Only Scan using registrations_user_drop_idx on registrations  (cost=0.42..6.17 rows=100 width=0) (actual time=0.017..0.022 rows=100 loops=1)
                Index Cond: (user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid)
                Heap Fetches: 0
                Buffers: shared hit=4
  ->  Seq Scan on awards  (cost=0.00..1.84 rows=2 width=8) (actual time=0.010..0.018 rows=2 loops=1)
        Filter: (winner_user_id = 'ca3a1717-ddc9-4757-aba9-428172a905c4'::uuid)
        Rows Removed by Filter: 65
        Buffers: shared hit=1
Planning Time: 0.099 ms
Execution Time: 0.080 ms
```

The sample user's counts: dropsJoined 100, wins 2, monthWins 2.


## history: 10,000 users × 1,000 drops, each user in 1 drop in 10

Seeded and vacuumed in 9.1 s.
`registrations`: 1,002,039 rows, heap 97 MB, indexes 90 MB; `awards`: 742 rows.

### history: before 0021 (head 0020)

#### My drops, active tab, first page

Execution times of 3 runs: 0.301 ms, 0.079 ms, 0.061 ms

```
Limit  (cost=76.54..76.54 rows=1 width=248) (actual time=0.023..0.024 rows=0 loops=1)
  Buffers: shared hit=22
  ->  Sort  (cost=76.54..76.54 rows=1 width=248) (actual time=0.023..0.023 rows=0 loops=1)
        Sort Key: (CASE WHEN (d.status = 'SCHEDULED'::text) THEN 1 ELSE 0 END), d.start_at, r.drop_id
        Sort Method: quicksort  Memory: 25kB
        Buffers: shared hit=22
        ->  Nested Loop  (cost=13.57..76.53 rows=1 width=248) (actual time=0.019..0.019 rows=0 loops=1)
              Buffers: shared hit=22
              ->  Nested Loop  (cost=13.30..68.99 rows=1 width=160) (actual time=0.019..0.019 rows=0 loops=1)
                    Buffers: shared hit=22
                    ->  Bitmap Heap Scan on drops d  (cost=12.87..26.60 rows=5 width=135) (actual time=0.007..0.008 rows=5 loops=1)
                          Recheck Cond: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                          Heap Blocks: exact=1
                          Buffers: shared hit=7
                          ->  Bitmap Index Scan on drops_status_start_at_idx  (cost=0.00..12.87 rows=5 width=0) (actual time=0.004..0.004 rows=5 loops=1)
                                Index Cond: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                                Buffers: shared hit=6
                    ->  Index Scan using registrations_pkey on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.002..0.002 rows=0 loops=5)
                          Index Cond: ((drop_id = d.id) AND (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid))
                          Buffers: shared hit=15
              ->  Index Scan using products_pkey on products p  (cost=0.28..7.50 rows=1 width=136) (never executed)
                    Index Cond: (id = d.product_id)
                    Filter: (cardinality(images) > 0)
Planning:
  Buffers: shared hit=21
Planning Time: 0.192 ms
Execution Time: 0.061 ms
```

#### My drops, finished tab, first page

Execution times of 3 runs: 12.904 ms, 5.117 ms, 3.332 ms

```
Limit  (cost=2779.28..2779.33 rows=21 width=248) (actual time=3.230..3.235 rows=21 loops=1)
  Buffers: shared hit=3135
  ->  Sort  (cost=2779.28..2779.36 rows=33 width=248) (actual time=3.229..3.233 rows=21 loops=1)
        Sort Key: (CASE d.status WHEN 'CANCELLED'::text THEN COALESCE((SubPlan 1), d.start_at) WHEN 'POSTPONED'::text THEN COALESCE(d.funding_checked_at, d.start_at) ELSE COALESCE(d.closed_at, d.start_at) END) DESC, r.drop_id DESC
        Sort Method: top-N heapsort  Memory: 36kB
        Buffers: shared hit=3135
        ->  Nested Loop  (cost=42.59..2778.45 rows=33 width=248) (actual time=0.298..3.180 rows=99 loops=1)
              Buffers: shared hit=3135
              ->  Hash Join  (cost=42.16..91.54 rows=331 width=255) (actual time=0.271..0.848 rows=995 loops=1)
                    Hash Cond: (d.product_id = p.id)
                    Buffers: shared hit=51
                    ->  Seq Scan on drops d  (cost=0.00..46.75 rows=995 width=151) (actual time=0.007..0.331 rows=995 loops=1)
                          Filter: (status = ANY ('{POSTPONED,CLOSED,AWARDED,NO_WINNER,FULFILLED,FORFEITED,CANCELLED}'::text[]))
                          Rows Removed by Filter: 5
                          Buffers: shared hit=28
                    ->  Hash  (cost=38.00..38.00 rows=333 width=136) (actual time=0.259..0.259 rows=1000 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 134kB
                          Buffers: shared hit=23
                          ->  Seq Scan on products p  (cost=0.00..38.00 rows=333 width=136) (actual time=0.002..0.136 rows=1000 loops=1)
                                Filter: (cardinality(images) > 0)
                                Buffers: shared hit=23
              ->  Index Scan using registrations_pkey on registrations r  (cost=0.42..8.12 rows=1 width=41) (actual time=0.002..0.002 rows=0 loops=995)
                    Index Cond: ((drop_id = d.id) AND (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid))
                    Buffers: shared hit=3084
              SubPlan 1
                ->  Aggregate  (cost=0.00..0.01 rows=1 width=8) (never executed)
                      ->  Seq Scan on audit_log a  (cost=0.00..0.00 rows=1 width=8) (never executed)
                            Filter: ((entity = 'drop'::text) AND (entity_id = d.id) AND (action = 'drop.cancelled'::text))
Planning:
  Buffers: shared hit=41
Planning Time: 0.604 ms
Execution Time: 3.332 ms
```

#### Me's stats

Execution times of 3 runs: 34.618 ms, 25.844 ms, 19.822 ms

```
Aggregate  (cost=18614.58..18614.59 rows=1 width=24) (actual time=17.637..19.787 rows=1 loops=1)
  Buffers: shared hit=8136 read=4250 written=96
  InitPlan 1 (returns $1)
    ->  Finalize Aggregate  (cost=18595.27..18595.28 rows=1 width=8) (actual time=17.581..19.730 rows=1 loops=1)
          Buffers: shared hit=8126 read=4250 written=96
          ->  Gather  (cost=18595.06..18595.27 rows=2 width=8) (actual time=17.473..19.724 rows=3 loops=1)
                Workers Planned: 2
                Workers Launched: 2
                Buffers: shared hit=8126 read=4250 written=96
                ->  Partial Aggregate  (cost=17595.06..17595.07 rows=1 width=8) (actual time=15.498..15.499 rows=1 loops=3)
                      Buffers: shared hit=8126 read=4250 written=96
                      ->  Parallel Seq Scan on registrations  (cost=0.00..17594.95 rows=42 width=0) (actual time=1.187..15.487 rows=33 loops=3)
                            Filter: (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
                            Rows Removed by Filter: 333980
                            Buffers: shared hit=8126 read=4250 written=96
  ->  Seq Scan on awards  (cost=0.00..19.27 rows=2 width=8) (actual time=0.051..0.052 rows=2 loops=1)
        Filter: (winner_user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
        Rows Removed by Filter: 740
        Buffers: shared hit=10
Planning Time: 0.135 ms
Execution Time: 19.822 ms
```

The sample user's counts: dropsJoined 99, wins 2, monthWins 2.

`alembic upgrade 0021_me_stats` (the CONCURRENTLY build included): 0.8 s.
`registrations_user_drop_idx`: 48 MB.

### history: after 0021

#### My drops, active tab, first page

Execution times of 3 runs: 0.196 ms, 0.066 ms, 0.069 ms

```
Limit  (cost=76.54..76.54 rows=1 width=248) (actual time=0.020..0.021 rows=0 loops=1)
  Buffers: shared hit=22
  ->  Sort  (cost=76.54..76.54 rows=1 width=248) (actual time=0.020..0.020 rows=0 loops=1)
        Sort Key: (CASE WHEN (d.status = 'SCHEDULED'::text) THEN 1 ELSE 0 END), d.start_at, r.drop_id
        Sort Method: quicksort  Memory: 25kB
        Buffers: shared hit=22
        ->  Nested Loop  (cost=13.57..76.53 rows=1 width=248) (actual time=0.016..0.017 rows=0 loops=1)
              Buffers: shared hit=22
              ->  Nested Loop  (cost=13.30..68.99 rows=1 width=160) (actual time=0.016..0.016 rows=0 loops=1)
                    Buffers: shared hit=22
                    ->  Bitmap Heap Scan on drops d  (cost=12.87..26.60 rows=5 width=135) (actual time=0.006..0.006 rows=5 loops=1)
                          Recheck Cond: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                          Heap Blocks: exact=1
                          Buffers: shared hit=7
                          ->  Bitmap Index Scan on drops_status_start_at_idx  (cost=0.00..12.87 rows=5 width=0) (actual time=0.004..0.004 rows=5 loops=1)
                                Index Cond: (status = ANY ('{SCHEDULED,LIVE,PAUSED}'::text[]))
                                Buffers: shared hit=6
                    ->  Index Scan using registrations_user_drop_idx on registrations r  (cost=0.42..8.45 rows=1 width=41) (actual time=0.002..0.002 rows=0 loops=5)
                          Index Cond: ((user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid) AND (drop_id = d.id))
                          Buffers: shared hit=15
              ->  Index Scan using products_pkey on products p  (cost=0.28..7.50 rows=1 width=136) (never executed)
                    Index Cond: (id = d.product_id)
                    Filter: (cardinality(images) > 0)
Planning:
  Buffers: shared hit=21
Planning Time: 0.256 ms
Execution Time: 0.069 ms
```

#### My drops, finished tab, first page

Execution times of 3 runs: 1.684 ms, 1.401 ms, 1.092 ms

```
Limit  (cost=477.27..477.32 rows=21 width=248) (actual time=0.946..0.950 rows=21 loops=1)
  Buffers: shared hit=153
  ->  Sort  (cost=477.27..477.35 rows=33 width=248) (actual time=0.946..0.948 rows=21 loops=1)
        Sort Key: (CASE d.status WHEN 'CANCELLED'::text THEN COALESCE((SubPlan 1), d.start_at) WHEN 'POSTPONED'::text THEN COALESCE(d.funding_checked_at, d.start_at) ELSE COALESCE(d.closed_at, d.start_at) END) DESC, r.drop_id DESC
        Sort Method: top-N heapsort  Memory: 36kB
        Buffers: shared hit=153
        ->  Hash Join  (cost=100.87..476.44 rows=33 width=248) (actual time=0.845..0.916 rows=99 loops=1)
              Hash Cond: (r.drop_id = d.id)
              Buffers: shared hit=153
              ->  Bitmap Heap Scan on registrations r  (cost=5.20..379.48 rows=100 width=41) (actual time=0.025..0.067 rows=99 loops=1)
                    Recheck Cond: (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
                    Heap Blocks: exact=99
                    Buffers: shared hit=102
                    ->  Bitmap Index Scan on registrations_user_drop_idx  (cost=0.00..5.17 rows=100 width=0) (actual time=0.016..0.017 rows=99 loops=1)
                          Index Cond: (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
                          Buffers: shared hit=3
              ->  Hash  (cost=91.54..91.54 rows=331 width=255) (actual time=0.812..0.812 rows=995 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 243kB
                    Buffers: shared hit=51
                    ->  Hash Join  (cost=42.16..91.54 rows=331 width=255) (actual time=0.274..0.610 rows=995 loops=1)
                          Hash Cond: (d.product_id = p.id)
                          Buffers: shared hit=51
                          ->  Seq Scan on drops d  (cost=0.00..46.75 rows=995 width=151) (actual time=0.004..0.213 rows=995 loops=1)
                                Filter: (status = ANY ('{POSTPONED,CLOSED,AWARDED,NO_WINNER,FULFILLED,FORFEITED,CANCELLED}'::text[]))
                                Rows Removed by Filter: 5
                                Buffers: shared hit=28
                          ->  Hash  (cost=38.00..38.00 rows=333 width=136) (actual time=0.264..0.264 rows=1000 loops=1)
                                Buckets: 1024  Batches: 1  Memory Usage: 134kB
                                Buffers: shared hit=23
                                ->  Seq Scan on products p  (cost=0.00..38.00 rows=333 width=136) (actual time=0.002..0.139 rows=1000 loops=1)
                                      Filter: (cardinality(images) > 0)
                                      Buffers: shared hit=23
              SubPlan 1
                ->  Aggregate  (cost=0.00..0.01 rows=1 width=8) (never executed)
                      ->  Seq Scan on audit_log a  (cost=0.00..0.00 rows=1 width=8) (never executed)
                            Filter: ((entity = 'drop'::text) AND (entity_id = d.id) AND (action = 'drop.cancelled'::text))
Planning:
  Buffers: shared hit=41
Planning Time: 0.316 ms
Execution Time: 1.092 ms
```

#### Me's stats

Execution times of 3 runs: 0.076 ms, 0.058 ms, 0.062 ms

```
Aggregate  (cost=25.73..25.74 rows=1 width=24) (actual time=0.047..0.048 rows=1 loops=1)
  Buffers: shared hit=14
  InitPlan 1 (returns $0)
    ->  Aggregate  (cost=6.42..6.43 rows=1 width=8) (actual time=0.017..0.017 rows=1 loops=1)
          Buffers: shared hit=4
          ->  Index Only Scan using registrations_user_drop_idx on registrations  (cost=0.42..6.17 rows=100 width=0) (actual time=0.008..0.012 rows=99 loops=1)
                Index Cond: (user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
                Heap Fetches: 0
                Buffers: shared hit=4
  ->  Seq Scan on awards  (cost=0.00..19.27 rows=2 width=8) (actual time=0.027..0.027 rows=2 loops=1)
        Filter: (winner_user_id = 'f32df772-e703-4ee1-b1b0-6a44a6ffc96a'::uuid)
        Rows Removed by Filter: 740
        Buffers: shared hit=10
Planning Time: 0.040 ms
Execution Time: 0.062 ms
```

The sample user's counts: dropsJoined 99, wins 2, monthWins 2.

