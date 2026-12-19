"""Kit visual "Papel recortado": icones e bonecos em SVG (desenhados em codigo).
Cada funcao devolve o conteudo interno de um <svg viewBox="0 0 200 200"> (bonecos: 0 0 200 300)."""
import math
import re
O = "#2a1f17"   # contorno
S = f'stroke="{O}" stroke-width="6" stroke-linejoin="round" stroke-linecap="round"'

def predio():
    cols = "".join(f'<rect x="{38+i*30}" y="88" width="16" height="70" fill="#f4efe6" {S}/>' for i in range(5))
    return (f'<rect x="96" y="10" width="4" height="34" fill="{O}"/><path d="M100 12h30v18h-30z" fill="#2e9e5b" {S}/>'
            f'<path d="M20 84 L100 40 L180 84 Z" fill="#d9cdb8" {S}/>{cols}'
            f'<rect x="20" y="158" width="160" height="16" fill="#d9cdb8" {S}/><rect x="10" y="174" width="180" height="14" fill="#b9ab94" {S}/>')

def _pessoa(x, y, s, roupa, pele="#f1c27d"):
    return (f'<g transform="translate({x} {y}) scale({s})"><path d="M-34 70 Q-34 20 0 20 Q34 20 34 70 Z" fill="{roupa}" {S}/>'
            f'<circle cx="0" cy="0" r="22" fill="{pele}" {S}/></g>')

def pessoas():
    return (_pessoa(52, 92, .9, "#e2574c", "#c68642") + _pessoa(148, 92, .9, "#3b7dd8", "#f1c27d")
            + _pessoa(100, 110, 1.05, "#f2b632", "#8d5524"))

def moeda():
    return (f'<circle cx="100" cy="100" r="70" fill="#f2b632" {S}/><circle cx="100" cy="100" r="50" fill="none" stroke="#c98a12" stroke-width="6"/>'
            f'<text x="100" y="128" text-anchor="middle" font-family="Archivo Black" font-size="80" fill="#8a5a00">$</text>')

def cedula():
    return (f'<rect x="14" y="50" width="172" height="100" rx="8" fill="#7cc576" {S}/><circle cx="100" cy="100" r="28" fill="#4f9e4a" {S}/>'
            f'<text x="100" y="114" text-anchor="middle" font-family="Archivo Black" font-size="40" fill="#e9f7e7">$</text>'
            f'<rect x="28" y="62" width="22" height="12" fill="#4f9e4a"/><rect x="150" y="126" width="22" height="12" fill="#4f9e4a"/>')

def calendario():
    grade = "".join(f'<rect x="{40+c*32}" y="{92+r*28}" width="20" height="16" rx="3" fill="{"#e2574c" if (r,c)==(1,2) else "#d9cdb8"}"/>' for r in range(3) for c in range(4))
    return (f'<rect x="22" y="34" width="156" height="150" rx="12" fill="#fbf8f2" {S}/><path d="M22 46 a12 12 0 0 1 12 -12 h132 a12 12 0 0 1 12 12 v30 h-156z" fill="#e2574c" {S}/>'
            f'<rect x="54" y="18" width="12" height="32" rx="6" fill="#fbf8f2" {S}/><rect x="134" y="18" width="12" height="32" rx="6" fill="#fbf8f2" {S}/>{grade}')

def lupa():
    return (f'<path d="M124 124 L178 178" stroke="{O}" stroke-width="26" stroke-linecap="round"/><path d="M124 124 L178 178" stroke="#8b5e3c" stroke-width="14" stroke-linecap="round"/>'
            f'<circle cx="84" cy="84" r="58" fill="#bfe3f5" {S}/><path d="M54 70 Q62 50 84 46" fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round"/>')

def engrenagem():
    pts = []
    for i in range(48):
        a = i / 48 * 2 * math.pi
        r = 82 if (i % 6) in (1, 2, 3) else 64
        pts.append(f"{100+r*math.cos(a):.1f},{100+r*math.sin(a):.1f}")
    return f'<polygon points="{" ".join(pts)}" fill="#9aa5b1" {S}/><circle cx="100" cy="100" r="26" fill="#f4efe6" {S}/>'

