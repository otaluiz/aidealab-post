"""Índice Brutal v2: carrossel em camadas, PIL puro. Ver FILOSOFIA.md.
uso: python engine.py carrossel.json [out_dir]

Camadas (de trás pra frente): fundo + grade -> palavra fantasma -> forma -> recorte (P&B, sombra)
-> título -> pílula -> ícones -> moldura.

JSON: {"tema":"aidealab"|"otalogia","slides":[...]}, campos por slide:
  tipo      capa|frase|lista|cta
  fundo     tinta|papel|grita  (padrão alterna)
  palavras  [linhas do título]; [colchetes] = serifa itálica na cor que grita
  pilula    texto curto num selo girado
  apoio     frase pequena
  recorte   png com alpha (pessoa/objeto); fica embaixo à direita, texto em cima
  fantasma  palavra gigante vazada atrás do recorte
  forma     circulo|estrela|faixa
  icones    [asterisco, seta, cursor, busca]
  meio_tom  true = recorte em retícula de jornal
  objetos   [{png, x, y, h, rot?, pb?, meio_tom?}] assets recortados soltos, com sombra
  janela    {titulo, texto, x, y, w, rot?} janela de sistema retrô
Topo do JSON: "personagens": [hook, cta] alterna as pessoas (ex. Luiz na capa, Wel no CTA; inverter no próximo).
  itens     (lista)
"""
import json, re, sys, pathlib, random, math
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter, ImageEnhance

W, H, M = 1080, 1440, 72
AQUI = pathlib.Path(__file__).parent
F = lambda nome, t: ImageFont.truetype(str(AQUI / "fonts" / nome), t)
DISPLAY, SERIF, MONO, SANS = "BigShoulders-Bold.ttf", "InstrumentSerif-Italic.ttf", "GeistMono-Regular.ttf", "InstrumentSans-Regular.ttf"

TEMAS = {
    "aidealab": dict(tinta="#0A0E16", papel="#E9EEF4", grita="#2F7BFF", grita_papel="#1C5FE0",
                     marca="AIDEA LAB", sub="MARKETING & IA", handle="@idea_lab7"),
    "otalogia": dict(tinta="#0B0B12", papel="#ECE6DA", grita="#FF5A1F", grita_papel="#E8480F",
                     marca="OTALOGIA", sub="CREATIVE TECHNOLOGIST", handle="@otalogia"),
}


def cores(t, fundo):
    return {"papel": (t["papel"], t["tinta"], t["grita_papel"]),
            "grita": (t["grita"], t["papel"], t["tinta"])}.get(fundo, (t["tinta"], t["papel"], t["grita"]))


def rgba(hexa, a=255):
    return tuple(int(hexa[k:k + 2], 16) for k in (1, 3, 5)) + (a,)


def camada():
    return Image.new("RGBA", (W, H), (0, 0, 0, 0))


