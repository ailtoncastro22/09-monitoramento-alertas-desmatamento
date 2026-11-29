"""Monitoramento mensal de alertas de desmatamento para um projeto de conservação/REDD+.

1. Lê alertas de 3 fontes (DETER, GLAD, MapBiomas) e padroniza esquema, datas e projeção
2. Consolida detecções sobrepostas no mesmo evento (sem contar o mesmo desmatamento 2 vezes)
3. Classifica cada evento por zona: área do projeto, cinturão de 10 km e entorno de 20 km
4. Gera, para cada mês: prancha A4 do mapa (PNG), KML para campo, CSV e relatório HTML; e um resumo anual

Uso:
    python src/monitorar.py               # todos os meses + resumo anual
    python src/monitorar.py --mes 2025-10 # apenas um mês
"""
import argparse
import base64
import logging
from datetime import date
from html import escape
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle

import cartografia as carto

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
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]
PROJETO, UF_PROJETO = "Projeto REDD+ Rio Tapiri", "PA"
AUTOR = "Ailton Mereles De Castro Junior"
CRS_NOME = "SIRGAS 2000 / UTM zona 22S (EPSG:31982)"
FONTES = "DETER/INPE, GLAD/UMD, MapBiomas Alerta, IBGE"
ESTILO_ZONAS = {  # zona: (preenchimento, contorno, estilo da linha, legenda)
    ZONAS[2]: ("#F1EFE7", "#8F8A78", (0, (5, 3)), "Entorno monitorado (10–20 km)"),
    ZONAS[1]: ("#FAEFCB", "#B8902A", (0, (5, 3)), "Cinturão de vazamento (0–10 km)"),
    ZONAS[0]: ("#D8E9D0", carto.VERDE, "-", "Área do projeto"),
}
COR_PRIORIDADE = {"Alta": "#B23A1E", "Média": "#B8860B", "Baixa": "#5F6B63"}


def _rotulo_zona(ax, geom, texto, cor):
    """Rótulo logo abaixo do topo de um buffer de zona."""
    ax.text(geom.centroid.x, geom.bounds[3] - 1200, texto, ha="center", va="top", fontsize=7, style="italic", color=cor,
            path_effects=carto.HALO, zorder=4)


