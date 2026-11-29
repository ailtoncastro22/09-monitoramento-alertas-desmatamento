"""Monitoramento mensal de alertas de desmatamento para um projeto de conservação/REDD+.

1. Lê alertas de 3 fontes (DETER, GLAD, MapBiomas) e padroniza esquema, datas e projeção
2. Consolida detecções sobrepostas no mesmo evento (sem contar o mesmo desmatamento 2 vezes)
3. Classifica cada evento por zona: área do projeto, cinturão de 10 km e entorno de 20 km
4. Gera, para cada mês: mapa PNG, KML para campo, CSV e relatório HTML; e um resumo anual

Uso:
    python src/monitorar.py               # todos os meses + resumo anual
    python src/monitorar.py --mes 2025-10 # apenas um mês
"""
import argparse
import base64
import logging
from html import escape
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Patch

RAIZ = Path(__file__).resolve().parents[1]
DATA, OUT = RAIZ / "data", RAIZ / "outputs"
UTM = "EPSG:31982"  # SIRGAS 2000 / UTM 22S: áreas em m² e distâncias em metros
CINTURAO_M, ENTORNO_M = 10_000, 20_000
ZONAS = ["Área do projeto", "Cinturão (0–10 km)", "Entorno (10–20 km)"]
CLASSES = {
    "DESMATAMENTO_CR": ("Desmatamento (corte raso)", "#c0392b"),
    "DEGRADACAO": ("Degradação", "#e67e22"),
    "CICATRIZ_DE_QUEIMADA": ("Cicatriz de queimada", "#8e44ad"),
    "MINERACAO": ("Mineração", "#2c3e50"),
    "NAO_CLASSIFICADO": ("Perda florestal (sem classe)", "#d4a017"),
}
log = logging.getLogger("monitor")
logging.getLogger("pyogrio").setLevel(logging.WARNING)


# ---------------------------------------------------------------- 1. leitura
def ler_alertas() -> gpd.GeoDataFrame:
    """Lê as 3 fontes e devolve um esquema único: fonte, data, classe, geometry (UTM)."""
    pasta = DATA / "alertas"
    deter = gpd.read_file(pasta / "deter.geojson")
    glad = gpd.read_file(pasta / "glad.geojson")
    mapb = gpd.read_file(pasta / "mapbiomas.geojson")
    padrao = [
        deter.assign(fonte="DETER", data=pd.to_datetime(deter["view_date"]), classe=deter["classname"]),
        glad.assign(fonte="GLAD", data=pd.to_datetime(glad["alert_date"], format="%Y/%m/%d"), classe=None),
        mapb.assign(fonte="MapBiomas", data=pd.to_datetime(mapb["DataDetec"], format="%d/%m/%Y"),
                    classe="DESMATAMENTO_CR"),
    ]
    alertas = pd.concat([g.to_crs(UTM)[["fonte", "data", "classe", "geometry"]] for g in padrao], ignore_index=True)
    alertas["geometry"] = alertas.make_valid()
    log.info("Alertas lidos: %s", alertas["fonte"].value_counts().to_dict())
    return gpd.GeoDataFrame(alertas, crs=UTM)


