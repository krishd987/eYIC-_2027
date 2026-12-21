# TIRTHA – Intelligent Water Monitoring System (Mobile & Desktop App)

Frontend Flet application built with the same architecture as `Moving-Air-Filterer` (`flet>=1.1.2`), implementing the **TIRTHA** water-quality monitoring and pipeline contamination localization workflow.

## Key Capabilities

1. **Disconnected (`0`) Mode by Default**:
   - When no physical ESP32 hardware is connected, every monitoring node stays **Offline / Data Unavailable** and displays **`0`** for pH, Turbidity, Temperature, and Flow Rate.
   - A clearly labeled **Demo Mode** toggle inside the app populates sample multi-node pipeline data for live demonstrations.
2. **Role-Based Dashboards**:
   - **Household (`household1` / `tirtha123`)**: Assigned node overview, live sensor cards, non-potability lab disclaimer, Hourly/Daily/Weekly/Monthly trend charts, supply & estimated usage, notifications, CSV report export, and complaint submission/tracking.
   - **Water Department Engineer (`engineer1` / `eng123`)**: Zone-filtered KPIs, interactive Pipeline Topology & GIS coordinate view, clickable Node Inspector (with connect/disconnect simulation), **Multi-Node Differential Analysis Engine** (`TIRTHA_N002 → TIRTHA_N003` localization + confidence & reasoning), classified alerts, and incident workflow (`New → Acknowledged → Under Inspection → Repair in Progress → Resolved → Verified`).
   - **Administrator (`admin` / `admin123`)**: Register ESP32 nodes, toggle device connectivity, manage user active status, view zones/pipelines, configure alert thresholds, export system CSVs, and view audit logs.

## Get a Direct Downloadable `.apk`

### Option A — GitHub Actions (No Local Android SDK Needed)
1. Push this folder (`tirtha-app`) to a GitHub repository.
2. Open the **Actions** tab on GitHub — the included `.github/workflows/build-apk.yml` workflow automatically builds the APK using `flet build apk`.
3. Download **`tirtha-android-apk`** from the completed workflow run's **Artifacts** section.

### Option B — Build Locally
Requires Python `>=3.10`, Java 17, Flutter SDK, Android SDK, and Flet CLI:
```bash
pip install "flet[all]>=1.1.2"
flet run src/main.py
flet build apk -v
```