def mapa_mes(periodo, eventos_mes, anteriores, zonas, projeto_gdf, rodovias, ufs, destino):
    """Prancha A4 paisagem: mapa do mês com grade UTM e elementos cartográficos + painel lateral."""
    fig = plt.figure(figsize=carto.A4)
    fig.patch.set_facecolor("white")
    carto.moldura(fig)
    ax = fig.add_axes([0.045, 0.075, 0.64, 0.85])
    escala, xmin, ymin, xmax, ymax = carto.extensao_em_escala(ax, fig, zonas.total_bounds)
    ax.set_facecolor("#FBFBF8")
    projeto = projeto_gdf.union_all()

    # zonas, de fora para dentro
    for zona in [ZONAS[2], ZONAS[1], ZONAS[0]]:
        cor, borda, ls, _ = ESTILO_ZONAS[zona]
        z = zonas[zonas["zona"] == zona]
        z.plot(ax=ax, color=cor, edgecolor="none", zorder=1)
    for geom, (_, borda, ls, _), lw in [(projeto.buffer(ENTORNO_M), ESTILO_ZONAS[ZONAS[2]], 0.8),
                                       (projeto.buffer(CINTURAO_M), ESTILO_ZONAS[ZONAS[1]], 0.8),
                                       (projeto, ESTILO_ZONAS[ZONAS[0]], 1.9)]:
        gpd.GeoSeries([geom.boundary], crs=UTM).plot(ax=ax, color=borda, linewidth=lw, linestyle=ls, zorder=3)
    _rotulo_zona(ax, projeto.buffer(ENTORNO_M), "Entorno 20 km", "#6E6A5A")
    _rotulo_zona(ax, projeto.buffer(CINTURAO_M), "Cinturão 10 km", "#8C6A12")

    # rodovias com contorno (federal) e tracejado (vicinal)
    fed, vic = rodovias[rodovias["tipo"] == "federal"], rodovias[rodovias["tipo"] != "federal"]
    vic.plot(ax=ax, color="#6B6B6B", linewidth=0.9, linestyle=(0, (4, 2)), zorder=2)
    fed.plot(ax=ax, color="#4A4A4A", linewidth=3.2, zorder=2)
    fed.plot(ax=ax, color="#F0B44C", linewidth=1.8, zorder=2)
    for _, r in rodovias.iterrows():
        p = r.geometry.interpolate(0.9 if r["tipo"] == "federal" else 0.15, normalized=True)
        ax.text(p.x + 900, p.y, r["nome"], fontsize=6.5, color="#333",
                fontweight="bold" if r["tipo"] == "federal" else "normal", path_effects=carto.HALO, zorder=4)

    # eventos de meses anteriores e do mês
    if len(anteriores):
        anteriores.plot(ax=ax, color="#A9A9A0", edgecolor="none", zorder=4)
    for classe, g in eventos_mes.groupby("classe"):
        cor = CLASSES[classe][1]
        pts = g.representative_point()
        ax.scatter(pts.x, pts.y, s=np.clip(14 + g["area_ha"] * 3.2, 14, 120), color=cor, alpha=0.30, linewidth=0, zorder=5)
        g.plot(ax=ax, color=cor, edgecolor=carto.TINTA, linewidth=0.35, zorder=6)
        ax.scatter(pts.x, pts.y, s=9, color=cor, edgecolor=carto.TINTA, linewidth=0.4, zorder=6)
    centro = projeto.centroid
    ax.text(centro.x - 3000, centro.y + 7000, "PROJETO\nRIO TAPIRI", ha="center", va="center", fontsize=8.5, color=carto.VERDE,
            fontweight="bold", alpha=0.75, linespacing=1.2, zorder=4)

    # rótulos dos eventos de prioridade alta (os maiores, para não poluir)
    altas = eventos_mes[eventos_mes["prioridade"] == "Alta"].nlargest(10, "area_ha")
    for i, (_, ev) in enumerate(altas.iterrows()):
        p = ev.geometry.representative_point()
        # rótulo empurrado para fora do centro do projeto, alternando a altura para reduzir sobreposição
        dx = 16 if p.x >= centro.x else -16
        dy = (12 if p.y >= centro.y else -12) + (6 if i % 2 else -6)
        ax.annotate(ev["id_evento"], (p.x, p.y), xytext=(dx, dy), textcoords="offset points", fontsize=6.3,
                    ha="left" if dx > 0 else "right", va="center", color=COR_PRIORIDADE["Alta"], fontweight="bold",
                    path_effects=carto.HALO, zorder=8,
                    arrowprops={"arrowstyle": "-", "color": COR_PRIORIDADE["Alta"], "linewidth": 0.6, "shrinkB": 3})

    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal")
    carto.grade_utm(ax)
    carto.escala_grafica(ax, escala)
    pos = ax.get_position()
    carto.rosa_dos_ventos(fig, ax, pos.x1 - 0.045, pos.y1 - 0.07)

    # ------------------------------------------------ painel lateral
    x0, larg = 0.715, 0.27
    fig.text(x0, 0.952, "BOLETIM DE MONITORAMENTO DE DESMATAMENTO", fontsize=6.5, color=carto.VERDE,
             fontweight="bold", va="top")
    fig.text(x0, 0.928, PROJETO, fontsize=13.5, color=carto.TINTA, fontweight="bold", va="top")
    fig.text(x0, 0.888, f"Alertas detectados em {MESES[periodo.month - 1]} de {periodo.year}", fontsize=9,
             color="#4B5A50", va="top")
    fig.add_artist(Line2D([x0, x0 + larg], [0.862, 0.862], transform=fig.transFigure, color=carto.TINTA, linewidth=0.8))
    numeros = [(len(eventos_mes), "eventos novos"), (carto.numero(eventos_mes["area_ha"].sum(), 1), "hectares"),
               ((eventos_mes["prioridade"] == "Alta").sum(), "prioridade alta")]
    for i, (v, rot) in enumerate(numeros):
        xi = x0 + i * larg / 3
        fig.text(xi, 0.852, str(v), fontsize=15, fontweight="bold", va="top",
                 color=COR_PRIORIDADE["Alta"] if i == 2 else carto.TINTA)
        fig.text(xi, 0.815, rot, fontsize=6.8, color="#4B5A50", va="top")

    # legenda
    classes = [c for c in CLASSES if c in set(eventos_mes["classe"])]
    simbolos = [Line2D([], [], linestyle="none", marker="o", markersize=6, markerfacecolor=CLASSES[c][1],
                       markeredgecolor=carto.TINTA, markeredgewidth=0.5, label=CLASSES[c][0]) for c in classes]
    simbolos += [Patch(color="#A9A9A0", label="Eventos de meses anteriores"),
                 Line2D([], [], linestyle="none", color=COR_PRIORIDADE["Alta"], marker="$\\mathbf{EV}$", markersize=10,
                        label="Código de evento de prioridade alta")]
    simbolos += [Patch(facecolor=ESTILO_ZONAS[z][0], edgecolor=ESTILO_ZONAS[z][1], linewidth=1.2 if z == ZONAS[0] else 0.8,
                       linestyle="-" if z == ZONAS[0] else "--", label=ESTILO_ZONAS[z][3]) for z in ZONAS]
    simbolos += [Line2D([], [], color="#F0B44C", linewidth=2.2,
                        path_effects=[pe.Stroke(linewidth=3.6, foreground="#4A4A4A"), pe.Normal()], label="Rodovia federal"),
                 Line2D([], [], color="#6B6B6B", linewidth=0.9, linestyle=(0, (4, 2)), label="Estrada vicinal")]
    leg = fig.add_axes([x0, 0.5, larg, 0.295])
    leg.set_axis_off()
    leg.legend(handles=simbolos, loc="upper left", title="LEGENDA", alignment="left", frameon=False, fontsize=7,
               title_fontproperties={"weight": "bold", "size": 7.5}, handlelength=2.4, labelspacing=0.6, borderaxespad=0)
    fig.text(x0, 0.497, "Círculo claro em volta do evento: tamanho proporcional à área.", fontsize=5.8, color="#666",
             style="italic")

    # localização + área por zona
    carto.mapa_localizacao(fig, [x0, 0.225, 0.125, 0.205], ufs, UF_PROJETO, projeto_gdf.to_crs(ufs.crs).union_all().centroid)
    xt, wb = x0 + 0.14, 0.13
    fig.text(xt, 0.452, "ÁREA DO MÊS POR ZONA", fontsize=6.3, fontweight="bold", color=carto.TINTA, va="top")
    total = eventos_mes["area_ha"].sum() or 1
    for i, z in enumerate(ZONAS):
        ha = eventos_mes[f"ha_{z}"].sum()
        yi = 0.415 - i * 0.065
        fig.text(xt, yi, ESTILO_ZONAS[z][3].split(" (")[0], fontsize=6.3, color="#4B5A50", va="top")
        fig.text(xt + wb, yi, f"{carto.numero(ha, 1)} ha", fontsize=6.3, color=carto.TINTA, va="top", ha="right",
                 fontweight="bold")
        fig.add_artist(Rectangle((xt, yi - 0.03), wb, 0.008, transform=fig.transFigure, color="#E7E2D3"))
        fig.add_artist(Rectangle((xt, yi - 0.03), wb * ha / total, 0.008, transform=fig.transFigure,
                                 color=ESTILO_ZONAS[z][1]))

    carto.carimbo(fig, x0, 0.19, larg, [
        ("Projeção", CRS_NOME),
        ("Fontes", FONTES),
        ("Período", f"01/{periodo:%m/%Y} a {periodo.end_time:%d/%m/%Y}"),
        ("Elaboração", AUTOR),
        ("Emissão", f"{date.today():%d/%m/%Y}"),
        ("Observação", "Dados sintéticos para portfólio"),
    ])
    fig.savefig(destino, dpi=150, facecolor="white")
    plt.close(fig)


