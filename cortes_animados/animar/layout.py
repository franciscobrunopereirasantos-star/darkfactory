"""Conferência de sobreposição por código, antes de montar (tela 1080x1920).

Calcula a caixa de cada elemento de uma cena (ícone, boneco com rótulo, número, carimbo, etiqueta) pelas mesmas
medidas do montar.py e conserta sozinho:
- carimbo, número e ícones não podem cobrir rótulo, cabeça de boneco, número nem etiqueta;
- nada fora da área do papel (acima da faixa da legenda) e, no modo `pessoa`, nada dentro do quadro do vídeo;
- tenta mover (o mínimo possível) e depois diminuir; se não couber, tira o elemento menos importante.
Devolve (roteiro_consertado, ajustes). Os ajustes não citam texto da fala (o log do robô é público)."""
import copy
import math

W = 1080
ETIQ_TOPO = 310
# Tela dividida: 40% em cima para a animação (etiqueta, desenhos e faixa da legenda) e 60% para a pessoa.
# As cenas que passam por ela são desenhadas menores (ESCALA), com a etiqueta em TOPO_COMPACTO; as letras dos rótulos
# crescem para compensar. As contas abaixo ficam nas medidas do roteiro, antes da escala (`virtual` converte).
PESSOA_TOPO, PESSOA_ALT = 768, 1152
ESCALA, TOPO_COMPACTO, ABRE_X = .735, 120, 1.2
# até onde um elemento pode descer: um pouco acima do texto da legenda (montar.py: LEG_TOPO + ~45)
FUNDO = {"dividida": 600, "animacao": 1565, "pessoa": 1325}
QUADRO = (18, 546, 1062, 1180)  # quadro do vídeo no modo pessoa (girado 1,5°), com folga
X_MIN, X_MAX = 16, W - 16
PRIORIDADE = {"boneco": 4, "numero": 3.5, "icone_rotulo": 3, "barra": 3, "icone": 2, "carimbo": 1}


def _larg_txt(txt, fonte):
    # Archivo Black em caixa alta: ~0,74 em por letra, espaço ~0,3 em
    return sum((.3 if ch == " " else .74) for ch in str(txt)) * fonte


ETIQ_FONTE, ETIQ_MIN, ETIQ_LARG = 54, 34, 940  # etiqueta: letra normal, menor letra e largura máxima (com margem)


LETRAS = {False: (ETIQ_FONTE, ETIQ_MIN, ETIQ_LARG, 30), True: (66, 44, 1240, 38)}  # compacta: ..., letra do rótulo


def fonte_etiqueta(texto, compacta=False):
    """(tamanho da letra, linhas): diminui a letra até caber em uma linha; só quebra se nem a menor couber."""
    maior, menor, larg, _ = LETRAS[bool(compacta)]
    em = _larg_txt(texto, 1) + .02 * len(str(texto))
    f = int(min(maior, (larg - 80) / max(em, .01)))
    if f >= menor:
        return f, 1
    return menor, math.ceil(em * menor / ((larg - 80) * .85))


def virtual(x, y):
    """Ponto da tela -> medidas do roteiro numa cena compacta (o contrário da escala do montar.py)."""
    return 540 + (x - 540) / ESCALA, ETIQ_TOPO + (y - TOPO_COMPACTO) / ESCALA


def compactar(rot, c):
    """Marca a cena que passa pela tela dividida e abre os desenhos para os lados (sobra largura). Uma vez só."""
    if not rot.get("modos") or c.get("compacta") or "dividida" not in modos_da_cena(rot, c):
        return
    c["compacta"] = True
    for d in (c.get("elementos") or []) + ([c["carimbo"]] if c.get("carimbo") else []):
        d["x"] = round(540 + (d.get("x", 540) - 540) * ABRE_X)


