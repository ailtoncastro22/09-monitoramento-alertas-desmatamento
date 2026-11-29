"""Elementos de layout cartográfico (prancha A4 paisagem) no padrão dos mapas de relatórios de
monitoramento de projetos REDD+: moldura, grade UTM, escala numérica e gráfica, rosa dos ventos,
mapa de localização e carimbo com as informações técnicas."""
import math

import matplotlib.patheffects as pe
from matplotlib.patches import Circle, Polygon, Rectangle

TINTA, VERDE = "#15241C", "#1F5E3F"
HALO = [pe.withStroke(linewidth=2.6, foreground="white")]
A4 = (11.69, 8.27)  # polegadas, paisagem
ESCALAS = [25_000, 50_000, 100_000, 150_000, 200_000, 250_000, 300_000, 350_000, 400_000, 500_000, 1_000_000]


def numero(v, casas=0):
    """Número no formato brasileiro (1.234,5)."""
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def extensao_em_escala(ax, fig, bounds, margem=0.03):
    """Escolhe a menor escala 'redonda' em que os limites cabem no quadro e devolve
    (escala, xmin, ymin, xmax, ymax) centrados nos dados, sem distorção."""
    pos = ax.get_position()
    larg_papel = pos.width * fig.get_figwidth() * 0.0254   # metros no papel
    alt_papel = pos.height * fig.get_figheight() * 0.0254
    xmin, ymin, xmax, ymax = bounds
    precisa = max((xmax - xmin) / larg_papel, (ymax - ymin) / alt_papel) * (1 + margem)
    escala = next((e for e in ESCALAS if e >= precisa), ESCALAS[-1])
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
    w, h = larg_papel * escala / 2, alt_papel * escala / 2
    return escala, cx - w, cy - h, cx + w, cy + h


def grade_utm(ax, passo=10_000):
    """Grade de quadrícula UTM com coordenadas nas quatro bordas."""
    (xmin, xmax), (ymin, ymax) = ax.get_xlim(), ax.get_ylim()
    xs = range(int(math.ceil(xmin / passo) * passo), int(xmax), passo)
    ys = range(int(math.ceil(ymin / passo) * passo), int(ymax), passo)
    ax.set_xticks(list(xs), [f"{numero(x)} E" for x in xs])
    ax.set_yticks(list(ys), [f"{numero(y)} N" for y in ys], rotation=90, va="center")
    ax.tick_params(labelsize=6, colors="#333", direction="in", length=5, width=0.6,
                   top=True, right=True, labeltop=True, labelright=True, pad=3)
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.grid(color="#7a7a7a", linewidth=0.3, alpha=0.6, linestyle=(0, (6, 4)))
    ax.set_axisbelow(False)
    for s in ax.spines.values():
        s.set_linewidth(1.1)
        s.set_color(TINTA)


def escala_grafica(ax, escala):
    """Barra de escala alternada (0 · ¼ · ½ · 1) com a escala numérica embaixo."""
    (xmin, xmax), (ymin, ymax) = ax.get_xlim(), ax.get_ylim()
    largura = xmax - xmin
    total = next(t for t in [40_000, 20_000, 10_000, 5_000, 2_000, 1_000] if t <= largura * 0.3)
    segs = [0, total / 8, total / 4, total / 2, total]
    x0, y0, alt = xmin + largura * 0.035, ymin + largura * 0.045, largura * 0.0075
    caixa = max(total + largura * 0.05, largura * 0.27)  # cabe a barra e o texto da escala numérica
    ax.add_patch(Rectangle((x0 - largura * 0.015, y0 - largura * 0.032), caixa, largura * 0.07,
                           facecolor="white", edgecolor="#999", linewidth=0.5, alpha=0.92, zorder=10))
    for i, (a, b) in enumerate(zip(segs[:-1], segs[1:])):
        for linha, cor in [(0, "black" if i % 2 == 0 else "white"), (1, "white" if i % 2 == 0 else "black")]:
            ax.add_patch(Rectangle((x0 + a, y0 + linha * alt), b - a, alt, facecolor=cor, edgecolor="black",
                                   linewidth=0.5, zorder=11))
    for s in [0, total / 4, total / 2, total]:
        ax.text(x0 + s, y0 + alt * 2.6, numero(s / 1000, 1 if s % 1000 else 0),
                ha="center", va="bottom", fontsize=6.5, zorder=11)
    ax.text(x0 + total + largura * 0.018, y0 + alt * 2.6, "km", fontsize=6.5, va="bottom", zorder=11)
    ax.text(x0 - largura * 0.015 + caixa / 2, y0 - alt * 1.2, f"Escala 1:{numero(escala)}  (impressão em A4)", ha="center", va="top",
            fontsize=6.5, color="#333", zorder=11)