def _paragrafo_resumo(ev, anterior, periodo):
    n, ha = len(ev), ev["area_ha"].sum()
    mes = f"{MESES[periodo.month - 1]} de {periodo.year}"
    if not n:
        return f"Nenhum evento novo de desmatamento foi detectado em {mes} na área monitorada."
    dentro = int((ev["zona"] == ZONAS[0]).sum())
    var = ""
    if len(anterior) and anterior["area_ha"].sum() > 0:
        d = (ha - anterior["area_ha"].sum()) / anterior["area_ha"].sum() * 100
        var = f", {'um aumento' if d >= 0 else 'uma redução'} de {abs(d):.0f}% na área em relação ao mês anterior"
    principal = ev.groupby("classe")["area_ha"].sum().idxmax()
    no_projeto = ("Nenhum evento ocorreu" if not dentro else
                  f"{dentro} {'evento ocorreu' if dentro == 1 else 'eventos ocorreram'}")
    altas = int((ev["prioridade"] == "Alta").sum())
    return (f"Em {mes} foram consolidados <b>{n} eventos novos</b>, somando <b>{carto.numero(ha, 1)} ha</b>{var}. "
            f"{no_projeto} dentro da área do projeto, e a classe com maior área foi "
            f"<b>{escape(CLASSES[principal][0].lower())}</b>. "
            f"{altas} {'evento tem' if altas == 1 else 'eventos têm'} prioridade alta e deve{'' if altas == 1 else 'm'} "
            f"ser verificado{'' if altas == 1 else 's'} primeiro.")