class Giro:
    """Retângulo girado (o carimbo): centro, largura, altura e ângulo em graus (positivo = horário, como no CSS)."""

    def __init__(self, cx, cy, w, h, graus):
        a = math.radians(graus)
        c, s = math.cos(a), math.sin(a)
        self.pts = [(cx + dx * c - dy * s, cy + dx * s + dy * c)
                    for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]
        xs, ys = [p[0] for p in self.pts], [p[1] for p in self.pts]
        self.ret = (min(xs), min(ys), max(xs), max(ys))

    def __getitem__(self, i):
        return self.ret[i]


def _pts(a):
    if isinstance(a, Giro):
        return a.pts
    return [(a[0], a[1]), (a[2], a[1]), (a[2], a[3]), (a[0], a[3])]


def _cruza(a, b):
    if not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]):
        return False
    if not isinstance(a, Giro) and not isinstance(b, Giro):
        return True
    # eixos separadores (os dois são convexos)
    pa, pb = _pts(a), _pts(b)
    for pol in (pa, pb):
        for i in range(len(pol)):
            x1, y1 = pol[i]
            x2, y2 = pol[(i + 1) % len(pol)]
            nx, ny = y1 - y2, x2 - x1
            ra = [nx * x + ny * y for x, y in pa]
            rb = [nx * x + ny * y for x, y in pb]
            if max(ra) <= min(rb) or max(rb) <= min(ra):
                return False
    return True


def _area(a):
    if isinstance(a, Giro):
        a = a.ret
    return max(0, a[2] - a[0]) * max(0, a[3] - a[1])


def _inter(a, b):
    a = a.ret if isinstance(a, Giro) else a
    b = b.ret if isinstance(b, Giro) else b
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def modos_da_cena(rot, c):
    ms = [m["modo"] for m in (rot.get("modos") or []) if m["ini"] < c["fim"] and c["ini"] < m["fim"]]
    return ms or ["dividida"]


def caixa_etiqueta(c):
    if not c.get("etiqueta"):
        return None
    et = c["etiqueta"] if isinstance(c["etiqueta"], dict) else {"texto": c["etiqueta"]}
    comp = bool(c.get("compacta"))
    maior, _, larg, rotulo = LETRAS[comp]
    fonte, linhas = fonte_etiqueta(et["texto"], comp)
    w = min(larg, _larg_txt(et["texto"], fonte) + 80) if linhas == 1 else larg
    fundo = ETIQ_TOPO + 92 + math.ceil((maior - ETIQ_FONTE) * 1.2 + (linhas - 1) * fonte * 1.2) \
        + (40 + rotulo if et.get("sub") else 0)
    return (500 - w / 2, ETIQ_TOPO, 500 + w / 2, fundo)