def rosa_dos_ventos(fig, ax, x, y, tamanho=0.1):
    """Rosa dos ventos de 8 pontas, com as pontas cardeais em duas cores (estilo cartográfico clássico).
    (x, y) e tamanho em fração da figura."""
    larg = tamanho * fig.get_figheight() / fig.get_figwidth()
    rosa = fig.add_axes([x - larg / 2, y - tamanho / 2, larg, tamanho], zorder=12)
    rosa.set_xlim(-1.45, 1.45)
    rosa.set_ylim(-1.45, 1.6)
    rosa.set_aspect("equal")
    rosa.set_axis_off()
    rosa.add_patch(Circle((0, 0), 1.18, facecolor="white", edgecolor="none", alpha=0.85))
    rosa.add_patch(Circle((0, 0), 0.62, fill=False, edgecolor=TINTA, linewidth=0.6))
    rosa.add_patch(Circle((0, 0), 0.56, fill=False, edgecolor=TINTA, linewidth=0.3))

    def ponta(angulo, comp, base):
        a = math.radians(angulo)
        ponta_xy = (comp * math.sin(a), comp * math.cos(a))
        esq = (base * math.sin(a - math.pi / 2), base * math.cos(a - math.pi / 2))
        dir_ = (base * math.sin(a + math.pi / 2), base * math.cos(a + math.pi / 2))
        rosa.add_patch(Polygon([(0, 0), esq, ponta_xy], facecolor=TINTA, edgecolor=TINTA, linewidth=0.5))
        rosa.add_patch(Polygon([(0, 0), dir_, ponta_xy], facecolor="white", edgecolor=TINTA, linewidth=0.5))

    for ang in [45, 135, 225, 315]:
        ponta(ang, 0.72, 0.13)
    for ang in [90, 180, 270]:
        ponta(ang, 1.05, 0.2)
    ponta(0, 1.2, 0.22)  # norte maior
    rosa.text(0, 1.28, "N", ha="center", va="bottom", fontsize=11, fontweight="bold", color=TINTA,
              path_effects=HALO)
    return rosa


def mapa_localizacao(fig, rect, ufs, uf_destaque, ponto, titulo="Localização"):
    """Mapa de situação: Brasil por UF, UF do projeto em destaque e o projeto marcado."""
    loc = fig.add_axes(rect)
    ufs.plot(ax=loc, color="#ECE8DC", edgecolor="#9a9a8a", linewidth=0.35)
    ufs[ufs["uf"] == uf_destaque].plot(ax=loc, color="#CFE0C9", edgecolor=VERDE, linewidth=0.7)
    loc.scatter([ponto.x], [ponto.y], s=46, marker="*", color="#B23A1E", edgecolor="white", linewidth=0.5, zorder=5)
    for _, r in ufs.iterrows():
        if r.geometry.area > 9:  # só rotula as UFs grandes para não poluir
            p = r.geometry.representative_point()
            loc.text(p.x, p.y, r["uf"], fontsize=5, ha="center", va="center", color="#666")
    loc.set_xlim(-75, -33)
    loc.set_ylim(-34.5, 6)
    loc.set_xlabel("")
    loc.set_ylabel("")
    loc.set_xticks([])
    loc.set_yticks([])
    loc.set_facecolor("#F4F7F9")
    for s in loc.spines.values():
        s.set_linewidth(0.6)
        s.set_color("#666")
    loc.set_title(titulo, fontsize=7.5, fontweight="bold", loc="left", color=TINTA, pad=3)
    return loc


def moldura(fig):
    """Moldura dupla da prancha."""
    fig.add_artist(Rectangle((0.006, 0.008), 0.988, 0.984, transform=fig.transFigure, fill=False,
                             linewidth=1.6, edgecolor=TINTA))
    fig.add_artist(Rectangle((0.011, 0.015), 0.978, 0.970, transform=fig.transFigure, fill=False,
                             linewidth=0.5, edgecolor=TINTA))


def carimbo(fig, x, y, larg, linhas):
    """Quadro de informações técnicas em formato de tabela: [(rótulo, valor), ...] de cima para baixo."""
    alt_linha = 0.027
    for i, (rotulo, valor) in enumerate(linhas):
        yi = y - (i + 1) * alt_linha
        fig.add_artist(Rectangle((x, yi), larg, alt_linha, transform=fig.transFigure, fill=False,
                                 linewidth=0.5, edgecolor="#8a8a7a"))
        fig.text(x + 0.005, yi + alt_linha / 2, rotulo.upper(), fontsize=5.3, color="#666", va="center",
                 fontweight="bold")
        fig.text(x + 0.07, yi + alt_linha / 2, valor, fontsize=6.3, color=TINTA, va="center")
    return y - len(linhas) * alt_linha