def celular():
    return (f'<rect x="52" y="14" width="96" height="172" rx="16" fill="#33393f" {S}/><rect x="62" y="34" width="76" height="126" rx="6" fill="#bfe3f5"/>'
            f'<circle cx="100" cy="172" r="6" fill="#9aa5b1"/><circle cx="100" cy="96" r="28" fill="#2e9e5b"/>'
            f'<text x="100" y="112" text-anchor="middle" font-family="Archivo Black" font-size="42" fill="#fff">$</text>')

def casa():
    return (f'<path d="M30 96 L100 34 L170 96 V180 H30 Z" fill="#f2b632" {S}/><path d="M18 100 L100 26 L182 100" fill="none" stroke="#e2574c" stroke-width="18" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M18 100 L100 26 L182 100" fill="none" stroke="{O}" stroke-width="5" stroke-linejoin="round" stroke-linecap="round" transform="translate(0 -9)"/>'
            f'<rect x="82" y="124" width="36" height="56" fill="#8b5e3c" {S}/><rect x="42" y="112" width="30" height="28" fill="#bfe3f5" {S}/><rect x="128" y="112" width="30" height="28" fill="#bfe3f5" {S}/>')

def grafico():
    barras = "".join(f'<rect x="{30+i*38}" y="{170-h}" width="28" height="{h}" fill="{c}" {S}/>' for i, (h, c) in enumerate([(40, "#9aa5b1"), (66, "#9aa5b1"), (92, "#3b7dd8"), (130, "#2e9e5b")]))
    return (f'{barras}<path d="M24 120 L72 96 L110 104 L170 38" fill="none" stroke="#e2574c" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M146 34 L176 32 L172 62" fill="none" stroke="#e2574c" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>')

def grafico_caindo():
    """Barras e seta descendo: usado sozinho quando o rótulo do gráfico fala de queda."""
    barras = "".join(f'<rect x="{30+i*38}" y="{170-h}" width="28" height="{h}" fill="{c}" {S}/>' for i, (h, c) in enumerate([(130, "#9aa5b1"), (92, "#9aa5b1"), (66, "#3b7dd8"), (40, "#d6262b")]))
    return (f'{barras}<path d="M24 24 L72 58 L110 72 L170 124" fill="none" stroke="#e2574c" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M144 128 L174 128 L172 98" fill="none" stroke="#e2574c" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>')

def fala_de_queda(rotulo):
    return bool(re.search(r"\b(cai|caiu|caem|cair|caindo|queda|quedas|recess[aã]o|crise|preju[ií]zos?|fal[eê]ncia|bancarrota)\b|\b(despenc|desab)", (rotulo or "").lower()))

def alerta():
    return (f'<path d="M100 18 L186 174 H14 Z" fill="#f2b632" {S}/><rect x="91" y="70" width="18" height="58" rx="8" fill="{O}"/><circle cx="100" cy="150" r="11" fill="{O}"/>')

def carro():
    return (f'<path d="M20 130 V108 Q20 96 34 94 L58 60 Q64 52 76 52 H130 Q140 52 146 60 L168 94 Q182 96 182 110 V130 Z" fill="#f2b632" {S}/>'
            f'<path d="M66 92 L80 66 H98 V92 Z M110 92 V66 H126 L140 92 Z" fill="#bfe3f5" {S}/><rect x="80" y="36" width="40" height="16" rx="4" fill="#33393f" {S}/>'
            f'<circle cx="58" cy="134" r="20" fill="#33393f" {S}/><circle cx="146" cy="134" r="20" fill="#33393f" {S}/>')

def cadeado():
    return (f'<path d="M62 96 V66 a38 38 0 0 1 76 0 V96" fill="none" stroke="{O}" stroke-width="22"/><path d="M62 96 V66 a38 38 0 0 1 76 0 V96" fill="none" stroke="#9aa5b1" stroke-width="10"/>'
            f'<rect x="40" y="92" width="120" height="92" rx="14" fill="#f2b632" {S}/><circle cx="100" cy="130" r="12" fill="{O}"/><rect x="95" y="134" width="10" height="26" fill="{O}"/>')