def grao(img, forca=16, seed=7):
    rnd = random.Random(seed)
    ruido = Image.frombytes("L", (W // 2, H // 2), bytes(rnd.randrange(256) for _ in range(W * H // 4))).resize((W, H))
    return Image.blend(img, Image.merge("RGB", (ruido,) * 3), forca / 255)


def ajusta(texto, largura, fonte=DISPLAY, maximo=420):
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    t = maximo
    while t > 20 and d.textlength(texto, font=F(fonte, t)) > largura:
        t -= 3
    return t


def quebra(d, texto, fonte, largura):
    linhas, atual = [], ""
    for p in texto.split():
        teste = (atual + " " + p).strip()
        if d.textlength(teste, font=fonte) <= largura:
            atual = teste
        else:
            linhas.append(atual); atual = p
    return linhas + [atual]


# ---------- camadas ----------

def grade(img, tx):
    c = camada(); d = ImageDraw.Draw(c)
    for x in range(0, W, 60):
        d.line((x, 0, x, H), fill=rgba(tx, 14))
    for y in range(0, H, 60):
        d.line((0, y, W, y), fill=rgba(tx, 14))
    img.alpha_composite(c)


def fantasma(img, palavra, y, tx):
    """Palavra gigante só no contorno, atrás de tudo (profundidade tipográfica)."""
    c = camada(); d = ImageDraw.Draw(c)
    s = ajusta(palavra.upper(), W * 1.15, maximo=600)
    d.text((-30, y), palavra.upper(), font=F(DISPLAY, s), fill=(0, 0, 0, 0), stroke_width=3, stroke_fill=rgba(tx, 60))
    img.alpha_composite(c)


def estrela(cx, cy, r1, r2, n=14, rot=0):
    return [(cx + (r1 if k % 2 == 0 else r2) * math.cos(rot + k * math.pi / n),
             cy + (r1 if k % 2 == 0 else r2) * math.sin(rot + k * math.pi / n)) for k in range(2 * n)]


def forma(img, tipo, caixa, ac, tx):
    c = camada(); d = ImageDraw.Draw(c)
    x0, y0, x1, y1 = caixa; cx, cy = (x0 + x1) / 2, (y0 + y1) / 2; r = (x1 - x0) / 2
    if tipo == "circulo":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba(ac))
        d.ellipse((cx - r - 26, cy - r - 26, cx + r + 26, cy + r + 26), outline=rgba(tx, 90), width=2)
    elif tipo == "estrela":
        d.polygon(estrela(cx, cy, r, r * .78, 16, .1), fill=rgba(ac))
    elif tipo == "faixa":
        for k, dx in enumerate((-r * .1, r * .55)):
            d.rounded_rectangle((cx + dx, y0 - 200, cx + dx + r * .4, H + 50), radius=int(r * .2), fill=rgba(ac, 255 - k * 90))
    img.alpha_composite(c)


def recorte(img, caminho, caixa, sombra_cor, meio=False):
    """Pessoa/objeto P&B contrastado, ancorado embaixo à direita, com sombra de profundidade."""
    im = Image.open(caminho).convert("RGBA")
    im = im.crop(im.getbbox())
    x0, y0, x1, y1 = caixa
    esc = min((x1 - x0) / im.width, (y1 - y0) / im.height)
    im = im.resize((int(im.width * esc), int(im.height * esc)), Image.LANCZOS)
    a = im.getchannel("A")
    pb = ImageEnhance.Contrast(ImageOps.grayscale(im)).enhance(1.25)
    im = meio_tom(im) if meio else Image.merge("RGBA", (pb, pb, pb, a))
    x, y = int(x1 - im.width), int(y1 - im.height)
    sombra = camada()
    sombra.paste(Image.new("RGBA", im.size, rgba(sombra_cor, 150)), (x + 18, y + 22), a)
    img.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(22)))
    img.alpha_composite(im, (x, y))
    return x, y


def titulo(img, linhas, y, tx, ac, largura, tam=None, bg="#000000"):
    """Linhas em caixa-alta condensada; [trecho] vira serifa itálica na cor que grita."""
    d = ImageDraw.Draw(img)
    for l in linhas:
        serif = l.startswith("[")
        txt = l.strip("[]") if serif else l.upper()
        fonte = SERIF if serif else DISPLAY
        s = tam or ajusta(txt, largura, fonte, maximo=230 if serif else 210)
        if serif and tam:
            s = int(s * 1.1)
        f = F(fonte, s); bb = f.getbbox(txt)
        d.text((M, y - bb[1]), txt, font=f, fill=ac if serif else tx,
               stroke_width=7 if serif else 0, stroke_fill=bg)
        y += bb[3] - bb[1] + int(s * .1)
    return y


def pilula(img, texto, x, y, fundo, cor, rot=-4):
    f = F(SANS, 38); w = int(ImageDraw.Draw(img).textlength(texto, font=f))
    p = Image.new("RGBA", (w + 64, 76), (0, 0, 0, 0)); d = ImageDraw.Draw(p)
    d.rounded_rectangle((0, 0, w + 63, 75), radius=38, fill=rgba(fundo))
    d.text((32, 14), texto, font=f, fill=rgba(cor))
    p = p.rotate(rot, expand=True, resample=Image.BICUBIC)
    img.alpha_composite(p, (int(x), int(y)))


def icone(img, nome, cx, cy, r, cor, tx):
    c = camada(); d = ImageDraw.Draw(c); k = rgba(cor)
    if nome == "asterisco":
        for a in range(6):
            ang = a * math.pi / 6
            dx, dy = math.cos(ang) * r, math.sin(ang) * r
            d.line((cx - dx, cy - dy, cx + dx, cy + dy), fill=k, width=int(r * .42))
        d.ellipse((cx - r * .3, cy - r * .3, cx + r * .3, cy + r * .3), fill=k)
    elif nome == "seta":
        d.rounded_rectangle((cx - r, cy - r, cx + r, cy + r), radius=8, outline=rgba(tx), width=4)
        d.line((cx - r * .45, cy + r * .45, cx + r * .45, cy - r * .45), fill=rgba(tx), width=5)
        d.line((cx - r * .05, cy - r * .45, cx + r * .45, cy - r * .45), fill=rgba(tx), width=5)
        d.line((cx + r * .45, cy - r * .45, cx + r * .45, cy + r * .05), fill=rgba(tx), width=5)
    elif nome == "cursor":
        pts = [(0, 0), (0, 1), (.28, .74), (.46, 1.1), (.6, 1.03), (.43, .68), (.8, .68)]
        d.polygon([(cx + x * r * 1.4 - r * .5, cy + y * r * 1.4 - r * .7) for x, y in pts], fill=k, outline=rgba(tx), width=3)
    elif nome == "busca":
        d.rounded_rectangle((cx - r * 4, cy - r * .55, cx + r * 4, cy + r * .55), radius=int(r * .55), fill=rgba(tx))
        d.ellipse((cx + r * 2.9, cy - r * .3, cx + r * 3.4, cy + r * .2), outline=k, width=5)
        d.line((cx + r * 3.35, cy + r * .15, cx + r * 3.6, cy + r * .4), fill=k, width=5)
        d.text((cx - r * 3.5, cy - 20), "como vender mais?", font=F(SANS, 34), fill=k)
    img.alpha_composite(c.filter(ImageFilter.GaussianBlur(.6)))


