# canvas: engine "Índice Brutal"

Engine de carrossel em PIL puro (sem navegador), 1080x1440, temas `aidealab` e `otalogia`. Direção visual em `FILOSOFIA.md`, tirada de pins do Pinterest.

```
python engine.py exemplos/aidealab.json [out_dir]       # formato do JSON no topo do engine.py
python scrape_pinterest.py "brutalist typography poster" 10   # baixa refs em refs/ (fora do git)
```

Tipos: `capa`, `frase`, `lista`, `cta`, montados em camadas (grade, palavra fantasma, forma, recorte P&B com sombra, título, pílula, ícones). Campos no topo do `engine.py`. `[linha]` vira serifa itálica na cor que grita. Recortes: Luiz (otalogia) e Wel (aidealab), PNG com alpha (rembg). Fontes OFL em `fonts/`.

## Versões

- `v2-camadas` (tag): camadas com recorte, forma, ícones e pílula.
- v3 mix: `personagens` no topo do JSON alterna Luiz e Wel entre hook e CTA no aidealab; `objetos` (assets recortados soltos com sombra, P&B ou retícula), `janela` (janela de sistema retrô) e `meio_tom`. Assets gerados no Soul 2.0 em `assets_mix/` (originais em `assets_mix/raw/`). Exemplo: `exemplos/aidealab_mix.json`.