class Item:
    """Uma peça móvel da cena: guarda o dicionário original e sabe se medir em (x, y, escala)."""

    def __init__(self, tipo, d, idx, compacta=False):
        self.tipo, self.d, self.idx = tipo, d, idx
        self.letra = LETRAS[bool(compacta)][3]
        if tipo == "numero":
            self.x, self.y, self.tam = 540, d.get("y", 520), d.get("tam", 190)
        elif tipo == "carimbo":
            self.x, self.y, self.tam = d.get("x", 540), d.get("y", 560), d.get("tam", 72)
        elif tipo == "barra":
            self.x, self.y, self.tam = d["x"], d["y"], 660
        else:
            self.x, self.y, self.tam = d["x"], d["y"], d.get("tam", 260)
        self.esc = 1.0

    @property
    def z(self):
        # ordem de desenho do montar.py: elementos na ordem da lista, depois o número, depois o carimbo
        return {"numero": 100, "carimbo": 200}.get(self.idx, self.idx if isinstance(self.idx, int) else 0)

    @property
    def classe(self):
        if self.tipo == "icone" and self.d.get("rotulo"):
            return "icone_rotulo"
        return self.tipo

    @property
    def prioridade(self):
        return PRIORIDADE[self.classe]

    def caixas(self, x=None, y=None, esc=None):
        """(corpo, protegidas): corpo = caixa inteira; protegidas = partes que nada pode cobrir."""
        x = self.x if x is None else x
        y = self.y if y is None else y
        esc = self.esc if esc is None else esc
        t = self.tam * esc
        if self.tipo == "numero":
            txt = f'{self.d.get("prefixo", "")}{int(self.d.get("valor", 0)):,}{sufixo(self.d.get("sufixo", ""))}'.replace(",", ".")
            w = _larg_txt(txt, t * .92) + 24
            topo = y - 110
            cx = (x - w / 2, topo + .12 * t, x + w / 2, topo + 1.05 * t)
            return cx, [cx]
        if self.tipo == "carimbo":
            w = _larg_txt(self.d.get("texto", ""), t) + 2 * 36 * t / 72 + 24
            h = t * 1.1 + 20 + 24
            cx = Giro(x, y, w + 8, h + 8, -12)  # montar.py: rotation -12 (lado esquerdo mais baixo)
            return cx, [cx]
        if self.tipo == "barra":
            cx = (x - 330, y - 50, x + 330, y + 50)
            return cx, [cx]
        w = t
        h = t * (1.5 if self.tipo == "boneco" else 1)
        corpo = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        prot = []
        if self.tipo == "boneco":
            prot.append((x - .25 * w, y - h / 2 + .0 * h, x + .25 * w, y - h / 2 + .43 * h))  # cabeça (e chapéu)
        if self.d.get("rotulo"):
            rw = _larg_txt(self.d["rotulo"], self.letra) + 36
            r = (x - rw / 2, corpo[3] + 4, x + rw / 2, corpo[3] + 22 + self.letra * 1.2)
            prot.append(r)
            corpo = (min(corpo[0], r[0]), corpo[1], max(corpo[2], r[2]), r[3])
        return corpo, prot

    def aplicar(self):
        if self.tipo == "numero":
            self.d["y"] = round(self.y)
            self.d["tam"] = round(self.tam * self.esc)
        elif self.tipo == "carimbo":
            self.d["x"], self.d["y"] = round(self.x), round(self.y)
            if self.esc != 1:
                self.d["tam"] = round(self.tam * self.esc)
        else:
            self.d["x"], self.d["y"] = round(self.x), round(self.y)
            if self.esc != 1 and self.tipo != "barra":
                self.d["tam"] = round(self.tam * self.esc)


def sufixo(s):
    """Sufixo do número com espaço antes quando começa com letra ("5 LITROS", não "5LITROS")."""
    s = s or ""
    return " " + s if s and s[0].isalnum() else s


def limites(modos, etiq, compacta=False):
    """(topo, fundo, áreas proibidas, x mínimo, x máximo) da cena."""
    fundo = min(FUNDO[m] for m in modos)
    proibidas = [QUADRO] if "pessoa" in modos else []
    if not compacta:
        # sem `modos` (roteiro antigo, sem vídeo por modo) a faixa continua embaixo, como no montar.py
        return (etiq[3] + 8) if etiq else 120, fundo, proibidas, X_MIN, X_MAX
    proibidas = [virtual(*q[:2]) + virtual(*q[2:]) for q in proibidas]
    return (etiq[3] + 8) if etiq else ETIQ_TOPO, virtual(0, fundo)[1], proibidas, virtual(X_MIN, 0)[0], virtual(X_MAX, 0)[0]


def _valido(it, cand, colocados, lim, etiq, folga_corpo=True):
    topo, fundo, proibidas, x_min, x_max = lim
    x, y, esc = cand
    corpo, prot = it.caixas(x, y, esc)
    if corpo[0] < x_min or corpo[2] > x_max or corpo[1] < topo or corpo[3] > fundo:
        return False
    if any(_cruza(corpo, p) for p in proibidas):
        return False
    if etiq and _cruza(corpo, etiq):
        return False
    for o in colocados:
        oc, op = o.caixas()
        # quem fica por cima não cobre a parte protegida de quem fica por baixo (cabeça, rótulo, número)
        if it.z > o.z and any(_cruza(corpo, p) for p in op):
            return False
        if o.z > it.z and any(_cruza(oc, p) for p in prot):
            return False
        # corpos podem encostar um pouco (até 12% do menor); o carimbo é um selo e pode ficar sobre o corpo
        # de ícone ou boneco, mas nunca sobre cabeça, rótulo ou número (as partes protegidas, acima)
        if (folga_corpo or "carimbo" not in (it.tipo, o.tipo)) and _inter(corpo, oc) > .12 * min(_area(corpo), _area(oc)) \
                and _cruza(corpo, oc):
            return False
    return True


