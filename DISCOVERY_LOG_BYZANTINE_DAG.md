# Discovery Log: Byzantine-Resilient Distributed Addressable Compute Fabric

**Repositories:** `E-CPU-main` (`feat/byzantine-dag-fabric`) + `FileVisor-main` (`feat/distributed-range-capability-bus`)  
**Interoperability Protocol:** `vl.capability-envelope.v1` + `vl.capability-execution-receipt.v1` (live-verified via `The Virtual Layer/python/vl/capability_protocol.py`)  
**Date:** 2026-12-29  
**Host Environment:** Windows loopback (`127.0.0.1`), Python 3.14.0, zero external runtime dependencies.

---

## 1. Governing Mathematical Formulation

### 1.1 Sub-Linear Distributed Partial Observation Over External Byte Spaces
Let an externally hosted byte-addressable resource on `FileVisor`'s loopback Range-206 bus have total length $N = |B|$ and strong revision pin $(r_0, E_0)$. Each vertex $v \in V$ of E-CPU's `NavigableComputationDAG` $G = (V, E)$ observes only its assigned byte-slice specification $\mathcal{I}_v = \{[a_{v,k}, b_{v,k}]\}$ coalesced under gap threshold $g$ and per-range budget $B_{\max}$:
$$u_2 \le v_1 + 1 + g \;\land\; \bigl(\max(v_1, v_2) - u_1 + 1\bigr) \le B_{\max}.$$
The unique bytes observed across the entire distributed DAG satisfy:
$$B_{\text{observed}}^{\text{DAG}} = \sum_{v \in V} B_{\text{observed}}(v) \;\ll\; N_{\text{total}}, \qquad \rho_{\text{DAG}} = \frac{B_{\text{observed}}^{\text{DAG}}}{\max(1, N_{\text{total}})} \ll 1.$$
Every HTTP-206 observation is fenced by `If-Match: E_0` (failing closed with HTTP `412` on mid-session drift) and sealed into a domain-separated binary Merkle tree:
$$h_k = \operatorname{SHA256}\!\bigl(\texttt{"filevisor.session-leaf.v1\textbackslash0"} \mathbin{\|} \operatorname{canon}(r, a_k, b_k, N, \operatorname{SHA256}(B[a_k..b_k]), E_0, r_0)\bigr),$$
giving $O(\log m)$ independent Merkle inclusion proofs per slice.

### 1.2 Lossless 4-Valued Belnap-Dunn Epistemic Separation ($\mathcal{B}_4$)
Every distributed peer response for a DAG stage is classified in the 4-valued Belnap-Dunn bilattice $\mathcal{B}_4 = (\{0,1\}^2, \le_t, \le_k)$:
$$e = (s, r) \in \bigl\{(\bot,\bot)=\texttt{NEITHER},\; (\top,\bot)=\texttt{TRUE},\; (\bot,\top)=\texttt{FALSE},\; (\top,\top)=\texttt{CONFLICT}\bigr\},$$
with injective lossless projection:
$$\pi_{\text{lossless}}(e) = \bigl(\operatorname{kleene3}(e),\; \operatorname{is\_conflict}(e)\bigr), \qquad \pi_{\text{lossless}}(\texttt{NEITHER}) = (\texttt{unknown}, \bot) \neq (\texttt{unknown}, \top) = \pi_{\text{lossless}}(\texttt{CONFLICT}).$$
- **Silent / stalled peer** $\mapsto \texttt{NEITHER}$ (absence of evidence; **never** quarantined as Byzantine).
- **Forged receipt / wrong ETag peer** $\mapsto (\top,\bot) \oplus (\bot,\top) = \texttt{CONFLICT}$ (immediate cryptographic/protocol quarantine).
- **Lying peer (subtly corrupted numeric/structural result with a valid self-signed receipt & valid ETag)** $\mapsto (\top,\bot) \oplus (\bot,\top) = \texttt{CONFLICT}$ upon sheaf $H^1 \neq 0$ localization (quarantined with exact Fredholm witness).

