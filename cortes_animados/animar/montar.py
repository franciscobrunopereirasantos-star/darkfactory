"""Monta o index.html do HyperFrames a partir de um roteiro de cenas (JSON). Cópia do montar.py do módulo no PC,
com a fonte Archivo Black embutida (assets/) para o render sem tela no runner.
Uso: python montar.py roteiro.json pasta_do_projeto"""
import json, sys, html
import kit
from layout import ESCALA, ETIQ_TOPO, LETRAS, PESSOA_ALT, PESSOA_TOPO, TOPO_COMPACTO, compactar, fonte_etiqueta, sufixo

rot = json.load(open(sys.argv[1], encoding="utf-8"))
proj = sys.argv[2]
DUR = rot["duracao"]
def corrigir(pal, pares):
    norm = lambda s: s.strip(".,?!:").lower()
    for de, para in pares:
        de = de.split(); i = 0; novo = []
        while i < len(pal):
            if [norm(w[0]) for w in pal[i:i+len(de)]] == [norm(x) for x in de]:
                fim = pal[i+len(de)-1]; pont = fim[0][-1] if fim[0][-1] in ".,?!:" else ""
                ps = para.split()
                for j, t in enumerate(ps):
                    a = pal[i][1] + (fim[2]-pal[i][1]) * j/len(ps); b = pal[i][1] + (fim[2]-pal[i][1]) * (j+1)/len(ps)
                    novo.append([t + (pont if j == len(ps)-1 else ""), round(a,2), round(b,2)])
                i += len(de)
            else:
                novo.append(pal[i]); i += 1
        pal = novo
    return pal
if "palavras_arquivo" in rot:
    rot["palavras"] = [w for w in json.load(open(rot["palavras_arquivo"], encoding="utf-8")) if w[1] < DUR]
rot["palavras"] = corrigir(rot["palavras"], rot.get("correcoes", []))
TOPO = 1040  # altura da area da animacao
# modos de tela: animacao (tela cheia), dividida (animacao em cima, pessoa embaixo), pessoa (pessoa num quadro de papel)
MODOS = rot.get("modos")
# na dividida a faixa termina onde a pessoa começa (40% da tela)
LEG_TOPO = {"dividida": PESSOA_TOPO - 180, "animacao": 1530, "pessoa": 1290}
FAIXA_TOPO = {"dividida": PESSOA_TOPO - 230, "animacao": 1480, "pessoa": 1240}
def modo_em(t):
    for md in (MODOS or []):
        if md["ini"] <= t < md["fim"]: return md["modo"]
    return "dividida"
fundo = []
if MODOS:
    v = rot["videos"]
    for mi, md in enumerate(MODOS):
        a, b, mo = md["ini"], md["fim"], md["modo"]; d = f"{b-a:.3f}"
        base = f'class="clip" data-start="{a}" data-duration="{d}"'
        if mo == "dividida":
            fundo.append(f'<video id="vd{mi}" {base} data-track-index="0" data-media-start="{a}" muted playsinline src="{v["dividida"]}" class="clip vdiv"></video>'.replace('class="clip" data-start', 'data-start'))
            fundo.append(f'<img id="pp{mi}" {base} data-track-index="2" src="assets/papel-rasgado.png" alt="" style="position:absolute;left:0;top:{PESSOA_TOPO - 1140}px;width:1080px;height:1100px;z-index:2" />')
        else:
            fundo.append(f'<img id="pp{mi}" {base} data-track-index="2" src="assets/papel-cheio.jpg" alt="" style="position:absolute;left:0;top:0;width:1080px;height:1920px;z-index:2" />')
        if mo == "pessoa":
            fundo.append(f'<div id="qd{mi}" {base} data-track-index="4" style="position:absolute;left:28px;top:556px;width:1024px;height:612px;background:#fbf8f2;transform:rotate(-1.5deg);box-shadow:6px 12px 0 rgba(42,31,23,.3);z-index:3"></div>')
            fundo.append(f'<video id="vq{mi}" data-start="{a}" data-duration="{d}" data-track-index="5" data-media-start="{a}" muted playsinline src="{v["quadro"]}" class="clip vquad"></video>')
        fundo.append(f'<img id="fx{mi}" {base} data-track-index="6" src="assets/faixa-rasgada.png" alt="" style="position:absolute;left:0;top:{FAIXA_TOPO[mo]}px;width:1080px;height:260px;z-index:5" />')
    if rot.get("audio"):
        fundo.append(f'<audio id="voz" class="clip" data-start="0" data-duration="{DUR}" data-track-index="7" data-volume="1" src="{rot["audio"]}"></audio>')