def _candidatos(it):
    yield it.x, it.y, 1.0
    for esc in (1.0, .85, .7, .55):  # .55 só para não tirar a peça
        for passo in range(1, 31):
            d = passo * 20
            for dx, dy in ((0, -d), (0, d), (-d, 0), (d, 0), (-d, -d), (d, -d), (-d, d), (d, d)):
                if it.tipo == "numero" and dx:
                    continue
                yield it.x + dx, it.y + dy, esc


def pecas(rot, c):
    """(peças móveis, limites, caixa da etiqueta) de uma cena."""
    comp = bool(c.get("compacta"))
    etiq = caixa_etiqueta(c)
    itens = [Item(e["tipo"], e, i, comp) for i, e in enumerate(c.get("elementos") or []) if e.get("nome") != "risco"]
    itens += [Item(t, c[t], t, comp) for t in ("numero", "carimbo") if c.get(t)]
    return itens, limites(modos_da_cena(rot, c), etiq, comp), etiq


def arrumar(rot):
    rot = copy.deepcopy(rot)
    ajustes = []
    for ci, c in enumerate(rot.get("cenas") or []):
        compactar(rot, c)
        itens, lim, etiq = pecas(rot, c)
        # os mais importantes escolhem lugar primeiro; empate: quem entra antes
        itens.sort(key=lambda it: (-it.prioridade, it.d.get("entra", it.d.get("t", 0))))
        colocados, tirar = [], []
        for it in itens:
            achou = None
            # 1ª volta: sem cobrir o corpo de ninguém; 2ª (só o carimbo, que é selo): pode ficar sobre o corpo,
            # nunca sobre cabeça, rótulo ou número
            for estrito in ((True, False) if it.tipo == "carimbo" else (True,)):
                for cand in _candidatos(it):
                    if _valido(it, cand, colocados, lim, etiq, folga_corpo=estrito):
                        achou = cand
                        break
                if achou:
                    break
            nome = it.d.get("nome") or it.tipo
            if achou is None:
                tirar.append(it)
                ajustes.append(f"cena {ci + 1}: {nome} tirado (não cabe sem cobrir outro elemento ou o vídeo)")
                continue
            x, y, esc = achou
            if (x, y, esc) != (it.x, it.y, 1.0):
                partes = []
                if (x, y) != (it.x, it.y):
                    partes.append(f"movido {round(math.hypot(x - it.x, y - it.y))} px")
                if esc != 1.0:
                    partes.append(f"diminuído para {round(esc * 100)}%")
                ajustes.append(f"cena {ci + 1}: {nome} " + " e ".join(partes))
            it.x, it.y, it.esc = x, y, esc
            it.aplicar()
            colocados.append(it)
        for it in tirar:
            if it.idx == "numero":
                c.pop("numero", None)
            elif it.idx == "carimbo":
                c.pop("carimbo", None)
            else:
                it.d["_tirar"] = True
        c["elementos"] = [e for e in (c.get("elementos") or []) if not e.pop("_tirar", False)]
    return rot, ajustes


def conflitos(rot):
    """Só confere (sem mudar): lista de conflitos que o arrumar() resolveria. Usado nos testes."""
    rot = copy.deepcopy(rot)
    out = []
    for ci, c in enumerate(rot.get("cenas") or []):
        compactar(rot, c)
        itens, lim, etiq = pecas(rot, c)
        for i, it in enumerate(itens):
            if not _valido(it, (it.x, it.y, 1.0), itens[:i] + itens[i + 1:], lim, etiq,
                           folga_corpo=False):  # carimbo sobre corpo é permitido; o resto segue a regra
                out.append((ci + 1, it.d.get("nome") or it.tipo))
    return out
