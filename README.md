# 🛰️ Monitoramento Automático de Alertas de Desmatamento

🇧🇷 Português · [🇺🇸 English](README.en.md)

Pipeline que, todo mês, junta os alertas de desmatamento de **três sistemas de monitoramento** (estilo DETER/INPE, GLAD/GFW e MapBiomas Alerta), elimina as detecções duplicadas e entrega um **relatório pronto para a equipe de campo** de um projeto de conservação/REDD+. O relatório traz mapa, tabela priorizada, coordenadas e KML.

![Mapa do mês](outputs/2025-08/mapa.png)

## 🖥️ Relatório de exemplo
**[Abrir o relatório de agosto de 2025 →](https://ailtoncastro22.github.io/demos/relatorio_alertas_2025-08.html)**: o boletim mensal completo, com resumo, mapa, eventos priorizados com link das coordenadas e encaminhamentos.

## 🎯 Desafio
Projetos de carbono e áreas protegidas precisam responder rápido a cada novo desmatamento. Na prática, porém:
- cada sistema publica em **formato, projeção e data diferentes**;
- o mesmo desmatamento aparece em **2 ou 3 fontes**, com contornos e datas um pouco diferentes, e somar tudo **infla a área**;
- a equipe de campo não precisa de shapefile: precisa saber **onde ir primeiro**.

Fazer isso à mão no QGIS todo mês leva horas e está sujeito a erro. Aqui, roda num comando.

## ⚙️ Como funciona
```mermaid
flowchart LR
  A[DETER<br/>SIRGAS 2000] --> P[Padroniza<br/>esquema, datas, UTM]
  B[GLAD<br/>WGS84] --> P
  C[MapBiomas<br/>WGS84] --> P
  P --> D[Consolida<br/>sobreposições em eventos]
  D --> Z[Zonas:<br/>projeto · cinturão 10 km · entorno 20 km]
  Z --> R[Prioriza<br/>e mede distâncias]
  R --> S[Mapa PNG · KML · CSV<br/>relatório HTML]
```

1. **Padronização:** lê as 3 fontes, unifica nomes de campos e formatos de data (`2025-10-03`, `2025/10/03`, `03/10/2025`) e reprojeta tudo para **SIRGAS 2000 / UTM 22S**, para medir áreas em hectares e distâncias em metros.
2. **Consolidação:** polígonos que se sobrepõem viram **um único evento**. A data do evento é a da 1ª detecção. A classe vem do DETER, que é a mais detalhada, depois do MapBiomas. Eventos só do GLAD ficam como "perda florestal sem classe".
3. **Zonas:** a área de cada evento é dividida entre área do projeto, **cinturão de 10 km** (como o *leakage belt* das metodologias REDD+) e entorno de 20 km.
4. **Priorização:** **alta** quando o evento está dentro do projeto ou tem ≥ 10 ha no cinturão. Para cada evento, calcula também a distância à rodovia e ao limite do projeto.
5. **Saídas por mês** em `outputs/AAAA-MM/`:
   - `mapa.png`: **prancha A4** no padrão dos relatórios de monitoramento, com grade de coordenadas UTM, escala numérica e gráfica, rosa dos ventos, mapa de localização, área por zona e carimbo (projeção, fontes, período, elaboração);
   - `relatorio.html`: **boletim mensal** autocontido (pode ir por e-mail ou ser impresso em A4), com resumo em texto, comparação com o mês anterior, área por zona e classe, mapa, tabela priorizada com link das coordenadas e encaminhamentos por prioridade (campo, imagem de alta resolução ou acompanhamento);
   - `eventos.kml` (abre no Google Earth, Avenza e QField) e `eventos.csv`.

   No fim, um `resumo_anual`. O layout cartográfico fica em `src/cartografia.py`, reaproveitável em outros mapas.

![Relatório HTML](outputs/relatorio_previa.png)

## 🔍 Resultados (ano de 2025, dados sintéticos)
- **272 alertas** das 3 fontes viraram **149 eventos** únicos. Somar os alertas direto contaria várias vezes o mesmo desmatamento.
- **114 eventos (1.358 ha)** caíram dentro do raio de 20 km. **Agosto** foi o pior mês (32 eventos, 290 ha), puxado pelas queimadas da estação seca.
- **63%** dos eventos foram vistos por mais de uma fonte. O GLAD sozinho trouxe **31 eventos** que os outros não pegaram, 20 deles com menos de 3 ha, abaixo da área mínima do DETER. Por isso vale cruzar as fontes.

![Resumo anual](outputs/resumo_anual.png)

## 📐 Metodologias de referência
O fluxo reproduz uma rotina comum no **monitoramento de projetos REDD+** certificados:
- **Verra (VCS):** [VM0048 v1.0 — Reducing Emissions from Deforestation and Forest Degradation](https://verra.org/documents/methodology-for-reducing-emissions-from-deforestation-and-forest-degradation), com o módulo [VMD0055 v1.1 — Estimation of Emission Reductions from Avoiding Unplanned Deforestation](https://verra.org/documents/vmd0055-estimation-emission-reductions-from-avoiding-unplanned-deforestation-v1-1). O projeto precisa acompanhar o desmatamento que ocorre na área do projeto e no entorno (deslocamento de atividade/vazamento), e os alertas mensais servem de sinal precoce antes do mapeamento oficial de cada período de monitoramento. A alocação da linha de base usa a ferramenta [VT0007 — Unplanned Deforestation Allocation (UDef-A)](https://verra.org/documents/vt0007-unplanned-deforestation-allocation-v1-0).
- **[Cercarbono](https://www.cercarbono.com/):** a metodologia integral **M/LU-REDD+** (desmatamento e degradação evitados) também exige monitoramento periódico da área do projeto e do vazamento.

> Este repositório é uma **simplificação didática** com dados sintéticos: mostra a lógica geoespacial por trás dessas etapas, mas não substitui a aplicação integral das metodologias, das ferramentas oficiais nem da validação/verificação por terceiros.

## 🗂️ Dados
| Arquivo | Conteúdo |
|---|---|
| `data/alertas/deter.geojson` | Alertas com classe (corte raso, degradação, queimada, mineração), SIRGAS 2000 |
| `data/alertas/glad.geojson` | Alertas de perda florestal com nível de confiança, WGS84 |
| `data/alertas/mapbiomas.geojson` | Alertas validados, WGS84 |
| `data/area_projeto.geojson`, `data/rodovias.geojson` | Limite do projeto e rodovias |
| `data/ufs_ibge.geojson` | Limites estaduais do IBGE (API de malhas, qualidade mínima), usados só no mapa de localização |

> ⚠️ **Dados sintéticos** gerados por `src/gerar_dados.py`, imitando o formato de cada sistema. Para usar dados reais:
> [TerraBrasilis/DETER](https://terrabrasilis.dpi.inpe.br/) · [Global Forest Watch (GLAD/RADD)](https://data.globalforestwatch.org/) · [MapBiomas Alerta](https://alerta.mapbiomas.org/).
> As três oferecem download ou API. O passo de leitura é o único que muda.

## ▶️ Como rodar
```bash
pip install -r requirements.txt
python src/gerar_dados.py
python src/monitorar.py               # todos os meses + resumo anual
python src/monitorar.py --mes 2025-10 # só um mês
```
Para rodar todo mês sozinho, agende no Agendador de Tarefas do Windows ou no `cron`, como no [projeto 06](https://github.com/ailtoncastro22/06-automacao-relatorios).

## 🛠️ Tecnologias
Python · GeoPandas · Shapely · pyogrio (KML) · Matplotlib · cartografia (layout A4) · SIRGAS 2000 / UTM · automação de relatórios