def relogio():
    return (f'<circle cx="100" cy="100" r="78" fill="#fbf8f2" {S}/><circle cx="100" cy="100" r="78" fill="none" stroke="#e2574c" stroke-width="12"/>'
            f'<path d="M100 100 V52 M100 100 L134 118" stroke="{O}" stroke-width="9" stroke-linecap="round"/><circle cx="100" cy="100" r="8" fill="{O}"/>')

def nota():
    linhas = "".join(f'<rect x="56" y="{60+i*20}" width="{88 if i%2 else 64}" height="8" rx="4" fill="#b9ab94"/>' for i in range(4))
    return (f'<path d="M40 16 H160 V184 L145 174 L130 184 L115 174 L100 184 L85 174 L70 184 L55 174 L40 184 Z" fill="#fbf8f2" {S}/>{linhas}'
            f'<circle cx="128" cy="150" r="20" fill="#2e9e5b"/><text x="128" y="160" text-anchor="middle" font-family="Archivo Black" font-size="28" fill="#fff">$</text>')

def castelo():
    torre = lambda x, w, h, c: (f'<rect x="{x}" y="{184-h}" width="{w}" height="{h}" fill="#f4efe6" {S}/>'
        f'<path d="M{x-6} {184-h} L{x+w/2} {184-h-34} L{x+w+6} {184-h} Z" fill="{c}" {S}/>')
    return (torre(22, 34, 110, "#3b7dd8") + torre(144, 34, 110, "#3b7dd8") + torre(80, 40, 150, "#e2574c")
            + f'<rect x="50" y="110" width="100" height="74" fill="#f4efe6" {S}/><path d="M86 184 V154 a14 14 0 0 1 28 0 V184 Z" fill="#8b5e3c" {S}/>'
            + f'<rect x="98" y="2" width="4" height="22" fill="{O}"/><path d="M102 4 h18 l-6 6 l6 6 h-18z" fill="#f2b632"/>')

def aviao():
    return (f'<path d="M20 104 Q20 88 40 88 H150 Q186 88 186 104 Q186 120 150 120 H40 Q20 120 20 104 Z" fill="#fbf8f2" {S}/>'
            f'<path d="M86 92 L118 34 H136 L120 92 Z" fill="#3b7dd8" {S}/><path d="M86 116 L118 170 H136 L120 116 Z" fill="#3b7dd8" {S}/>'
            f'<path d="M28 92 L20 62 H36 L52 90 Z" fill="#e2574c" {S}/>' + "".join(f'<circle cx="{150-i*18}" cy="102" r="5" fill="#3b7dd8"/>' for i in range(4)))

def coracao():
    return f'<path d="M100 176 C40 130 14 98 26 64 C38 32 82 30 100 62 C118 30 162 32 174 64 C186 98 160 130 100 176 Z" fill="#e2574c" {S}/><path d="M48 66 Q56 50 72 50" fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round"/>'

def coracao_partido():
    return (f'<g transform="translate(-8 4) rotate(-8 100 110)"><path d="M100 176 C40 130 14 98 26 64 C38 32 82 30 100 62 L88 96 L106 120 L92 150 Z" fill="#e2574c" {S}/></g>'
            f'<g transform="translate(10 4) rotate(8 100 110)"><path d="M100 62 C118 30 162 32 174 64 C186 98 160 130 100 176 L92 150 L106 120 L88 96 Z" fill="#e2574c" {S}/></g>')

def roda_gigante():
    raios = "".join(f'<path d="M100 92 L{100+70*__import__("math").cos(i*0.785):.1f} {92+70*__import__("math").sin(i*0.785):.1f}" stroke="{O}" stroke-width="5"/>' for i in range(8))
    cab = "".join(f'<rect x="{100+70*__import__("math").cos(i*0.785)-12:.1f}" y="{92+70*__import__("math").sin(i*0.785)-4:.1f}" width="24" height="20" rx="5" fill="{c}" {S}/>' for i, c in enumerate(["#e2574c","#f2b632","#3b7dd8","#2e9e5b"]*2))
    return (f'<path d="M100 92 L60 190 M100 92 L140 190" stroke="{O}" stroke-width="10" stroke-linecap="round"/>'
            f'<circle cx="100" cy="92" r="70" fill="none" stroke="{O}" stroke-width="10"/><circle cx="100" cy="92" r="70" fill="none" stroke="#f2b632" stroke-width="4"/>{raios}{cab}<circle cx="100" cy="92" r="10" fill="{O}"/>')