### 1.3 Exact $\mathbb{Q}$ Cellular Sheaf $H^1$ Coboundary & Sparse Fault Quarantine
For responding peers $P_i \in V_{\text{resp}}$ emitting exact zero-float rational feature vectors $x_i \in \mathbb{Q}^d$ (`byte_sum`, `weighted_sum`, `xor_fold`, `slice_bytes`, `hash_mod_prime`), each coordinate defines a cellular sheaf coboundary system $\delta^0 z = c$ solved via exact augmented RREF over $\mathbb{Q}$ on $[\delta^0 \mid I_{N_1} \mid c]$:
- **Consistent ($H^1 = 0$):** $\exists z^* \in \mathbb{Q}^{N_0}$ such that $\delta^0 z^* = c$.
- **Obstructed ($H^1 \neq 0$):** row reduction yields an exact Fredholm dual 1-cocycle witness $y \in \mathbb{Q}^{N_1}$ satisfying:
  $$(\delta^0)^\top y = \mathbf{0} \;\land\; \langle y, c \rangle \neq 0,$$
  independently verified in $O(N_1)$ exact rational operations.
- **No-Guessing Tie-Break Law:** When $H^1 \neq 0$ occurs in a 1-vs-1 split (e.g., 1 honest + 1 lying + 1 silent `NEITHER`), the coordinator refuses to guess, preserves `CONFLICT` vs `NEITHER`, automatically **reroutes to unqueried honest quorum peers**, and quarantines **only** the unique Byzantine subset $B = V_{\text{resp}} \setminus Q^*$ once $H^1(\mathcal{F}|_{Q^*}) = 0$ with strict honest quorum $|Q^*| \ge q_{\min}$.

### 1.4 Concurrent CAS Conflict Classification (HTTP 409 vs HTTP 412)
On `FileVisor`'s loopback CAS writeback (`PUT /resources/<id>`) and `LocalFileCASAddressSpace.write_cas`:
- `expected_revision == r_v` and `If-Match == E_v` $\implies$ atomic commit (`HTTP 200`, $v \mapsto v+1$).
- `(expected_revision == r_{v-1} and writer_id != w_v)` or matching active write-intent lease $\implies$ **`ConcurrentWriterConflictError` (`HTTP 409`, `concurrent_writer_conflict`)**.
- Otherwise (stale ancestor revision or unmatched ETag without sibling race) $\implies$ **`StaleRevisionConflictError` (`HTTP 412`, `stale_revision`)**.

---

## 2. Empirical Measurements (Live Loopback HTTP-206 + 7-Worker Byzantine Fleet)

### 2.1 Multi-Scale Partial-Read Ratio, Throughput, Detection Latency & Reroute Recovery
**DAG Topology:** 5-node, 3-stage `NavigableComputationDAG` (`stage0-map-head`, `stage0-map-mid`, `stage0-map-upper` $\to$ `stage1-verify-tail` $\to$ `stage2-reduce-global`) pinned to a live `FileVisor` `LoopbackRangeBusServer`, slice budget `2048 B` per map/verify stage (`stage0-map-head` coalesces two `1024 B` slices across an 8-byte gap $\to 2056\text{ B}$).  
**Live Injected Faults (4 simultaneous fault types across 7 heterogeneous loopback HTTP peers, `quorum_size = 2`, `rpc_timeout = 150 ms`):**
1. `peer-byz-corrupt`: subtly increments `byte_sum` and `weighted_sum` by `+1` while sealing a valid `vl.capability-execution-receipt.v1` and genuine `FileVisor` strong ETag.
2. `peer-byz-forged`: tampers `receipt_sha256` in its returned capability receipt.
3. `peer-byz-etag`: returns spoofed ETag `'"forged-byzantine-etag-v99"'`.
4. `peer-silent`: stalls `600 ms` ($> 150\text{ ms}$ RPC timeout) $\to$ must be classified `NEITHER`, **never** quarantined.

