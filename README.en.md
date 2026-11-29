# 🛰️ Automated Deforestation Alert Monitoring

[🇧🇷 Português](README.md) · 🇺🇸 English

Every month, this pipeline gathers deforestation alerts from **three monitoring systems** (in the style of DETER/INPE, GLAD/GFW and MapBiomas Alerta), removes duplicate detections and delivers a **report ready for the field team** of a conservation/REDD+ project. The report includes a map, a prioritized table, coordinates and a KML file.

![Map of the month](outputs/2025-08/mapa.png)

## 🖥️ Sample report
**[Open the August 2025 report →](https://ailtoncastro22.github.io/demos/relatorio_alertas_2025-08.html?lang=en)** (in English, with a PT/EN switch; the embedded map sheet is in Portuguese): the full monthly bulletin, with summary, map, prioritized events with coordinate links and next steps.

## 🎯 Challenge
Carbon projects and protected areas need to respond quickly to every new deforestation event. In practice, however:
- each system publishes in a **different format, projection and date convention**;
- the same deforestation shows up in **2 or 3 sources**, with slightly different outlines and dates, and adding them up **inflates the area**;
- the field team does not need a shapefile: it needs to know **where to go first**.

Doing this by hand in QGIS every month takes hours and is error-prone. Here it runs with one command.

## ⚙️ How it works
```mermaid
flowchart LR
  A[DETER<br/>SIRGAS 2000] --> P[Standardize<br/>schema, dates, UTM]
  B[GLAD<br/>WGS84] --> P
  C[MapBiomas<br/>WGS84] --> P
  P --> D[Consolidate<br/>overlaps into events]
  D --> Z[Zones:<br/>project · 10 km belt · 20 km surroundings]
  Z --> R[Prioritize<br/>and measure distances]
  R --> S[PNG map · KML · CSV<br/>HTML report]
```

1. **Standardization:** reads the 3 sources, unifies field names and date formats (`2025-10-03`, `2025/10/03`, `03/10/2025`) and reprojects everything to **SIRGAS 2000 / UTM 22S**, to measure areas in hectares and distances in meters.
2. **Consolidation:** overlapping polygons become **a single event**. The event date is the first detection. The class comes from DETER, the most detailed source, then from MapBiomas. GLAD-only events are labeled "forest loss without class".
3. **Zones:** the area of each event is split between the project area, the **10 km belt** (like the *leakage belt* in REDD+ methodologies) and the 20 km surroundings.
4. **Prioritization:** **high** when the event is inside the project or has ≥ 10 ha in the belt. For each event it also computes the distance to the nearest road and to the project boundary.
5. **Monthly outputs** in `outputs/AAAA-MM/`:
   - `mapa.png`: an **A4 map sheet** in the style of monitoring reports, with a UTM coordinate grid, numeric and graphic scale, compass rose, location map, area by zone and title block (projection, sources, period, author);
   - `relatorio.html`: a self-contained **monthly bulletin** (it can be emailed or printed on A4), with a text summary, comparison with the previous month, area by zone and class, the map, a prioritized table with coordinate links and next steps by priority (field visit, high-resolution imagery or follow-up);
   - `eventos.kml` (opens in Google Earth, Avenza and QField) and `eventos.csv`.

   At the end, a `resumo_anual` (annual summary). The cartographic layout lives in `src/cartografia.py` and can be reused for other maps.

![HTML report](outputs/relatorio_previa.png)

## 🔍 Results (year 2025, synthetic data)
- **272 alerts** from the 3 sources became **149 unique events**. Adding up the alerts directly would count the same deforestation several times.
- **114 events (1,358 ha)** fell within the 20 km radius. **August** was the worst month (32 events, 290 ha), driven by dry-season fires.
- **63%** of the events were seen by more than one source. GLAD alone brought **31 events** the others missed, 20 of them under 3 ha, below DETER's minimum mapping area. That is why cross-checking sources pays off.

![Annual summary](outputs/resumo_anual.png)

## 📐 Reference methodologies
The workflow reproduces a common routine in **monitoring certified REDD+ projects**:
- **Verra (VCS):** [VM0048 v1.0 — Reducing Emissions from Deforestation and Forest Degradation](https://verra.org/documents/methodology-for-reducing-emissions-from-deforestation-and-forest-degradation), with the module [VMD0055 v1.1 — Estimation of Emission Reductions from Avoiding Unplanned Deforestation](https://verra.org/documents/vmd0055-estimation-emission-reductions-from-avoiding-unplanned-deforestation-v1-1). The project must track deforestation in the project area and its surroundings (activity displacement/leakage), and monthly alerts act as an early warning before the official mapping of each monitoring period. The baseline allocation uses the tool [VT0007 — Unplanned Deforestation Allocation (UDef-A)](https://verra.org/documents/vt0007-unplanned-deforestation-allocation-v1-0).
- **[Cercarbono](https://www.cercarbono.com/):** the **M/LU-REDD+** methodology (avoided deforestation and degradation) also requires periodic monitoring of the project area and leakage.

> This repository is a **teaching simplification** with synthetic data: it shows the geospatial logic behind these steps, but does not replace the full application of the methodologies, the official tools or third-party validation/verification.

## 🗂️ Data
| File | Content |
|---|---|
| `data/alertas/deter.geojson` | Alerts with class (clear-cut, degradation, burn scar, mining), SIRGAS 2000 |
| `data/alertas/glad.geojson` | Forest loss alerts with confidence level, WGS84 |
| `data/alertas/mapbiomas.geojson` | Validated alerts, WGS84 |
| `data/area_projeto.geojson`, `data/rodovias.geojson` | Project boundary and roads |
| `data/ufs_ibge.geojson` | IBGE state boundaries (mesh API, minimum quality), used only in the location map |

> ⚠️ **Synthetic data** generated by `src/gerar_dados.py`, mimicking the format of each system. To use real data:
> [TerraBrasilis/DETER](https://terrabrasilis.dpi.inpe.br/) · [Global Forest Watch (GLAD/RADD)](https://data.globalforestwatch.org/) · [MapBiomas Alerta](https://alerta.mapbiomas.org/).
> All three offer downloads or an API. The reading step is the only one that changes.

## ▶️ How to run
```bash
pip install -r requirements.txt
python src/gerar_dados.py
python src/monitorar.py               # every month + annual summary
python src/monitorar.py --mes 2025-10 # a single month
```
To run it automatically every month, schedule it in Windows Task Scheduler or `cron`, as in [project 06](https://github.com/ailtoncastro22/06-automacao-relatorios).

## 🛠️ Technologies
Python · GeoPandas · Shapely · pyogrio (KML) · Matplotlib · cartography (A4 layout) · SIRGAS 2000 / UTM · report automation

> The code and the static charts and maps are in Portuguese, the language of the original audience; the interactive demo can be switched to English, and this page summarizes the project in English.