# ---------------------------------------------------------- 2. consolidação
def consolidar(alertas: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Une polígonos sobrepostos em eventos. Data do evento = 1ª detecção; classe vem do DETER
    (mais detalhada), depois MapBiomas; só-GLAD fica como 'perda florestal sem classe'."""
    eventos = gpd.GeoDataFrame(geometry=[alertas.union_all()], crs=UTM).explode(index_parts=False)
    eventos = eventos.reset_index(drop=True)
    pontos = alertas.set_geometry(alertas.representative_point())
    lig = gpd.sjoin(pontos, eventos, predicate="intersects").rename(columns={"index_right": "ev"})

    def resumo(g: pd.DataFrame) -> pd.Series:
        deter = g.loc[g["fonte"] == "DETER", "classe"]
        classe = deter.iloc[0] if len(deter) else ("DESMATAMENTO_CR" if (g["fonte"] == "MapBiomas").any() else "NAO_CLASSIFICADO")
        return pd.Series({"data_deteccao": g["data"].min(), "fontes": "+".join(sorted(g["fonte"].unique())),
                          "n_fontes": g["fonte"].nunique(), "classe": classe})

    eventos = eventos.join(lig.groupby("ev")[["fonte", "data", "classe"]].apply(resumo), how="inner")
    eventos = eventos.sort_values("data_deteccao").reset_index(drop=True)
    eventos["area_ha"] = eventos.area / 1e4
    eventos["id_evento"] = [f"EV{d:%y%m}-{i:03d}" for i, d in enumerate(eventos["data_deteccao"], start=1)]
    log.info("%d alertas consolidados em %d eventos", len(alertas), len(eventos))
    return eventos


# -------------------------------------------------------------- 3. zonas
def montar_zonas(projeto) -> gpd.GeoDataFrame:
    cint = projeto.buffer(CINTURAO_M)
    geoms = [projeto, cint.difference(projeto), projeto.buffer(ENTORNO_M).difference(cint)]
    return gpd.GeoDataFrame({"zona": ZONAS}, geometry=geoms, crs=UTM)


def classificar_zonas(eventos, zonas, projeto, rodovias) -> gpd.GeoDataFrame:
    partes = gpd.overlay(eventos[["id_evento", "geometry"]], zonas, how="intersection")
    partes["ha"] = partes.area / 1e4
    por_zona = partes.pivot_table(index="id_evento", columns="zona", values="ha", aggfunc="sum").reindex(columns=ZONAS).fillna(0)
    eventos = eventos.merge(por_zona.add_prefix("ha_").reset_index(), on="id_evento")  # descarta o que está fora dos 20 km
    eventos["zona"] = por_zona.loc[eventos["id_evento"]].idxmax(axis=1).to_numpy()
    eventos["dist_projeto_km"] = eventos.distance(projeto).round(-1) / 1000
    eventos["dist_rodovia_km"] = eventos.distance(rodovias.union_all()).round(-1) / 1000
    eventos["prioridade"] = "Baixa"
    eventos.loc[eventos["zona"] == ZONAS[1], "prioridade"] = "Média"
    eventos.loc[(eventos["zona"] == ZONAS[0]) | ((eventos["zona"] == ZONAS[1]) & (eventos["area_ha"] >= 10)), "prioridade"] = "Alta"
    centro = eventos.representative_point().to_crs("EPSG:4326")
    eventos["lat"], eventos["lon"] = centro.y.round(5), centro.x.round(5)
    return eventos


# ------------------------------------------------------------ 4. saídas
def desenhar_base(ax, zonas, projeto_gdf, rodovias):
    zonas.plot(ax=ax, color=["#e8f5e9", "#fff8e1", "#fafafa"], edgecolor="#bbb", linewidth=0.6)
    projeto_gdf.boundary.plot(ax=ax, color="#1b5e20", linewidth=1.6)
    rodovias.plot(ax=ax, color="#555", linewidth=[1.6 if t == "federal" else 0.9 for t in rodovias["tipo"]])
    xmin, ymin, xmax, ymax = zonas.total_bounds
    ax.set_xlim(xmin - 1500, xmax + 1500)
    ax.set_ylim(ymin - 1500, ymax + 1500)
    ax.set_axis_off()
    # escala gráfica (10 km) e seta do norte
    x0, y0 = xmin + 1500, ymin + 500
    ax.plot([x0, x0 + 10_000], [y0, y0], color="black", linewidth=3)
    ax.text(x0 + 5_000, y0 + 900, "10 km", ha="center", fontsize=8)
    ax.annotate("N", xy=(xmax, ymax - 1500), xytext=(xmax, ymax - 6500), ha="center", fontsize=10, fontweight="bold",
                arrowprops={"arrowstyle": "-|>", "color": "black"})


def mapa_mes(eventos_mes, anteriores, zonas, projeto_gdf, rodovias, titulo, destino):
    fig, ax = plt.subplots(figsize=(8, 8))
    desenhar_base(ax, zonas, projeto_gdf, rodovias)
    if len(anteriores):
        anteriores.plot(ax=ax, color="#bdbdbd", edgecolor="none")
    for classe, g in eventos_mes.groupby("classe"):
        g.buffer(250).plot(ax=ax, color=CLASSES[classe][1], alpha=0.25)  # halo para enxergar polígonos pequenos
        g.plot(ax=ax, color=CLASSES[classe][1], edgecolor="black", linewidth=0.4)
    for _, ev in eventos_mes.nlargest(5, "area_ha").iterrows():
        p = ev.geometry.representative_point()
        ax.annotate(ev["id_evento"], (p.x, p.y), xytext=(6, 6), textcoords="offset points", fontsize=7,
                    bbox={"boxstyle": "round,pad=0.2", "fc": "white", "alpha": 0.8, "lw": 0})
    legenda = [Patch(color=CLASSES[c][1], label=CLASSES[c][0]) for c in CLASSES if c in set(eventos_mes["classe"])]
    legenda += [Patch(color="#bdbdbd", label="Eventos de meses anteriores"),
                Patch(facecolor="white", edgecolor="#1b5e20", label="Limite do projeto")]
    ax.legend(handles=legenda, loc="upper left", fontsize=8, frameon=True)
    ax.set_title(titulo, fontsize=12, loc="left")
    fig.text(0.01, 0.01, "Fontes: DETER/INPE, GLAD/UMD, MapBiomas Alerta (dados sintéticos) · SIRGAS 2000 / UTM 22S",
             fontsize=7, color="#666")
    fig.tight_layout()
    fig.savefig(destino, dpi=130)
    plt.close(fig)


def relatorio_html(ev, periodo, png, destino):
    img = base64.b64encode(png.read_bytes()).decode()
    zona_ha = {z: ev[f"ha_{z}"].sum() for z in ZONAS}
    tabela = ev.sort_values(["prioridade", "area_ha"], key=lambda s: s.map({"Alta": 0, "Média": 1, "Baixa": 2}) if s.name == "prioridade" else -s)
    # Os campos de texto vêm de feeds externos (DETER/GLAD/MapBiomas): sempre escapar antes de ir para o HTML.
    e = lambda v: escape(str(v), quote=True)  # noqa: E731
    linhas = "".join(
        f"<tr class='p{e(r.prioridade[:1])}'><td>{e(r.id_evento)}</td><td>{r.data_deteccao:%d/%m}</td>"
        f"<td>{e(CLASSES[r.classe][0])}</td><td>{e(r.zona)}</td><td>{r.area_ha:.1f}</td><td>{e(r.fontes)}</td>"
        f"<td>{r.dist_rodovia_km:.1f}</td><td>{r.lat:.5f}, {r.lon:.5f}</td><td>{e(r.prioridade)}</td></tr>"
        for r in tabela.itertuples())
    kpi = lambda rotulo, valor: f"<div class='kpi'><b>{valor}</b><span>{rotulo}</span></div>"
    html = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Alertas {periodo:%m/%Y}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#222}}
h1{{font-size:22px}} .kpis{{display:flex;gap:12px;flex-wrap:wrap}} .kpi{{border:1px solid #ddd;border-radius:8px;padding:10px 14px}}
.kpi b{{display:block;font-size:20px}} .kpi span{{font-size:12px;color:#666}} table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border-bottom:1px solid #eee;padding:5px;text-align:left}} tr.pA td:last-child{{color:#c0392b;font-weight:bold}}
img{{max-width:100%}} .nota{{font-size:12px;color:#666}}</style></head><body>
<h1>Relatório de alertas de desmatamento · {periodo:%m/%Y}</h1>
<p>Projeto Rio Tapiri · zonas: área do projeto, cinturão de {CINTURAO_M // 1000} km e entorno de {ENTORNO_M // 1000} km.</p>
<div class="kpis">{kpi("eventos novos", len(ev))}{kpi("hectares no total", f"{ev['area_ha'].sum():.1f}")}
{kpi("ha dentro do projeto", f"{zona_ha[ZONAS[0]]:.1f}")}{kpi("ha no cinturão", f"{zona_ha[ZONAS[1]]:.1f}")}
{kpi("prioridade alta", (ev['prioridade'] == 'Alta').sum())}</div>
<img src="data:image/png;base64,{img}" alt="Mapa dos alertas do mês">
<h2>Eventos para verificação</h2><table><tr><th>ID</th><th>Detecção</th><th>Classe</th><th>Zona</th><th>Área (ha)</th>
<th>Fontes</th><th>Rodovia (km)</th><th>Coordenadas</th><th>Prioridade</th></tr>{linhas}</table>
<p class="nota">Prioridade alta: evento dentro do projeto, ou com 10 ha ou mais no cinturão. O arquivo KML do mês abre no
Google Earth e em apps de campo (Avenza, QField). Dados sintéticos para portfólio.</p></body></html>"""
    destino.write_text(html, encoding="utf-8")


def processar_mes(periodo, eventos, zonas, projeto_gdf, rodovias):
    pasta = OUT / f"{periodo:%Y-%m}"
    pasta.mkdir(parents=True, exist_ok=True)
    meses = eventos["data_deteccao"].dt.to_period("M")
    ev = eventos[meses == periodo]
    colunas = ["id_evento", "data_deteccao", "classe", "zona", "area_ha", "fontes", "n_fontes",
               "dist_projeto_km", "dist_rodovia_km", "prioridade", "lat", "lon"]
    ev[colunas].round({"area_ha": 2}).to_csv(pasta / "eventos.csv", index=False)
    if len(ev):
        kml = ev[colunas].assign(Name=ev["id_evento"], Description=ev["classe"].map(lambda c: CLASSES[c][0]) + " · " + ev["prioridade"],
                                 data_deteccao=ev["data_deteccao"].dt.strftime("%Y-%m-%d"), geometry=ev.geometry)
        gpd.GeoDataFrame(kml, crs=UTM).to_crs("EPSG:4326").to_file(pasta / "eventos.kml", driver="KML")
    png = pasta / "mapa.png"
    mapa_mes(ev, eventos[meses < periodo], zonas, projeto_gdf, rodovias,
             f"Alertas de desmatamento · {periodo:%m/%Y} · {len(ev)} eventos, {ev['area_ha'].sum():.0f} ha", png)
    relatorio_html(ev, periodo, png, pasta / "relatorio.html")
    log.info("%s: %d eventos, %.1f ha (%d prioridade alta)", periodo, len(ev), ev["area_ha"].sum(), (ev["prioridade"] == "Alta").sum())


def resumo_anual(eventos):
    eventos = eventos.assign(mes=eventos["data_deteccao"].dt.month)
    tab = eventos.groupby("mes")[[f"ha_{z}" for z in ZONAS]].sum().reindex(range(1, 13), fill_value=0)
    tab.columns = ZONAS
    tab.round(1).assign(eventos=eventos.groupby("mes").size()).fillna(0).to_csv(OUT / "resumo_anual.csv")

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 4.5), gridspec_kw={"width_ratios": [1.6, 1]})
    tab.plot.bar(stacked=True, ax=a1, color=["#2e7d32", "#f9a825", "#bdbdbd"], width=0.8)
    a1.set_xticklabels(["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"], rotation=0)
    a1.set(title="Área com alertas por mês e zona (ha)", xlabel="", ylabel="ha")
    a1.spines[["top", "right"]].set_visible(False)

    so = eventos.loc[eventos["n_fontes"] == 1, "fontes"].value_counts()
    multi = (eventos["n_fontes"] > 1).sum()
    barras = pd.Series({**{f"Só {f}": so.get(f, 0) for f in ["GLAD", "DETER", "MapBiomas"]}, "2 ou 3 fontes": multi})
    barras.plot.barh(ax=a2, color=["#d4a017", "#c0392b", "#7f8c8d", "#34495e"])
    for i, v in enumerate(barras):
        a2.text(v + 1, i, str(v), va="center")
    a2.invert_yaxis()
    a2.set(title="Quem detectou cada evento", xlabel="eventos")
    a2.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "resumo_anual.png", dpi=130)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mes", help="mês no formato AAAA-MM (padrão: todos)")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(OUT / "monitor.log", encoding="utf-8")])

    projeto_gdf = gpd.read_file(DATA / "area_projeto.geojson").to_crs(UTM)
    rodovias = gpd.read_file(DATA / "rodovias.geojson").to_crs(UTM)
    projeto = projeto_gdf.union_all()
    zonas = montar_zonas(projeto)
    eventos = classificar_zonas(consolidar(ler_alertas()), zonas, projeto, rodovias)

    periodos = [pd.Period(args.mes, "M")] if args.mes else sorted(eventos["data_deteccao"].dt.to_period("M").unique())
    for periodo in periodos:
        processar_mes(periodo, eventos, zonas, projeto_gdf, rodovias)
    if not args.mes:
        resumo_anual(eventos)
        log.info("Ano: %d eventos, %.0f ha; %.0f%% detectados por mais de uma fonte", len(eventos),
                 eventos["area_ha"].sum(), 100 * (eventos["n_fontes"] > 1).mean())


if __name__ == "__main__":
    main()