| Resource Size ($N$) | Unique DAG Bytes Observed | $\rho_{\text{DAG}} = B_{\text{obs}} / N$ | Reduction vs Full Read | Clean 3-Honest DAG Time | Clean Throughput (Stages/s / Virt MiB/s) | 4-Fault Byzantine Storm Time | Storm Throughput (Stages/s / Virt MiB/s) | Reroutes Triggered | Quarantined Peers | Silent `NEITHER` Peers |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 256 KiB (`262,144 B`) | `8,200 B` | `3.12805%` | `32.0x` | `56.84 ms` | `87.96 / 4.40` | `274.25 ms` | `18.23 / 0.91` | `3` | `corrupt, etag, forged` | `peer-silent` |
| 1 MiB (`1,048,576 B`) | `8,200 B` | `0.78201%` | `127.9x` | `48.82 ms` | `102.43 / 20.49` | `294.66 ms` | `16.97 / 3.39` | `3` | `corrupt, etag, forged` | `peer-silent` |
| 4 MiB (`4,194,304 B`) | `8,200 B` | `0.19550%` | `511.5x` | `98.48 ms` | `50.77 / 40.62` | `281.84 ms` | `17.74 / 14.19` | `3` | `corrupt, etag, forged` | `peer-silent` |
| 16 MiB (`16,777,216 B`) | `8,200 B` | **`0.04888%`** | **`2,046.0x`** | `77.97 ms` | `64.13 / 205.22` | `333.77 ms` | `14.98 / 47.94` | `3` | `corrupt, etag, forged` | `peer-silent` |

*Total wire bytes served by `FileVisor` across all 13 HTTP-206 peer requests (including faulty peers before quarantine): `26,656 B` (`0.159%` of a `16 MiB` resource), constant across all 4 resource scales.*

### 2.2 Per-Attack Byzantine Detection & Honest Reroute Recovery Latencies

| Resource Size | `peer-byz-forged` Detection (Crypto Seal) | `peer-byz-etag` Detection (ETag Pin) | `peer-byz-corrupt` Detection (Sheaf $H^1$ + Tie-Break After Silent Timeout) | Round-1 $\to$ Round-2 Reroute Trigger (`stage0-map-head`) | Pure Sheaf $H^1$ Tie-Break + Honest Recovery Delta |
|---:|---:|---:|---:|---:|---:|
| 256 KiB | `13.46 ms` | `28.27 ms` | `163.55 ms` | `155.26 ms` | `8.30 ms` |
| 1 MiB | `21.07 ms` | `7.61 ms` | `190.49 ms` | `153.19 ms` | `37.30 ms` |
| 4 MiB | `14.58 ms` | `13.27 ms` | `161.28 ms` | `152.96 ms` | `8.32 ms` |
| 16 MiB | `28.60 ms` | `16.98 ms` | `182.43 ms` | `152.68 ms` | `29.75 ms` |

Every single run achieved:
- **100% Byzantine isolation precision & recall:** `quarantined == ["peer-byz-corrupt", "peer-byz-etag", "peer-byz-forged"]`.
- **0% false-positive quarantine of silent peers:** `stalled_neither == ["peer-silent"]`, strictly disjoint from `quarantined`.
- **Zero post-quarantine dispatches:** Once quarantined on stage 0, Byzantine peers received `0` further stage invocations.
- **Bit-exact agreement with ground truth:** Every final `stage2-reduce-global` exact $\mathbb{Q}$ observable vector matched direct slice reduction over the raw backing bytes identically.
- **100% independent verification:** Both `verify_byzantine_dag_audit_receipt` (checking all Fredholm 1-cocycle witnesses, DAG snapshot, Belnap separation, and FileVisor Merkle proofs) AND `The Virtual Layer`'s `vl.capability_protocol.verify_execution_receipt` returned `True` on every stage receipt.