def hotel():
    jan = "".join(f'<rect x="{58+c*30}" y="{48+r*30}" width="18" height="18" fill="#bfe3f5" {S.replace("6","3",1)}/>' for r in range(4) for c in range(3))
    return (f'<rect x="44" y="24" width="112" height="164" fill="#d9cdb8" {S}/>{jan}<rect x="84" y="160" width="32" height="28" fill="#8b5e3c" {S}/>'
            f'<rect x="64" y="0" width="72" height="30" rx="6" fill="#e2574c" {S}/><text x="100" y="24" text-anchor="middle" font-family="Archivo Black" font-size="24" fill="#fff">HOTEL</text>')

def bandeira_brasil():
    return (f'<rect x="96" y="20" width="8" height="172" fill="{O}"/><rect x="104" y="24" width="0" height="0"/>'
            f'<path d="M104 26 H190 V112 H104 Z" fill="#2e9e5b" {S}/><path d="M147 36 L182 69 L147 102 L112 69 Z" fill="#f2b632"/><circle cx="147" cy="69" r="18" fill="#2b4fa8"/>'
            f'<path d="M131 66 Q147 60 163 70" stroke="#fff" stroke-width="3" fill="none"/>')

def risco():
    return (f'<path class="tr1" d="M30 30 L170 170" stroke="#d6262b" stroke-width="26" stroke-linecap="round" fill="none" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>'
            f'<path class="tr2" d="M170 30 L30 170" stroke="#d6262b" stroke-width="26" stroke-linecap="round" fill="none" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>')

def caranguejo():
    pernas = "".join(f'<path d="M{100-d*44} {118+i*13} Q{100-d*74} {106+i*17} {100-d*84} {136+i*17}" fill="none" stroke="{O}" stroke-width="16" stroke-linecap="round"/>'
                     f'<path d="M{100-d*44} {118+i*13} Q{100-d*74} {106+i*17} {100-d*84} {136+i*17}" fill="none" stroke="#d6452b" stroke-width="7" stroke-linecap="round"/>' for d in (1, -1) for i in range(3))
    garras = "".join(f'<g transform="translate({x} 0) scale({d} 1)"><path d="M52 104 Q26 92 30 66" fill="none" stroke="{O}" stroke-width="22" stroke-linecap="round"/>'
                     f'<path d="M52 104 Q26 92 30 66" fill="none" stroke="#d6452b" stroke-width="11" stroke-linecap="round"/>'
                     f'<path d="M30 72 Q2 60 12 26 L30 46 L44 20 Q62 54 30 72 Z" fill="#e8593a" {S}/></g>' for x, d in ((0, 1), (200, -1)))
    return (f'{pernas}{garras}<path d="M82 88 V66 M118 88 V66" stroke="{O}" stroke-width="8" stroke-linecap="round"/>'
            f'<ellipse cx="100" cy="122" rx="56" ry="40" fill="#e8593a" {S}/><circle cx="82" cy="62" r="12" fill="#fff" {S}/><circle cx="118" cy="62" r="12" fill="#fff" {S}/>'
            f'<circle cx="83" cy="63" r="5" fill="{O}"/><circle cx="117" cy="63" r="5" fill="{O}"/><path d="M82 132 Q100 146 118 132" fill="none" stroke="{O}" stroke-width="6" stroke-linecap="round"/>')

def balde():
    return (f'<path d="M36 66 Q100 -30 164 66" fill="none" stroke="{O}" stroke-width="14"/><path d="M36 66 Q100 -30 164 66" fill="none" stroke="#9aa5b1" stroke-width="5"/>'
            f'<path d="M28 66 H172 L152 186 H48 Z" fill="#3b7dd8" {S}/><ellipse cx="100" cy="66" rx="72" ry="17" fill="#2a5a9e" {S}/>'
            f'<path d="M38 112 H162" stroke="#2a5a9e" stroke-width="9"/>')

