# TIRTHA sample-data simulator

Settings > Simulation. Pick a scenario and a seed. The same seed always gives the same day;
the seed decides which pipe or node is hit, how hard (mild / moderate / severe) and how long ago it started.

| Scenario | What you see |
|---|---|
| Typical day | Mostly normal, with everyday blips: short turbidity bumps, small pH dips, brief sensor drop-outs |
| Heavy rain | Turbidity up across the whole network, slow recovery |
| Pipe leak | Flow drops and turbidity rises after one Zone A pipe |
| Contamination | pH falls and turbidity jumps after one pipe; usually Critical |
| Low pressure | Flow falls everywhere; households report weak taps |
| Sensor fault | One node goes offline, or reads dirty and erratic (fouled sensor) |
| Slow drift | One sensor's pH drifts over hours (calibration drift) |
| Multi-event | 2-3 of the above at staggered times |
| Surprise me | The seed picks one of the problem scenarios |

"Start event now" plays the chosen problem live in about a minute.
Critical nodes and sensor drop-outs open incidents; the household files a complaint when its own tap is affected.

Measured over 20 seeds x last 6 hours (tests/sim_sweep.py): typical day ~96 % normal; every problem scenario shows
something wrong now for 16-20 of 20 seeds.

```
Realistic water-network data generator for TIRTHA sample mode.

Everything is a pure function of (seed, node, time), so the same seed always
produces the same day, history charts agree with live readings, and nothing
needs to be stored between ticks. The seed decides which pipe or node is hit,
how hard (mild / moderate / severe), and how long ago the problem started.

Formulas (t = local time, h = hour of day 0-24, D = demand):

  Demand        D(h) = 0.30 + 0.85 g(h;7,1.3) + 0.70 g(h;19,1.7) + 0.25 g(h;13,2)
                g(h;m,s) = exp(-d^2 / 2 s^2), d = circular distance on a 24 h clock
  Flow (root)   Q = Q0 * D(h) * exp(0.04 n)         n = smooth noise, ~N(0,1)
  Flow (child)  Q = Q_up * r_seg * exp(0.03 n)       r_seg = share kept after the pipe
  Temperature   T = T0 + 1.0 sin(2 pi (h-16)/24) + 0.3 n + 0.6 (1 - min(1, D))
  pH            pH = pH0 - 0.012 (T - 25.5) + 0.03 sin(2 pi t / 3 h) + 0.06 n
  Turbidity     NTU = NTU0 (1 + 0.25 (D - 0.6)) exp(0.10 n) + spikes + blips
  Spikes        ~1 in 10 node-hours, Exponential(mean 1.1 NTU, cap 3.5), 15 min decay
  Blips         everyday upsets, ~4 % of node-hours: a 20-50 min bump of
                +1.2..3.4 NTU, or a pH dip of 0.4..0.9; ~1 % of node-hours a
                10-25 min sensor drop-out (node offline)
  Along a pipe  v = w v_up + (1 - w) v_local,   w = exp(-length / 1500 m)
  Events        s(t) = I * smoothstep((t - t0) / rise) * [exp(-(t - t0 - rise) / decay)]
                       * [1 - smoothstep((t - t0 - hold) / rise)]  (ends after `hold`)
                I = intensity 0.6..1.5 from the seed
                  rain           at the source: +3.5 NTU, -0.30 pH, -1.2 C (decays)
                  leak           flow after pipe x (1 - 0.50 s), +2.6 NTU, -0.10 pH
                  contamination  after pipe: -0.95 pH, +5.2 NTU, +0.4 C, flow x (1 - 0.20 s)
                  low pressure   source flow x (1 - 0.85 s), +0.5 NTU (sediment)
                  slow drift     one sensor: pH -/+ 1.5 s over 6 h (calibration drift)
                  sensor fault   one node: offline, or fouled (+6 s NTU, erratic)
                  multi-event    2-3 of the above at staggered times
  Sensor noise  pH +/-0.01, turbidity +/-3 %, temperature +/-0.05 C, flow +/-2 %
```