def meio_tom(im, passo=9):
    """Retícula de jornal no recorte (pontos pretos sobre branco), mantendo o alpha."""
    a = im.getchannel("A"); g = ImageOps.grayscale(im)
    out = Image.new("L", im.size, 255); d = ImageDraw.Draw(out)
    pg = g.resize((max(1, im.width // passo), max(1, im.height // passo)))
    for y in range(pg.height):
        for x in range(pg.width):
            r = (1 - pg.getpixel((x, y)) / 255) * passo * .72
            if r > .6:
                cx, cy = x * passo + passo / 2, y * passo + passo / 2
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    return Image.merge("RGBA", (out, out, out, a))


def objeto(img, base, o):
    """Asset recortado solto: {png, x, y, h, rot?, pb?, meio_tom?}. Sombra de profundidade sempre."""
    im = Image.open(base / o["png"]).convert("RGBA"); im = im.crop(im.getbbox())
    h = o["h"]; im = im.resize((int(im.width * h / im.height), h), Image.LANCZOS)
    if o.get("meio_tom"):
        im = meio_tom(im)
    elif o.get("pb"):
        g = ImageEnhance.Contrast(ImageOps.grayscale(im)).enhance(1.2); im = Image.merge("RGBA", (g, g, g, im.getchannel("A")))
    if o.get("rot"):
        im = im.rotate(o["rot"], expand=True, resample=Image.BICUBIC)
    x, y = int(o["x"] - im.width / 2), int(o["y"] - im.height / 2)
    sombra = camada(); sombra.paste(Image.new("RGBA", im.size, (0, 0, 0, 140)), (x + 14, y + 18), im.getchannel("A"))
    img.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(16)))
    img.alpha_composite(im, (x, y))


def janela(img, j, tx, ac, bg):
    """Janela de sistema retrô: {titulo, texto, x, y, w, rot?}."""
    w = j["w"]; f = F(DISPLAY, j.get("tam", 96)); d0 = ImageDraw.Draw(img)
    linhas = quebra(d0, j["texto"].upper(), f, w - 60)
    h = 70 + len(linhas) * int(f.size * .95) + 40
    p = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0)); d = ImageDraw.Draw(p)
    d.rectangle((12, 12, w + 15, h + 15), fill=(0, 0, 0, 160))
    d.rectangle((0, 0, w, h), fill=rgba(bg), outline=rgba(tx), width=3)
    d.rectangle((0, 0, w, 52), fill=rgba(ac), outline=rgba(tx), width=3)
    d.text((18, 12), j["titulo"], font=F(MONO, 24), fill=rgba(bg))
    for k in range(3):
        d.rectangle((w - 40 - k * 38, 12, w - 14 - k * 38, 40), fill=rgba(bg), outline=rgba(tx), width=2)
    y = 70
    for l in linhas:
        d.text((30, y), l, font=f, fill=rgba(tx)); y += int(f.size * .95)
    if j.get("rot"):
        p = p.rotate(j["rot"], expand=True, resample=Image.BICUBIC)
    img.alpha_composite(p, (int(j["x"]), int(j["y"])))


def moldura(d, t, i, n, tx, ac):
    mono = F(MONO, 22)
    d.text((M, M - 8), t["marca"], font=mono, fill=tx)
    d.text((M, M + 20), t["sub"], font=mono, fill=ac)
    idx = f"{i:02d} / {n:02d}"
    d.text((W - M - d.textlength(idx, font=mono), M - 8), idx, font=mono, fill=tx)
    d.rounded_rectangle((M, H - M - 46, W - M, H - M + 4), radius=25, fill=tx)
    d.text((M + 26, H - M - 34), t["handle"], font=mono, fill=t["tinta"] if tx != t["tinta"] else t["papel"])
    if i < n:
        d.text((W - M - 56, H - M - 36), "→", font=F(SANS, 30), fill=ac)
    else:
        d.ellipse((W - M - 40, H - M - 30, W - M - 22, H - M - 12), fill=ac)


