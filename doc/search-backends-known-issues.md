# Known issues found while implementing the MQuery search backend

Notes for later. Found 2026-12-12 – 2026-12-14 by comparing KonText (Manatee/legacy backend) with
KonText (MQuery backend) on the same corpora (scripts `~/.cache/kt-smoke/mquery_*_compare.py`).

## 1. Legacy conc cache: operations re-applied to a concordance loaded from cache (KonText bug)

**Status:** fixed 2026-12-14 (branch `conc-cache-tail-ops-fix`, see "Proposed fix" below; unit tests
in `tests/lib/test_conclib_search.py`). Verified via KonText (Manatee backend, fresh cache keys) vs. MQuery:
`mquery_aligned_compare.py` 39/39 same (also on a second run = fully cached chains), and in
`mquery_conc_compare.py` the `x1` and `s` + `r100` chains match on all pages. The remaining diffs
there (`s word/i 1<0` p7, `s tag 0 word/ir 0` p1/p2/p7) were present before the fix too, so they
are a different, sorting-related issue (not investigated yet).

### Symptoms

Pages loaded from the cache (typically page 2 and later; page 1 is often calculated fresh)
show results as if the tail operations (`q[1:]`) had been applied once more:

- positive filter applied twice: the same size (a filter is idempotent on its own result), but
  the filter token has classes `coll coll1 coll coll2` (sometimes up to `coll3`) and doubled
  spaces in the surrounding text, e.g.
  `intercorp_v16_cs`: `aword,[lemma="pes"]` → `Xintercorp_v16_en` → `p-3 -1 1 [tag="A.*"]`
  or `aword,[lemma="pes"]` → `x-intercorp_v16_en` → `p0 0 1 [word="dog"]` (page 4)
- non-idempotent operations give wrong results:
  - `x1` (swap KWIC and collocation) after a filter: size 6258 on page 1, 736 on pages 2+
    (susanne)
  - `s word/i 1<0` → `r100` (sample after sort): different lines on page 2
- probably affects also freqs/colls/... calculated from a cached concordance

MQuery returns the correct results in all those cases (= the result of a single application).

### Reproduction in Manatee (Docker image `kontext-kontext:latest`)

Manatee's `.conc` save/load is fine: chain → save → load gives the same lines as in memory.
Applying the filter once more to the loaded concordance reproduces the KonText output exactly:

```python
c = manatee.Concordance(corp, '/path/to/x_plus_filter.conc')   # chain incl. the filter
n = c.numofcolls() + 1                                          # = 2
c.set_collocation(n, '[tag="A.*"];', '-3', '-1', 1, False)
c.delete_pnfilter(n, 1)
# -> 'nepohřbené' {coll2 coll coll coll1}, '  kostry', same size
```

### Cause

`lib/conclib/search.py`, `get_conc()`: `find_cached_conc_base()` returns `calc_from` (the number of
operations already contained in the cached concordance), but the synchronous branch then always
calls

```python
await perform_tail_ops(worker=worker, corp=corp, base_conc=conc, calc_from=1, q=q, cutoff=cutoff)
```

`perform_tail_ops` executes `base_conc.exec_command()` for `q[calc_from:]`, i.e. all the operations
after the query, even those the cached concordance already contains (it only skips *saving*
the already cached results).

### History (git log -L on `get_conc`)

1. **up to b9f3bfcb8 (2025-02-12) – correct.** The tail-op loop was inline in `get_conc` and
   `calc_from` was reset only for a fresh calculation:

   ```python
   if isinstance(conc, InitialConc):
       calc_from = 1
       ...  # _get_async_conc / _get_sync_conc (calculates q[:1])
   for act in range(calc_from, len(q)):   # both fresh and cached concordances
       conc.exec_command(...)
   ```

