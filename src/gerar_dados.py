"""Gera dados sintéticos para o monitoramento: a área de um projeto de conservação fictício,
uma rodovia e um ano de alertas de desmatamento vindos de 3 fontes com formatos diferentes,
imitando os sistemas reais:

- data/alertas/deter.geojson      estilo INPE DETER    (SIRGAS 2000 geográfico, classe, data ISO)
- data/alertas/glad.geojson       estilo GLAD/GFW      (WGS84, sem classe, data "AAAA/MM/DD")
- data/alertas/mapbiomas.geojson  estilo MapBiomas Alerta (WGS84, data "DD/MM/AAAA")

Um mesmo desmatamento costuma ser detectado por mais de uma fonte, em datas e com
contornos ligeiramente diferentes, e é isso que o pipeline precisa resolver."""
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.affinity import scale, translate
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

RNG = np.random.default_rng(909)
BASE = Path(__file__).resolve().parents[1] / "data"
UTM = "EPSG:31982"  # SIRGAS 2000 / UTM 22S
CENTRO = (520_000, 9_580_000)  # sudeste do Pará, aprox. -3,8° / -50,8°
SAZONAL = [0.4, 0.3, 0.3, 0.4, 0.6, 0.9, 1.4, 1.8, 1.7, 1.3, 0.7, 0.5]  # estação seca = mais alertas
CLASSES = ["DESMATAMENTO_CR", "DEGRADACAO", "CICATRIZ_DE_QUEIMADA", "MINERACAO"]


def area_projeto():
    """Polígono irregular de ~60 mil ha."""
    ang = np.linspace(0, 2 * np.pi, 40, endpoint=False)
    raio = 14_000 * (1 + 0.18 * np.sin(3 * ang) + 0.08 * RNG.normal(size=ang.size))
    return Polygon(zip(CENTRO[0] + raio * np.cos(ang), CENTRO[1] + raio * np.sin(ang))).buffer(800).buffer(-800)


def mancha(x, y, area_ha):
    """Polígono irregular (união de círculos) com a área aproximada pedida."""
    r = np.sqrt(area_ha * 1e4 / np.pi)
    partes = [Point(x + RNG.normal(0, r * 0.5), y + RNG.normal(0, r * 0.5)).buffer(r * RNG.uniform(0.5, 0.8))
              for _ in range(RNG.integers(3, 6))]
    return scale(unary_union(partes), RNG.uniform(0.7, 1.4), 1, origin="centroid").simplify(5)


def main() -> None:
    (BASE / "alertas").mkdir(parents=True, exist_ok=True)
    projeto = area_projeto()
    rodovia = LineString([(CENTRO[0] + 30_000, CENTRO[1] - 28_000), (CENTRO[0] + 9_000, CENTRO[1] - 6_000),
                          (CENTRO[0] + 16_000, CENTRO[1] + 12_000), (CENTRO[0] + 26_000, CENTRO[1] + 30_000)])
    vicinal = LineString([(CENTRO[0] + 9_000, CENTRO[1] - 6_000), (CENTRO[0] - 4_000, CENTRO[1] - 9_000)])

    eventos = []
    for mes, peso in enumerate(SAZONAL, start=1):
        n = RNG.poisson(16 * peso)
        while n:
            x, y = CENTRO[0] + RNG.uniform(-36_000, 36_000), CENTRO[1] + RNG.uniform(-36_000, 36_000)
            p = Point(x, y)
            d_estrada = min(p.distance(rodovia), p.distance(vicinal))
            aceita = np.exp(-d_estrada / 7_000) * (0.3 if projeto.contains(p) else 1.0)
            if RNG.random() > aceita:
                continue
            classe = RNG.choice(CLASSES, p=[0.25, 0.15, 0.55, 0.05] if mes in (8, 9, 10) else [0.65, 0.2, 0.1, 0.05])
            area = float(np.clip(RNG.lognormal(1.8, 0.9), 0.5, 180))
            dia = pd.Timestamp(2025, mes, 1) + pd.Timedelta(days=int(RNG.integers(0, 28)))
            eventos.append((mancha(x, y, area), classe, area, dia))
            n -= 1

    deter, glad, mapb = [], [], []
    for i, (geom, classe, area, dia) in enumerate(eventos):
        def contorno():  # cada sistema desenha o polígono de um jeito
            return translate(geom.buffer(RNG.normal(0, 8)), RNG.normal(0, 15), RNG.normal(0, 15))
        if RNG.random() < 0.85 and classe != "MINERACAO":
            glad.append({"alert_date": (dia + pd.Timedelta(days=int(RNG.integers(0, 6)))).strftime("%Y/%m/%d"),
                         "confidence": RNG.choice(["nominal", "high"], p=[0.4, 0.6]), "geometry": contorno()})
        if area >= 3 and RNG.random() < 0.75:  # DETER: área mínima mapeável ~3 ha
            deter.append({"classname": classe, "view_date": (dia + pd.Timedelta(days=int(RNG.integers(4, 20)))).date().isoformat(),
                          "satellite": RNG.choice(["AMAZONIA-1", "CBERS-4A"]), "geometry": contorno()})
        if classe in ("DESMATAMENTO_CR", "MINERACAO") and RNG.random() < 0.6:
            mapb.append({"CodeAlerta": 1_250_000 + i, "DataDetec": (dia + pd.Timedelta(days=int(RNG.integers(15, 40)))).strftime("%d/%m/%Y"),
                         "Classe": "Desmatamento", "geometry": contorno()})

    gpd.GeoDataFrame(deter, crs=UTM).to_crs("EPSG:4674").to_file(BASE / "alertas" / "deter.geojson")
    gpd.GeoDataFrame(glad, crs=UTM).to_crs("EPSG:4326").to_file(BASE / "alertas" / "glad.geojson")
    gpd.GeoDataFrame(mapb, crs=UTM).to_crs("EPSG:4326").to_file(BASE / "alertas" / "mapbiomas.geojson")
    gpd.GeoDataFrame({"nome": ["Projeto Rio Tapiri"]}, geometry=[projeto], crs=UTM).to_crs("EPSG:4326").to_file(BASE / "area_projeto.geojson")
    gpd.GeoDataFrame({"nome": ["BR-000", "Vicinal do Tapiri"], "tipo": ["federal", "vicinal"]},
                     geometry=[rodovia, vicinal], crs=UTM).to_crs("EPSG:4326").to_file(BASE / "rodovias.geojson")
    print(f"{len(eventos)} eventos reais -> DETER {len(deter)}, GLAD {len(glad)}, MapBiomas {len(mapb)} alertas")


if __name__ == "__main__":
    main()