def relatorio_html(ev, anterior, periodo, png, destino):
    """Boletim mensal autocontido (abre offline e pode ir por e-mail)."""
    img = base64.b64encode(png.read_bytes()).decode()
    # Os campos de texto vêm de feeds externos (DETER/GLAD/MapBiomas): sempre escapar antes de ir para o HTML.
    e = lambda v: escape(str(v), quote=True)  # noqa: E731
    n = carto.numero
    ordem = {"Alta": 0, "Média": 1, "Baixa": 2}
    tabela = ev.assign(_o=ev["prioridade"].map(ordem)).sort_values(["_o", "area_ha"], ascending=[True, False])
    fontes = lambda s: "".join(f"<span class='chip'>{e(f)}</span>" for f in str(s).split("+"))  # noqa: E731
    linhas = "".join(
        f"<tr><td><span class='pri p{ordem[r.prioridade]}'>{e(r.prioridade)}</span></td><td class='mono'>{e(r.id_evento)}</td>"
        f"<td>{r.data_deteccao:%d/%m}</td><td class='nw'><i class='dot' style='background:{CLASSES[r.classe][1]}'></i>{e(CLASSES[r.classe][0])}</td>"
        f"<td class='nw'>{e(r.zona)}</td><td class='num'>{n(r.area_ha, 1)}</td><td class='nw'>{fontes(r.fontes)}</td>"
        f"<td class='num'>{n(r.dist_rodovia_km, 1)}</td><td class='mono'>{r.lat:.5f}, {r.lon:.5f}"
        f"<a href='https://www.google.com/maps?q={r.lat:.5f},{r.lon:.5f}' target='_blank' rel='noopener' "
        f"title='Abrir no mapa'>↗</a></td></tr>"
        for r in tabela.itertuples())
    total = ev["area_ha"].sum() or 1
    zonas = "".join(
        f"<tr><td><i class='sq' style='background:{ESTILO_ZONAS[z][0]};border-color:{ESTILO_ZONAS[z][1]}'></i>{ESTILO_ZONAS[z][3]}</td>"
        f"<td class='num'>{n(ev[f'ha_{z}'].sum(), 1)}</td><td class='barra'><span style='width:{ev[f'ha_{z}'].sum() / total * 100:.1f}%;"
        f"background:{ESTILO_ZONAS[z][1]}'></span></td><td class='num'>{ev[f'ha_{z}'].sum() / total * 100:.0f}%</td></tr>"
        for z in ZONAS)
    por_classe = ev.groupby("classe").agg(eventos=("id_evento", "size"), ha=("area_ha", "sum")).sort_values("ha", ascending=False)
    classes = "".join(
        f"<tr><td><i class='dot' style='background:{CLASSES[r.Index][1]}'></i>{e(CLASSES[r.Index][0])}</td><td class='num'>{r.eventos}</td>"
        f"<td class='num'>{n(r.ha, 1)}</td></tr>" for r in por_classe.itertuples())
    cont = ev["prioridade"].value_counts()

    def delta(atual, ant, casas=0, unidade=""):
        if not len(anterior):
            return "<small>sem mês anterior</small>"
        d = atual - ant
        seta = "▲" if d > 0 else ("▼" if d < 0 else "=")
        return f"<small class='{'up' if d > 0 else 'down'}'>{seta} {n(abs(d), casas)}{unidade} vs. mês anterior</small>"

    kpi = lambda rot, valor, extra="", cls="": f"<div class='kpi {cls}'><span>{rot}</span><b>{valor}</b>{extra}</div>"  # noqa: E731
    mes_ext = f"{MESES[periodo.month - 1]} de {periodo.year}"
    html = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Relatório de alertas de desmatamento · {periodo:%m/%Y} · {PROJETO}</title>