css_el, html_el, js = [], [], []
# Curvas nomeadas (skill movimento-profissional; nenhum movimento linear)
CURVAS = {
    "entrada": "power3.out",
    "entrada_viva": "back.out(1.6)",
    "pulo": "back.out(2.2)",
    "saida": "power2.in",
    "queda": "bounce.out",
    "impacto": "power4.in",
    "susto": "elastic.out(1.2, 0.25)",
    "respira": "sine.inOut",
    "contagem": "power2.out",
    "legenda": "back.out(3)",
}

def svg_de(el):
    if el["tipo"] == "boneco":
        return f'<svg viewBox="0 0 200 300" width="100%" height="100%">{kit.boneco(**el.get("estilo", {}))}</svg>'
    icone = kit.grafico_caindo if el["nome"] == "grafico" and kit.fala_de_queda(el.get("rotulo")) else kit.ICONES[el["nome"]]
    return f'<svg viewBox="0 0 200 200" width="100%" height="100%">{icone()}</svg>'

for ci, c in enumerate(rot["cenas"]):
    cid = f"c{ci}"
    ini, fim = c["ini"], c["fim"]
    compactar(rot, c)
    comp = bool(c.get("compacta"))
    html_el.append(f'<div id="{cid}" class="clip cena{" compacta" if comp else ""}" data-start="{ini}" data-duration="{fim-ini:.2f}" data-track-index="1">')
    # etiqueta (fita preta)
    if c.get("etiqueta"):
        et = c["etiqueta"] if isinstance(c["etiqueta"], dict) else {"texto": c["etiqueta"]}
        sub = f'<div class="sub"><span>{html.escape(et["sub"])}</span></div>' if et.get("sub") else ""
        ft, linhas = fonte_etiqueta(et["texto"], comp)
        html_el.append(f'<div id="{cid}-tag" class="tagbox"><div class="tag {et.get("cor","preta")}" style="max-width:{LETRAS[comp][2]}px;text-align:center;white-space:{"nowrap" if linhas == 1 else "normal"}"><span style="font-size:{ft}px">{html.escape(et["texto"])}</span></div>{sub}</div>')
        if ini > 0:
            js.append(f'tl.fromTo("#{cid}-tag",{{x:-700,rotation:-8}},{{x:0,rotation:-3,duration:.45,ease:"back.out(1.6)"}},{ini+0.05})')
        else:
            js.append(f'tl.set("#{cid}-tag",{{rotation:-3}},0)')
    for ei, el in enumerate(c.get("elementos", [])):
        eid = f"{cid}-e{ei}"
        w = el.get("tam", 260); h = w * (1.5 if el["tipo"] == "boneco" else 1)
        rot0 = el.get("giro", 0)
        if el["tipo"] == "barra":
            html_el.append(f'<div id="{eid}" class="barra" style="left:{el["x"]-330}px;top:{el["y"]-50}px"><div class="trilho"><div id="{eid}-f" class="enche"></div></div><span id="{eid}-n" class="pct">0%</span></div>')
            js.append(f'tl.fromTo("#{eid}",{{scaleX:0,opacity:0}},{{scaleX:1,opacity:1,duration:.3,ease:"power3.out"}},{el["entra"]})')
            js.append(f'(function(){{const o={{v:0}};const n=document.getElementById("{eid}-n");tl.fromTo(o,{{v:0}},{{v:{el["valor"]},duration:1,ease:"power2.out",onUpdate:()=>{{n.textContent=Math.round(o.v)+"%";document.getElementById("{eid}-f").style.width=o.v+"%"}}}},{el["entra"]+0.25});}})()')
            continue
        rot_el = f'<div class="rotulo {el.get("rotulo_cor","preta")}"><span>{html.escape(el["rotulo"])}</span></div>' if el.get("rotulo") else ""
        z = ";z-index:4" if el.get("nome") == "risco" else ""
        html_el.append(f'<div id="{eid}" class="el{" risco" if el.get("nome") == "risco" else ""}" style="left:{el["x"]-w/2}px;top:{el["y"]-h/2}px;width:{w}px;height:{h}px{z}"><div class="mexe">{svg_de(el)}</div>{rot_el}</div>')
        t = el["entra"]
        anim = el.get("anim", "pop")
        if el.get("nome") == "risco":
            js.append(f'tl.fromTo("#{eid} .tr1",{{strokeDashoffset:1,opacity:0}},{{strokeDashoffset:0,opacity:1,duration:.16,ease:"power2.in"}},{t})')
            js.append(f'tl.fromTo("#{eid} .tr2",{{strokeDashoffset:1,opacity:0}},{{strokeDashoffset:0,opacity:1,duration:.16,ease:"power2.in"}},{t+0.18})')
            if el.get("rotulo"):  # o rótulo entra junto com o risco, e não no começo da cena
                js.append(f'tl.fromTo("#{eid} .rotulo",{{opacity:0}},{{opacity:1,duration:.2,ease:"power2.out"}},{t})')
            continue
        if el.get("ja_visivel"):
            pass
        elif anim == "pop":
            js.append(f'tl.fromTo("#{eid}",{{scale:0,rotation:{rot0-25}}},{{scale:1,rotation:{rot0},duration:.42,ease:"back.out(2.2)"}},{t})')
        elif anim == "cai":
            js.append(f'tl.fromTo("#{eid}",{{y:-900,opacity:0,rotation:{rot0+30}}},{{y:0,opacity:1,rotation:{rot0},duration:.55,ease:"bounce.out"}},{t})')
        elif anim == "desliza":
            js.append(f'tl.fromTo("#{eid}",{{x:{el.get("de",-900)},opacity:0}},{{x:0,opacity:1,duration:.5,ease:"power3.out"}},{t})')
        # balanço de papel (finito)
        js.append(f'tl.fromTo("#{eid} .mexe",{{rotation:-2}},{{rotation:2,duration:.9,ease:"sine.inOut",yoyo:true,repeat:{max(1,int((fim-t)/0.9)-1)}}},{t+0.4})')
        if el.get("voa"):  # moedas voando ate um ponto
            v = el["voa"]
            js.append(f'tl.fromTo("#{eid}",{{x:0,y:0}},{{x:{v["dx"]},y:{v["dy"]},duration:{v.get("dur",.7)},ease:"power2.in",repeat:{v.get("vezes",2)},repeatDelay:.15}},{v["t"]})')
    if c.get("numero"):
        n = dict(c["numero"])
        n["sufixo"] = sufixo(n.get("sufixo", ""))
        # a contagem termina antes da cena acabar; número pequeno (até 10) aparece direto, sem contar
        n["dur"] = 0.05 if n["valor"] <= 10 else max(.2, min(n.get("dur", 1.2), fim - n["t"] - .5))
        html_el.append(f'<div id="{cid}-num" class="numero" style="top:{n.get("y",520)-110}px"><span id="{cid}-numv" style="font-size:{n.get("tam",190)}px">{n.get("prefixo","")}0{n.get("sufixo","")}</span></div>')
        js.append(f'tl.fromTo("#{cid}-num",{{scale:.2,opacity:0}},{{scale:1,opacity:1,duration:.35,ease:"back.out(2)"}},{n["t"]})')
        js.append(f'(function(){{const o={{v:0}};const el=document.getElementById("{cid}-numv");tl.fromTo(o,{{v:0}},{{v:{n["valor"]},duration:{n.get("dur",1.2)},ease:"power2.out",onUpdate:()=>{{el.textContent="{n.get("prefixo","")}"+Math.round(o.v).toLocaleString("pt-BR")+"{n.get("sufixo","")}"}}}},{n["t"]});}})()')
    if c.get("carimbo"):
        k = c["carimbo"]
        kt = k.get("tam", 72); ke = kt / 72
        html_el.append(f'<div id="{cid}-stamp" class="carimbo" data-layout-allow-occlusion data-layout-allow-overlap style="left:{k.get("x",540)}px;top:{k.get("y",560)}px;padding:{10*ke:.0f}px {36*ke:.0f}px;border-width:{12*ke:.0f}px"><span style="font-size:{kt}px">{html.escape(k["texto"])}</span></div>')
        js.append(f'tl.fromTo("#{cid}-stamp",{{xPercent:-50,yPercent:-50,scale:3,opacity:0,rotation:-4}},{{xPercent:-50,yPercent:-50,scale:1,opacity:1,rotation:-12,duration:.22,ease:"{CURVAS["impacto"]}"}},{k["t"]})')
        js.append(f'tl.fromTo("#{cid}-stamp",{{x:-8}},{{x:0,duration:.18,ease:"{CURVAS["susto"]}"}},{k["t"]+0.22})')
    html_el.append('</div>')