2. **9b06e74ac (2025-11-04, "CQLizer-based query preflight and ...") – bug #1.** The loop
   was extracted to `perform_tail_ops()`, but the call ended up *inside* the
   `_get_sync_conc_no_worker()` branch with a literal `calc_from=1` (and the `calc_from = 1`
   reset was dropped). Fresh calculations were OK, but a **partially cached** concordance
   (`find_cached_conc_base` found `q[:i]`, `i < len(q)`) got **no tail ops at all**, e.g. a new
   filter on top of a cached concordance had no effect. (A fully cached chain was OK.)

3. **3aac08ded (2025-11-27, "Fix - block indented incorrectly - broken if-else evaluation")
   – bug #2 (current state).** The call was moved one level up so it runs for cached
   concordances too (fixing bug #1), but `calc_from=1` stayed, so `q[1:]` is now executed
   again on top of a cached concordance that already contains `q[1:i]`. A fully cached chain
   gets all its tail ops applied twice, a partially cached one gets `q[1:i]` twice.

### Fix

Restore the original (pre-9b06e74ac) semantics: `1` for freshly calculated concordances,
`calc_from` from `find_cached_conc_base()` for cached ones:

```python
if isinstance(conc, InitialConc):
    calc_from = 1
    ...  # conc = _get_streamed_bg_conc(...) / _get_sync_conc_no_worker(...)
await perform_tail_ops(..., calc_from=calc_from, ...)
```

Checked when fixing:
- `_get_bg_conc` branch (worker `ConcSyncCalculation.run`) – OK, it resets `calc_from = 1` only
  when nothing is cached.
- the streamed path (`asnc and len(q) == 1`) – no tail ops anyway.
- the `x-` handling in `find_cached_conc_base` (`PyConc(mcorp, ..., orig_corp=corp)`) with
  `calc_from < len(q)`.
- verification: `~/.cache/kt-smoke/mquery_aligned_compare.py` (intercorp_v16_cs/en; Manatee vs.
  MQuery – the remaining `X + filter`, `x- + filter`, `x- + x- back` diffs should disappear),
  `mquery_conc_compare.py` (susanne vs. susanne_mquery – `x1`, `s` + `r` chains) and MQuery's
  `scripts/bench/kontext_equality_check.py`.

## 2. Dev data / registry problems (intercorp_v16)

Not code bugs, but they break aligned corpora in non-obvious ways:

- **Missing `ALIGNDEF`** in the `intercorp_v16_cs` registry (added manually 2026-12-14).
  Without it, Manatee's `Concordance::add_aligned` assumes a 1:1 alignment mapping and
  **segfaults** on intercorp (KonText's `X` op, display-only aligned corpora).
- **`sword` attribute without data files** in `intercorp_v16_en` (the
  `ATTRIBUTE sword { LOCALE "cs_CZ@punct" TYPE "FD_FGD" }` block was removed from the registry
  2026-12-14; the registry file is shared by `/var/opt/kontext/registry` and
  `~/work/data/corpora/registry`). Manatee/KonText do not mind until the attribute is used,
  but see the next item.

## 3. MQuery: `/info` fails for a whole corpus if any attribute's files are missing

With the `sword` problem above, MQuery's `/info/intercorp_v16_en` failed, KonText (MQuery backend)
got an `ErrorCorpus` for the aligned corpus and the concordance view failed with HTTP 500
(`KeyError: None`). Possible improvement: make `/info` tolerate (and report) unreadable
attributes instead of failing; KonText could also handle an unavailable aligned corpus more
gracefully.

## 4. MQuery: legacy aligned handling in `conc_examples` (mango.cc)

`conc_examples()` (MQuery's own concordance formats, not used by KonText) handles aligned corpora
on its own: only if `get_aligned()` returns exactly 2 corpora, and it opens the aligned corpus by
`<dir of corpusPath>/<name>` instead of using the corpus Manatee switched to. Since
`switchAligned` (2026-12-14) the primary lines use the active corpus, but this aligned part was
left as it was – worth unifying with the kwiclines approach (`alignedCorpus` view argument).
