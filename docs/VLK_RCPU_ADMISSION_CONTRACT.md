# VL-K (`vlk.core.run@1`) and R-CPU (`rcpu.phase.admit@1`) Admission Contract

**Status:** bounded receiver-side admission contract implemented in `mailcpu/vlk_rcpu_admission.py` and verified by `tests/test_vlk_rcpu_admission.py`. This defines the zero-float, fail-closed boundary connecting E-CPU (`mailcpu/virtual_layer.py`, `mailcpu/observation.py`, `docs/BOOT_001B_NETWORK_RETENTION.md`) to **VL-K** and **R-CPU** under **The Virtual Layer** sibling integration contract.

## 1. Canonical Zero-Float Boundary

Every request, parameter mapping, and receipt crossing this boundary MUST satisfy:

\[
\operatorname{contains\_float}(B) = \mathrm{false}, \qquad
\nu = \operatorname{SHA256}\!\left(\text{domain} \parallel \texttt{0x00} \parallel \operatorname{canon}(B_{\setminus \nu})\right).
\]

- Only exact integers (`int`, excluding `bool`), `*_ppm` scaled integers, strings, booleans, `null`, arrays, and string-keyed objects are admitted.
- No executable code, authority, or mutable latest pointer crosses the workload boundary; receiver-local `OperatorSpec` bindings and M3 quorum authority decide admission and commit.

## 2. `vlk.core.run@1` — VL-K Kernel Intention/Realization Contract

Maps VL-K's C0.8 dispatcher onto E-CPU's pure `OperatorSpec` (`mailcpu/virtual_layer.py`):

\[
\mathcal{K}_{\text{VL-K}}(I, S_t, B) \longrightarrow
\begin{cases}
G_{\text{exact}}(S_t, \Delta t) & \text{if } \operatorname{Cost}(G) < \operatorname{Cost}_{\text{ref}} \land \operatorname{Cost}(G) \le B \land H^1 = 0 \land \operatorname{OracleOK}, \\
\operatorname{RefExec}(S_t, \Delta t) & \text{if } \text{mode} = \texttt{conventional\_fallback} \land \operatorname{Cost}(G) \le B \land H^1 = 0 \land \operatorname{OracleOK}, \\
\texttt{REFUSED} \mid \texttt{UNKNOWN} & \text{otherwise (fail-closed; no EffectLedger/M3 mutation).}
\end{cases}
\]

- **Operator ID / Version:** `vlk.core.run@1` (`substrates=("cpu",)`, `effect_mode="pure"`, `deterministic=True`, `required_rights={"compute"}`).
- **Operations:** `admit`, `observe`, `advance`, `commit_fenced`.
- **State & Source Pinning:** Every request carries a 64-hex `source_pin_digest`, `state_digest`, `delta_t >= 0`, `budget_work >= 1`, and portable capsule schema (`vl.key-state-capsule.v1`).
- **Receipt:** `VLKCoreReceipt` (`mailcpu.vlk-core-run.receipt.v1`) binds `VirtualGroundRef`, `request_digest`, `source_pin_digest`, Kleene $\mathcal{K}_3$ `verdict`, cost accounting `(cost_ground, cost_ref)`, `h1_obstruction`, `oracle_verified`, and domain-separated `receipt_digest`.

## 3. `rcpu.phase.admit@1` — R-CPU Signal8 to `PhaseObservation` Bridge

Bridges R-CPU's calibrated physical-signal observations into E-CPU's native `PhaseObservation` (`mailcpu/observation.py`):

\[
r[n] \xrightarrow{\text{R-CPU}} (r_{\text{sig8}} \in \{1,3,5,7\},\; d_{\text{ppm}},\; \varepsilon_{\text{ppm}},\; R_{\text{ppm}})
\xrightarrow{d_{\text{ppm}} + \varepsilon_{\text{ppm}} < R_{\text{ppm}}}
q = \frac{r_{\text{sig8}} - 1}{2} \in \mathbb{Z}_4
\xrightarrow{q \equiv \text{active\_chronons} \pmod 4}
\operatorname{PhaseObservation}.
\]

- **Operator ID / Version:** `rcpu.phase.admit@1` (`substrates=("sensor", "cpu")`, `effect_mode="pure"`, `deterministic=True`).
- **Fail-Closed Open-Disk Gate:** If $\text{margin\_ppm} = R_{\text{ppm}} - (d_{\text{ppm}} + \varepsilon_{\text{ppm}}) \le 0$, or if $q \not\equiv \text{active\_chronons} \pmod 4$, admission returns `verdict = "REFUSED"` with `phase_observation = None`.
- **Receipt:** `RCPUPhaseAdmissionReceipt` (`mailcpu.rcpu-phase-observation.receipt.v1`) records `VirtualGroundRef`, `margin_ppm`, `phase_quadrant`, canonical `PhaseObservation.to_payload()`, and domain-separated `receipt_digest`.

## 4. Verification

```sh
python -m pytest -q tests/test_vlk_rcpu_admission.py
```