# legendas: grupos de ate 3 palavras, palavra-chave em amarelo
leg = []
pal = rot["palavras"]
destaques = set(w.lower() for w in rot.get("destaques", []))
grupo = []
for p in pal:
    if grupo and p[1] - grupo[-1][2] > .45:
        leg.append(grupo); grupo = []
    grupo.append(p)
    if len(grupo) == 3 or p[0].endswith((".", ",", "?", "!")):
        leg.append(grupo); grupo = []
if grupo: leg.append(grupo)
SEM_LEG = set(rot.get("sem_legenda_modos") or [])  # modos em que a legenda já gravada no vídeo aparece
for gi, g in enumerate(leg):
    ini = g[0][1]; fim = leg[gi+1][0][1] if gi + 1 < len(leg) else min(DUR, g[-1][2] + .4)
    if MODOS and modo_em(ini) in SEM_LEG:
        continue
    spans = "".join(f'<span class="{"chave" if w[0].strip(".,?!").lower() in destaques else ""}">{html.escape(w[0].strip(".,").upper())}</span> ' for w in g)
    topo_lg = LEG_TOPO[modo_em(ini)] if MODOS else 960
    html_el.append(f'<div id="lg{gi}" class="clip legenda" data-start="{ini}" data-duration="{fim-ini:.2f}" data-track-index="3" style="top:{topo_lg}px;z-index:8"><div class="lg-in">{spans}</div></div>')
    js.append(f'tl.fromTo("#lg{gi} .lg-in",{{scale:.7,y:20}},{{scale:1,y:0,duration:.16,ease:"back.out(3)"}},{ini})')