# ---------- slides ----------

def slide(s, t, i, n, base):
    fundo = s.get("fundo") or ("papel" if i % 2 == 0 else "tinta")
    bg, tx, ac = cores(t, fundo)
    img = Image.new("RGBA", (W, H), rgba(bg))
    grade(img, tx)
    util = W - 2 * M
    tipo = s["tipo"]

    if tipo in ("capa", "cta", "frase"):
        com_recorte = bool(s.get("recorte"))
        largura = util * .62 if com_recorte and tipo == "frase" else util
        y_txt = 190
        tam = 120 if tipo == "frase" else None
        if s.get("fantasma"):
            fantasma(img, s["fantasma"], 560, tx)
        # mede o título antes, para o recorte entrar logo abaixo (cabelo atrás da última linha)
        y_fim = titulo(Image.new("RGBA", (W, H)), s["palavras"], y_txt, tx, ac, largura, tam)
        if com_recorte:
            topo = max(y_fim - 60, 520) if tipo != "frase" else 640
            caixa = (M + 60, topo, W - M + 40, H)  # sangra embaixo, atrás do rodapé
            if s.get("forma"):
                r = (caixa[2] - caixa[0]) * .42
                cx, cy = caixa[2] - (caixa[2] - caixa[0]) * .45, caixa[1] + (caixa[3] - caixa[1]) * .45
                forma(img, s["forma"], (cx - r, cy - r, cx + r, cy + r), ac, tx)
            recorte(img, base / s["recorte"], caixa, "#000000", s.get("meio_tom", False))
        elif s.get("forma"):
            forma(img, s["forma"], (W * .5, H * .52, W * .5 + 620, H * .52 + 620), ac, tx)
        titulo(img, s["palavras"], y_txt, tx, ac, largura, tam, bg)
        if s.get("pilula"):
            pilula(img, s["pilula"], M, y_fim + 20, ac, bg if fundo != "grita" else tx)
        if s.get("apoio"):
            f = F(SANS, 34); d = ImageDraw.Draw(img); yy = y_fim + (120 if s.get("pilula") else 30)
            for l in quebra(d, s["apoio"], f, util * (.34 if s.get("recorte") else .46)):
                d.text((M, yy), l, font=f, fill=tx); yy += 44
    elif tipo == "lista":
        y = titulo(img, s["palavras"], 190, tx, ac, util, bg=bg)
        d = ImageDraw.Draw(img); f = F(SANS, 44)
        y += 50; passo = min(190, (H - M - 140 - y) // max(1, len(s["itens"])))
        for k, it in enumerate(s["itens"], 1):
            meio = y + (passo - 24) / 2
            d.rounded_rectangle((M, y, W - M, y + passo - 24), radius=28, outline=tx, width=2)
            d.ellipse((M + 24, meio - 34, M + 92, meio + 34), fill=ac)
            d.text((M + 58, meio), f"{k}", font=F(DISPLAY, 46), fill=bg, anchor="mm")
            d.text((M + 120, meio), it, font=f, fill=tx, anchor="lm")
            y += passo

    for o in s.get("objetos", []):
        objeto(img, base, o)
    if s.get("janela"):
        janela(img, s["janela"], tx, ac, bg)
    for k, nome in enumerate(s.get("icones", [])):
        pos = [(W - M - 70, 300), (M + 90, H - M - 200), (W - M - 120, H - M - 330), (W / 2, H - M - 140)][k % 4]
        if nome == "busca":
            pos = (W / 2 - 40, H - M - 120)
        icone(img, nome, *pos, 52, ac, tx)

    moldura(ImageDraw.Draw(img), t, i, n, tx, ac)
    return grao(img.convert("RGB"))


def main():
    src = pathlib.Path(sys.argv[1]); dados = json.loads(src.read_text(encoding="utf-8"))
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else src.parent / "png"); out.mkdir(parents=True, exist_ok=True)
    t, sl = TEMAS[dados["tema"]], dados["slides"]
    # personagens: [hook, cta]; capa/cta sem recorte recebem um cada. Próximo carrossel inverte a ordem.
    pers = dados.get("personagens")
    for s in sl:
        if pers and not s.get("recorte") and s["tipo"] in ("capa", "cta"):
            s["recorte"] = pers[0 if s["tipo"] == "capa" else 1]
    for i, s in enumerate(sl, 1):
        slide(s, t, i, len(sl), src.parent).save(out / f"slide-{i:02d}.png")
    print(out, len(sl))


if __name__ == "__main__":
    main()
