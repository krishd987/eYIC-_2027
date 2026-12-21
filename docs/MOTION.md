# Motion (v1.2.0)

Material 3 tokens: short 150 ms, medium 250 ms, long 350 ms.
- Screen entrance: blocks slide in from the side you navigated towards and fade, staggered 35 ms, max 330 ms, emphasized-decelerate curve (ease-out-quint). Replaces the old full-screen cross-fade.
- Press: every tappable surface squishes (0.92-0.97) and tightens its corners while held, then springs back with overshoot (ease-out-back, 420 ms).
- Selection: chips and type tiles morph shape (pill -> squarer, rounded -> rounder) and pop.
- Data: numbers count up (320 ms), status icons and the hero pulse when status changes, chart bars grow with a spring.
- Success: elastic badge with a small rotation.
- Reduce motion (menu) turns all of it off.
Icons are pre-rendered SVG files in assets/icons, so screen changes no longer resend icon data.