pagina = f'''<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=1080, height=1920" />
<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
<style>
@font-face{{font-family:"Archivo Black";src:url(assets/ArchivoBlack-Regular.ttf) format("truetype")}}
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:1080px;height:1920px;overflow:hidden;background:#111}}
#root{{position:relative;width:1080px;height:1920px;font-family:"Archivo Black",sans-serif}}
#pessoa{{position:absolute;left:0;top:1140px;width:1080px;height:780px;object-fit:cover;background:linear-gradient(160deg,#3a3f47,#15181c);display:flex;align-items:center;justify-content:center;color:#9aa3ad;font:400 44px Oswald,sans-serif;letter-spacing:.1em}}
#papel{{position:absolute;left:0;top:0;width:1080px;height:1100px}}
.cena{{position:absolute;left:0;top:0;width:1080px;height:{TOPO if not MODOS else 1920}px;z-index:6}}
.cena.compacta{{transform-origin:540px 0;transform:translateY({TOPO_COMPACTO - ETIQ_TOPO * ESCALA:.2f}px) scale({ESCALA})}}
.vdiv{{position:absolute;left:0;top:{PESSOA_TOPO}px;width:1080px;height:{PESSOA_ALT}px;object-fit:cover;z-index:1}}
.vquad{{position:absolute;left:40px;top:568px;width:1000px;height:588px;object-fit:cover;transform:rotate(-1.5deg);z-index:4}}
.el.risco{{filter:none}}
.el{{position:absolute;filter:url(#adesivo)}}
.mexe{{width:100%;height:100%}}
.tagbox{{position:absolute;z-index:5;left:0;top:310px;width:1000px;display:flex;flex-direction:column;align-items:center;gap:10px}}
.sub{{background:#1d1d1d;padding:8px 22px;transform:rotate(-1deg)}}.sub span{{color:#fff;font-size:30px}}
.compacta .tagbox{{left:-120px;width:1240px}}.compacta .sub span,.compacta .rotulo span{{font-size:{LETRAS[True][3]}px}}
.tag.vermelha{{background:#d6262b}}
.rotulo{{position:absolute;left:50%;top:100%;transform:translate(-50%,6px) rotate(-2deg);background:#1d1d1d;padding:6px 18px;white-space:nowrap}}.rotulo.vermelha{{background:#d6262b}}.rotulo span{{color:#fff;font-size:30px}}
.barra{{position:absolute;width:660px;height:100px;display:flex;align-items:center;gap:20px;transform-origin:left center}}.trilho{{flex:1;height:56px;border:6px solid #2a1f17;border-radius:30px;background:#fbf8f2;overflow:hidden;box-shadow:4px 7px 0 rgba(42,31,23,.25)}}.enche{{height:100%;width:0;background:#d6262b}}.pct{{font-size:72px;color:#d6262b;min-width:170px}}
.tag{{position:relative;background:#1d1d1d;padding:16px 40px 14px;clip-path:polygon(0 8%,3% 0,97% 6%,100% 0,98% 50%,100% 100%,96% 92%,4% 100%,0 94%,2% 50%);box-shadow:0 6px 0 rgba(0,0,0,.2)}}
.tag span{{color:#fff;font-size:54px;letter-spacing:.02em}}
.carimbo{{position:absolute;z-index:6;padding:10px 36px;border:12px solid #d6262b;border-radius:18px;white-space:nowrap;filter:url(#tinta)}}
.carimbo span{{color:#d6262b;font-size:72px;letter-spacing:.04em}}
.numero{{position:absolute;left:0;width:1080px;text-align:center}}
.numero span{{display:inline-block;font-size:190px;color:#2e9e5b;-webkit-text-stroke:10px #fff;paint-order:stroke fill;filter:drop-shadow(5px 9px 0 rgba(42,31,23,.35))}}
#faixa{{position:absolute;left:0;top:910px;width:1080px;height:260px}}
.legenda{{position:absolute;left:0;top:960px;width:1080px;height:160px;display:flex;align-items:center;justify-content:center}}
.lg-in{{font-size:64px;color:#1d1d1d;text-align:center;line-height:1;max-width:740px;margin-right:72px}}
.lg-in .chave{{color:#d6262b}}
</style>
</head>
<body>
<svg width="0" height="0" style="position:absolute"><defs>
<filter id="adesivo" x="-15%" y="-15%" width="130%" height="130%"><feMorphology in="SourceAlpha" operator="dilate" radius="8" result="d"/><feFlood flood-color="#fff"/><feComposite in2="d" operator="in" result="b"/><feGaussianBlur in="d" stdDeviation="5" result="s"/><feOffset in="s" dx="5" dy="9" result="so"/><feComponentTransfer in="so" result="sh"><feFuncA type="linear" slope="0.35"/></feComponentTransfer><feMerge><feMergeNode in="sh"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
<filter id="tinta"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="7" result="t"/><feColorMatrix in="t" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 -1.4 1.6" result="m"/><feComposite in="SourceGraphic" in2="m" operator="in" result="c"/><feTurbulence type="fractalNoise" baseFrequency=".04" numOctaves="2" seed="3" result="w"/><feDisplacementMap in="c" in2="w" scale="6"/></filter>
</defs></svg>
<div id="root" data-composition-id="main" data-start="0" data-duration="{DUR}" data-width="1080" data-height="1920">
{{PESSOA}}
<img id="papel" src="assets/papel-rasgado.png" alt="" />
{chr(10).join(html_el)}
<img id="faixa" src="assets/faixa-rasgada.png" alt="" />
</div>
<script>
const tl = gsap.timeline({{ paused: true }});
{";"+chr(10)+"".join(x+";"+chr(10) for x in js)}
window.__timelines["main"] = tl;
</script>
</body>
</html>'''
# a faixa precisa ficar por baixo das legendas: move a img para antes das legendas
pagina = pagina.replace('<img id="faixa" src="assets/faixa-rasgada.png" alt="" />\n</div>', '</div>')
pagina = pagina.replace('<img id="papel" src="assets/papel-rasgado.png" alt="" />', '<img id="papel" src="assets/papel-rasgado.png" alt="" />\n<img id="faixa" src="assets/faixa-rasgada.png" alt="" />', 1)
if MODOS:
    pagina = pagina.replace('<img id="papel" src="assets/papel-rasgado.png" alt="" />' + chr(10) + '<img id="faixa" src="assets/faixa-rasgada.png" alt="" />', chr(10).join(fundo)).replace("{PESSOA}", "")
pes = rot.get("pessoa")
pagina = pagina.replace("{PESSOA}", f'<video id="pessoa" class="clip" data-start="0" data-duration="{DUR}" data-track-index="0" data-has-audio="true" playsinline src="{pes["src"]}"></video>' if pes else '<div id="pessoa">VÍDEO DA PESSOA</div>')
open(f"{proj}/index.html", "w", encoding="utf-8").write(pagina)
print("ok", len(rot["cenas"]), "cenas,", len(leg), "legendas")