ICONES = {f.__name__: f for f in [predio, pessoas, moeda, cedula, calendario, lupa, engrenagem, celular, casa, grafico, alerta, carro, cadeado, relogio, nota, castelo, aviao, coracao, coracao_partido, roda_gigante, hotel, bandeira_brasil, risco, caranguejo, balde]}

# ---------- bonecos montaveis ----------
PELES = {"clara": "#f1c27d", "media": "#c68642", "escura": "#8d5524"}

def boneco(pele="media", roupa="#3b7dd8", calca="#33393f", cabelo="#2a1f17", humor="feliz", acessorio=None):
    p = PELES.get(pele, pele)
    boca = {"feliz": f'<path d="M86 96 Q100 110 114 96" fill="none" stroke="{O}" stroke-width="5" stroke-linecap="round"/>',
            "triste": f'<path d="M86 106 Q100 94 114 106" fill="none" stroke="{O}" stroke-width="5" stroke-linecap="round"/>',
            "surpreso": f'<ellipse cx="100" cy="102" rx="8" ry="10" fill="{O}"/>',
            "bravo": f'<path d="M86 104 Q100 96 114 104" fill="none" stroke="{O}" stroke-width="5" stroke-linecap="round"/>'}[humor]
    sob = {"bravo": f'<path d="M76 64 L94 74 M124 64 L106 74" stroke="{O}" stroke-width="6" stroke-linecap="round"/>', "triste": f'<path d="M78 66 L92 72 M122 66 L108 72" stroke="{O}" stroke-width="5" stroke-linecap="round"/>'}.get(humor, "")
    acc = {
        "gravata": f'<path d="M100 132 L92 144 L100 196 L108 144 Z" fill="#e2574c" {S}/>',
        "oculos": f'<g fill="none" stroke="{O}" stroke-width="5"><circle cx="86" cy="80" r="12"/><circle cx="114" cy="80" r="12"/><path d="M98 80 h4"/></g>',
        "chapeu": f'<path d="M56 50 H144 M72 50 V22 H128 V50" fill="#33393f" {S}/>',
        "bengala": f'<path d="M160 214 V288 M160 214 Q160 196 176 200" fill="none" stroke="{O}" stroke-width="12" stroke-linecap="round"/><path d="M160 214 V288 M160 214 Q160 196 176 200" fill="none" stroke="#8b5e3c" stroke-width="5" stroke-linecap="round"/>',
        "maleta": f'<rect x="138" y="200" width="44" height="34" rx="4" fill="#8b5e3c" {S}/><path d="M152 200 v-8 h16 v8" fill="none" stroke="{O}" stroke-width="5"/>',
    }.get(acessorio, "")
    return (f'<path d="M78 236 L72 290 H94 L100 246 L106 290 H128 L122 236 Z" fill="{calca}" {S}/>'
            f'<path d="M58 140 Q36 170 40 214" fill="none" stroke="{O}" stroke-width="22" stroke-linecap="round"/><path d="M58 140 Q36 170 40 214" fill="none" stroke="{roupa}" stroke-width="10" stroke-linecap="round"/>'
            f'<path d="M142 140 Q164 170 160 214" fill="none" stroke="{O}" stroke-width="22" stroke-linecap="round"/><path d="M142 140 Q164 170 160 214" fill="none" stroke="{roupa}" stroke-width="10" stroke-linecap="round"/>'
            f'<path d="M58 240 V156 Q58 128 100 128 Q142 128 142 156 V240 Z" fill="{roupa}" {S}/>'
            f'<circle cx="40" cy="218" r="11" fill="{p}" {S}/><circle cx="160" cy="218" r="11" fill="{p}" {S}/>'
            f'<rect x="90" y="112" width="20" height="20" fill="{p}" {S}/>'
            f'<circle cx="100" cy="80" r="44" fill="{p}" {S}/>'
            f'<path d="M56 78 Q56 34 100 34 Q144 34 144 78 Q130 56 100 58 Q72 58 56 78 Z" fill="{cabelo}" {S}/>'
            f'<circle cx="86" cy="80" r="5" fill="{O}"/><circle cx="114" cy="80" r="5" fill="{O}"/>{sob}{boca}{acc}')