<style>
:root{{--tinta:#15241C;--suave:#4B5A50;--verde:#1F5E3F;--papel:#F2EFE6;--linha:#DDD7C6;--alta:#B23A1E;--media:#9A6F00}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--papel);color:var(--tinta);font:14px/1.55 "Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif}}
.folha{{max-width:1120px;margin:28px auto;background:#fff;border:1px solid var(--linha);box-shadow:0 18px 40px -28px rgba(21,36,28,.45)}}
header{{background:var(--tinta);color:#E8EDE6;padding:26px 40px 22px;border-bottom:4px solid var(--verde)}}
.selo{{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:#9CC9AE;font-weight:600}}
h1{{font-size:26px;line-height:1.2;margin:6px 0 4px;color:#fff;font-weight:650}}
header p{{margin:0;color:#B9C6BC}} .meta{{display:flex;flex-wrap:wrap;gap:6px 28px;margin-top:16px;font-size:12px;color:#B9C6BC}}
.meta b{{color:#fff;font-weight:600;margin-right:4px}} main{{padding:8px 40px 28px}} section{{padding:22px 0 10px;border-bottom:1px solid var(--linha)}}
section:last-of-type{{border-bottom:0}} h2{{font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--verde);margin:0 0 12px}}
h2 em{{font-style:normal;color:#A39C86;margin-right:8px}} .lead{{font-size:15px;max-width:82ch;margin:0 0 16px}}
.kpis{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}} .kpi{{border:1px solid var(--linha);border-radius:6px;padding:12px 14px;background:#FCFBF8}}
.kpi span{{display:block;font-size:11.5px;color:var(--suave)}} .kpi b{{display:block;font-size:26px;line-height:1.15;font-weight:650;font-variant-numeric:tabular-nums}}
.kpi small{{font-size:11px;color:var(--suave)}} .kpi small.up{{color:var(--alta)}} .kpi small.down{{color:var(--verde)}}
.kpi.alerta{{border-left:4px solid var(--alta)}} .kpi.alerta b{{color:var(--alta)}}
.duas{{display:grid;grid-template-columns:1.3fr 1fr;gap:28px}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}} th{{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--suave);font-weight:600;border-bottom:1.5px solid var(--tinta);padding:6px 8px}}
td{{border-bottom:1px solid #ECE8DC;padding:6px 8px;vertical-align:middle}} tbody tr:hover{{background:#F7F5EF}}
.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}} th.num{{text-align:right}} .mono{{font-family:Consolas,"Cascadia Mono",monospace;font-size:12px;white-space:nowrap}}
.nw{{white-space:nowrap}} .mono a{{color:var(--verde);text-decoration:none;font-weight:700;margin-left:6px}}
code{{font-family:Consolas,"Cascadia Mono",monospace;font-size:.92em;background:#F1EFE7;padding:0 4px;border-radius:3px}}
.dot{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px;border:1px solid rgba(0,0,0,.35)}}
.sq{{display:inline-block;width:12px;height:12px;margin-right:7px;border:1.5px solid;vertical-align:-1px}}
.barra{{width:38%}} .barra span{{display:block;height:8px;border-radius:2px}}
.chip{{display:inline-block;font-size:10.5px;padding:1px 6px;margin:1px 3px 1px 0;border-radius:3px;background:#EEF1EC;color:#33443A;border:1px solid #D9DFD6}}
.pri{{display:inline-block;min-width:54px;text-align:center;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px}}
.p0{{background:#F6DED6;color:var(--alta)}} .p1{{background:#F5EBCB;color:var(--media)}} .p2{{background:#E9ECE8;color:#5F6B63}}
figure{{margin:0}} figure img{{width:100%;border:1px solid var(--linha);display:block}}
figcaption{{font-size:12px;color:var(--suave);margin-top:8px}} figcaption b{{color:var(--tinta)}}
.acoes{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}} .acao{{border:1px solid var(--linha);border-top:4px solid;border-radius:6px;padding:12px 14px;font-size:13px}}
.acao h3{{margin:0 0 4px;font-size:14px}} .acao p{{margin:0;color:var(--suave)}}
.nota{{font-size:12.5px;color:var(--suave);columns:2;column-gap:32px}} .nota p{{margin:0 0 8px;break-inside:avoid}} .nota b{{color:var(--tinta)}}
.nota a{{color:var(--verde)}} footer{{display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:14px 40px;font-size:11.5px;color:var(--suave);background:#FAF8F2;border-top:1px solid var(--linha)}}
@media (max-width:820px){{header,main,footer{{padding-left:18px;padding-right:18px}} .kpis{{grid-template-columns:repeat(2,1fr)}}
 .duas,.acoes{{grid-template-columns:1fr}} .nota{{columns:1}} .tabela{{overflow-x:auto}}}}
@media print{{body{{background:#fff}} .folha{{margin:0;border:0;box-shadow:none;max-width:none}} section{{break-inside:avoid-page}}
 tr{{break-inside:avoid}} @page{{size:A4;margin:12mm}} header,.pri,.kpi,.barra span{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}}}
</style></head><body><div class="folha">
<header>
<div class="selo">Boletim de monitoramento de desmatamento · REDD+</div>
<h1>Relatório de alertas de desmatamento · {periodo:%m/%Y}</h1>
<p>{PROJETO} · Pará · alertas detectados em {mes_ext}</p>
<div class="meta"><span><b>Período</b>01/{periodo:%m/%Y} a {periodo.end_time:%d/%m/%Y}</span><span><b>Área monitorada</b>projeto + cinturão de {CINTURAO_M // 1000} km + entorno de {ENTORNO_M // 1000} km</span>
<span><b>Fontes</b>DETER/INPE · GLAD/UMD · MapBiomas Alerta</span><span><b>Emissão</b>{date.today():%d/%m/%Y}</span></div>
</header><main>
<section><h2><em>01</em>Resumo do período</h2>
<p class="lead">{_paragrafo_resumo(ev, anterior, periodo)}</p>
<div class="kpis">{kpi("Eventos novos", len(ev), delta(len(ev), len(anterior)))}
{kpi("Área total (ha)", n(ev['area_ha'].sum(), 1), delta(ev['area_ha'].sum(), anterior['area_ha'].sum(), 1, " ha"))}
{kpi("Dentro do projeto (ha)", n(ev[f'ha_{ZONAS[0]}'].sum(), 1))}{kpi("No cinturão de 10 km (ha)", n(ev[f'ha_{ZONAS[1]}'].sum(), 1))}
{kpi("Prioridade alta", cont.get('Alta', 0), "<small>verificar primeiro</small>", "alerta")}</div></section>

<section><h2><em>02</em>Onde e o quê</h2><div class="duas">
<table><thead><tr><th>Zona</th><th class="num">ha</th><th></th><th class="num">%</th></tr></thead><tbody>{zonas}</tbody></table>
<table><thead><tr><th>Classe</th><th class="num">Eventos</th><th class="num">ha</th></tr></thead><tbody>{classes}</tbody></table>
</div></section>

<section><h2><em>03</em>Mapa do mês</h2><figure><img src="data:image/png;base64,{img}" alt="Mapa dos alertas de desmatamento de {mes_ext}">
<figcaption><b>Figura 1.</b> Eventos de desmatamento consolidados em {mes_ext}, por classe, sobre as zonas de monitoramento do projeto.
Os códigos marcam os eventos de prioridade alta. A prancha A4 também é entregue em <code>mapa.png</code>.</figcaption></figure></section>

<section><h2><em>04</em>Eventos para verificação</h2><div class="tabela"><table><thead><tr><th>Prioridade</th><th>ID</th><th>Detecção</th><th>Classe</th><th>Zona</th>
<th class="num">Área (ha)</th><th>Fontes</th><th class="num">Rodovia (km)</th><th>Coordenadas (lat, lon)</th></tr></thead><tbody>{linhas}</tbody></table></div></section>

<section><h2><em>05</em>Encaminhamentos</h2><div class="acoes">
<div class="acao" style="border-top-color:{COR_PRIORIDADE['Alta']}"><h3>{cont.get('Alta', 0)} · Prioridade alta</h3><p>Vistoria em campo ou sobrevoo com drone. Registrar fotos, responsável e causa provável. Levar o <code>eventos.kml</code> no Avenza ou QField.</p></div>
<div class="acao" style="border-top-color:{COR_PRIORIDADE['Média']}"><h3>{cont.get('Média', 0)} · Prioridade média</h3><p>Confirmar com imagem de maior resolução (Sentinel-2 ou Planet) e incluir na próxima rota de campo, se confirmado.</p></div>
<div class="acao" style="border-top-color:{COR_PRIORIDADE['Baixa']}"><h3>{cont.get('Baixa', 0)} · Prioridade baixa</h3><p>Acompanhar a expansão nos próximos ciclos. Entram no registro de desmatamento do entorno para a análise de vazamento.</p></div>
</div></section>

<section><h2><em>06</em>Nota metodológica</h2><div class="nota">
<p><b>Consolidação.</b> Alertas das três fontes que se sobrepõem viram um único evento, para não contar o mesmo desmatamento mais de uma vez. A data é a da primeira detecção e a classe vem do DETER, depois do MapBiomas. Eventos vistos só pelo GLAD ficam como perda florestal sem classe.</p>
<p><b>Zonas.</b> Área do projeto, cinturão de {CINTURAO_M // 1000} km (como o <i>leakage belt</i> das metodologias REDD+) e entorno de {ENTORNO_M // 1000} km. Áreas e distâncias calculadas em {CRS_NOME}.</p>
<p><b>Prioridade.</b> Alta: evento dentro do projeto ou com 10 ha ou mais no cinturão. Média: demais eventos no cinturão. Baixa: entorno.</p>
<p><b>Referências.</b> Verra <a href="https://verra.org/documents/methodology-for-reducing-emissions-from-deforestation-and-forest-degradation" target="_blank" rel="noopener">VM0048</a> e módulo <a href="https://verra.org/documents/vmd0055-estimation-emission-reductions-from-avoiding-unplanned-deforestation-v1-1" target="_blank" rel="noopener">VMD0055</a>. Os alertas são sinal precoce e não substituem o mapeamento oficial de cada período de monitoramento.</p>
<p><b>Arquivos do mês.</b> <code>mapa.png</code> (prancha A4), <code>eventos.kml</code> (Google Earth, Avenza, QField), <code>eventos.csv</code> e este relatório.</p>
</div></section>
</main>
<footer><span>Elaboração: {AUTOR} · Geoprocessamento</span><span>Dados sintéticos para portfólio</span></footer>
</div></body></html>"""
    destino.write_text(html, encoding="utf-8")


def processar_mes(periodo, eventos, zonas, projeto_gdf, rodovias, ufs):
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
    mapa_mes(periodo, ev, eventos[meses < periodo], zonas, projeto_gdf, rodovias, ufs, png)
    relatorio_html(ev, eventos[meses == periodo - 1], periodo, png, pasta / "relatorio.html")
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
    ufs = gpd.read_file(DATA / "ufs_ibge.geojson")  # só para o mapa de localização
    projeto = projeto_gdf.union_all()
    zonas = montar_zonas(projeto)
    eventos = classificar_zonas(consolidar(ler_alertas()), zonas, projeto, rodovias)

    periodos = [pd.Period(args.mes, "M")] if args.mes else sorted(eventos["data_deteccao"].dt.to_period("M").unique())
    for periodo in periodos:
        processar_mes(periodo, eventos, zonas, projeto_gdf, rodovias, ufs)
    if not args.mes:
        resumo_anual(eventos)
        log.info("Ano: %d eventos, %.0f ha; %.0f%% detectados por mais de uma fonte", len(eventos),
                 eventos["area_ha"].sum(), 100 * (eventos["n_fontes"] > 1).mean())


if __name__ == "__main__":
    main()