### 2.3 FileVisor Windows Loopback Concurrency & CAS Race Benchmark
- **32 concurrent multi-range coalesced + `multipart/byteranges` reader sessions** over a `1 MiB` pinned resource:
  - Wall time: **`70.25 ms`** (**`455.5 sessions/s`**)
  - Observed bytes per session: `2,056 B` (`0.1961%` of `1 MiB`)
  - HTTP-206 requests served: `48` (`16` RFC 9110 `multipart/byteranges`, `32` coalesced single-range)
  - Transient Windows loopback socket failures: **`0`**
  - Merkle receipt verification rate: **`32 / 32 (100%)`**
- **16 barrier-synchronized concurrent CAS writers** racing from the exact same base revision `v1`:
  - Wall time: **`14.57 ms`**
  - Committed (`HTTP 200`): **`1`**
  - Concurrent writer conflicts (`HTTP 409`, `concurrent_writer_conflict`): **`15`**
  - Misclassified stale-revision `412` errors: **`0`**

---

## 3. Cross-Repo `vl.capability-envelope.v1` Interop Verification

Four sealed 15-key `vl.capability-envelope.v1` manifests were exported and verified live via `vl.capability_protocol.CapabilityResolver.discover([FileVisor-main, E-CPU-main], strict=True)`:
1. `FileVisor-main/capabilities/filevisor.range-bus-session.capability.json` (`1.0.0`)
2. `FileVisor-main/capabilities/filevisor.cas-writeback.capability.json` (`1.0.0`)
3. `E-CPU-main/capabilities/ecpu.sheaf-belnap-quorum-verifier.capability.json` (`1.0.0`)
4. `E-CPU-main/capabilities/ecpu.byzantine-dag-fabric.capability.json` (`1.0.0`, resolving the cross-repo topological DAG `ecpu.sheaf-belnap-quorum-verifier -> filevisor.range-bus-session -> ecpu.byzantine-dag-fabric`)

---

## 4. Real Scientific & Systems Discoveries Found In Motion

1. **Straggler Timeout Dominance Over Sheaf Cohomology ($6\times\text{–}15\times$ gap):**  
   When a subtly lying peer (`peer-byz-corrupt`) and a silent peer (`peer-silent`) occur in the same stage cohort, the coordinator currently blocks on `ThreadPoolExecutor.map` until `peer-silent` expires at `rpc_timeout = 150 ms` (~153 ms measured), whereas actual exact-$\mathbb{Q}$ augmented RREF + Fredholm witness synthesis + round-2 honest tie-break rerouting takes only **`8.3–37.3 ms`**.  
   *Next frontier:* Streaming `as_completed` sheaf evaluation — as soon as the first two responding peers trigger $H^1 \neq 0$, speculatively dispatch the tie-breaker peer immediately without waiting for the third silent peer's timeout, collapsing Byzantine recovery latency from ~170 ms down to ~25 ms while still accurately recording the third peer as `NEITHER` when it times out!

2. **Windows Loopback & File-Lock Concurrency Pitfalls Fixed:**
   - Python's default `ThreadingHTTPServer.request_queue_size = 5` silently drops rapid loopback bursts on Windows (`WinError 10061`). Raising `request_queue_size = 128` + explicit `Connection: close` + bounded transient-socket retry on idempotent operations achieved `455.5 sessions/s` with zero errors.
   - `msvcrt.locking(fd, msvcrt.LK_LOCK, 1)` in `FileVisor`'s `LocalFileCASAddressSpace` previously risked unlocking an unacquired lock on exception and racing on 0-byte lock file initialization. Replacing it with initialized 1-byte lock file + `LK_NBLCK` bounded retry + Windows `os.replace` `PermissionError` retry eliminated all concurrent CAS contention failures.

3. **Exact Conservation Anchoring Beats Majority-Corrupt Reducers:**  
   For pure reduce stages (`stage2-reduce-global`) that consume upstream verified DAG observables, injecting the exact rational conservation constraint $z_{\text{agg}} - \sum_s z_s = \mathbf{0}$ into the stage sheaf breaks even a Byzantine majority of corrupt reducers (whereas unanchored voting would fail if $> 50\%$ of reducers collude).
