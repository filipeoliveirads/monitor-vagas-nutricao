"""Monitor diário de vagas de nutricionista no estado do RJ, com destaque para oncologia.

Uso:  python monitor.py
Saída:
    dados/vagas.json   histórico de todas as vagas já vistas
    docs/index.html    página com as vagas ativas (publicada pelo GitHub Pages)
"""
from __future__ import annotations

import html
import json
import os
import re
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fontes import FONTES

RAIZ = Path(__file__).resolve().parent
ARQ_DADOS = RAIZ / "dados" / "vagas.json"
ARQ_PAGINA = RAIZ / "docs" / "index.html"
ARQ_AVISO = RAIZ / "aviso.md"  # lido pelo workflow para abrir uma issue (o GitHub avisa por e-mail)
URL_PAGINA = "https://filipeoliveirads.github.io/monitor-vagas-nutricao/"

FUSO = timezone(timedelta(hours=-3))  # horário de Brasília
DIAS_NOVA = 2        # selo "nova" para vagas vistas pela primeira vez há até N dias
DIAS_ATIVA = 3       # some da página se não aparecer em nenhuma busca há N dias

# Termos que marcam uma vaga como de oncologia (busca sem acento e sem maiúsculas).
TERMOS_ONCO = {
    "oncologia": r"oncolog",
    "onco": r"\bonco\b|onco-|hemato.?onco|oncohemato",
    "câncer": r"\bcancer",
    "quimioterapia": r"quimioterap|\bquimio\b",
    "radioterapia": r"radioterap",
    "tumor": r"\btumor",
    "TMO / transplante de medula": r"transplante de medula|\btmo\b",
    "cuidados paliativos": r"paliativ",
    "Oncoclínicas": r"oncoclinicas",
    "INCA": r"\binca\b|instituto nacional de cancer",
}

# Textos institucionais que citam oncologia em toda vaga da empresa, sem a vaga ser da área.
# São removidos da descrição antes de procurar os termos (texto já sem acento e minúsculo).
TEXTO_PADRAO = [
    r"somos lideres em saude[^.]*\.",              # Rede D'Or: "...hospitais, clinicas oncologicas e servicos..."
    r"hospitais, clinicas oncologicas e servicos",
]

# Segunda faixa de prioridade: vagas clínicas/hospitalares (procurado só no título e na empresa).
TERMOS_CLINICA = (r"clinic|hospital|\buti\b|ambulator|enteral|parenteral|home ?care|renal|dialise|"
                  r"assistencial|pediatr|materno|maternidade|rede d.?or|\bd.?or\b|\bspdm\b|unimed|"
                  r"\bamil\b|hapvida|\bdasa\b|grupo americas|americas (servicos medicos|oncologia)|santa casa|\bhu\b|\bhuc?ff\b|ebserh")
# Na descrição, só termos que indicam atendimento a pacientes.
TERMOS_CLINICA_DESC = r"\bpacientes?\b|hospitalar|prontuario|dietoterap|terapia nutricional|enteral"

# A busca por "nutrição" traz vagas de apoio que não são para nutricionista.
EXCLUIR_TITULO = (r"auxiliar|tecnic|copeir|cozinh|atendente|estoquista|almoxarif|vendedor|vendas|"
                  r"representante|estagi|aprendiz|trainee")


def sem_acento(s: str) -> str:
    tabela = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüçÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇ",
                           "aaaaaeeeeiiiiooooouuuucAAAAAEEEEIIIIOOOOOUUUUC")
    return s.translate(tabela).lower()


def relevante(v: dict) -> bool:
    if v["fonte"] == "PCI Concursos":  # a página do PCI já é filtrada pelo cargo
        return True
    t = sem_acento(v["titulo"])
    if "nutricionista" in t:
        return True
    return bool(re.search(r"nutri", t)) and not re.search(EXCLUIR_TITULO, t)


def termos_onco(v: dict) -> tuple[list[str], list[str]]:
    """Devolve (termos achados no título/empresa, termos achados só na descrição)."""
    topo = sem_acento(f"{v['titulo']} {v['empresa']}")
    desc = sem_acento(v.get("resumo", ""))
    for rx in TEXTO_PADRAO:
        desc = re.sub(rx, " ", desc)
    no_titulo, na_desc = [], []
    for nome, rx in TERMOS_ONCO.items():
        if re.search(rx, topo):
            no_titulo.append(nome)
        elif re.search(rx, desc):
            na_desc.append(nome)
    return no_titulo, na_desc


def data_iso(publicada: str, hoje) -> str:
    """Converte as datas de cada site ("2026-12-08", "Publicada Hoje", "Publicada em 28/11",
    "Há 7 dias", ...) para AAAA-MM-DD. Devolve "" quando não reconhece."""
    s = sem_acento(publicada or "")
    if re.match(r"\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    if "hoje" in s or re.search(r"\bha \d+ (hora|minuto)", s):
        return hoje.isoformat()
    if "ontem" in s:
        return (hoje - timedelta(days=1)).isoformat()
    m = re.search(r"\bha (\d+) dias?", s)
    if m:
        return (hoje - timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", s)
    if m and "inscric" not in s:
        dia, mes = int(m.group(1)), int(m.group(2))
        ano = int(m.group(3)) if m.group(3) else hoje.year
        try:
            d = datetime(ano, mes, dia).date()
        except ValueError:
            return ""
        if not m.group(3) and d > hoje:  # "28/12" visto em janeiro é do ano anterior
            d = d.replace(year=ano - 1)
        return d.isoformat()
    return ""


def carregar() -> dict:
    if ARQ_DADOS.exists():
        return json.loads(ARQ_DADOS.read_text(encoding="utf-8"))
    return {"vagas": {}, "execucoes": []}


def coletar(banco: dict, agora: datetime) -> list[dict]:
    hoje = agora.date().isoformat()
    status = []
    ja_hoje = {s["fonte"] for e in banco.get("execucoes", []) if e["quando"][:10] == hoje
               for s in e["fontes"] if s["ok"]}
    for nome, func in FONTES.items():
        if "SerpAPI" in nome and nome in ja_hoje:
            # o workflow roda 2x por dia; a SerpAPI grátis tem 250 buscas/mês, então
            # consulta só 1x por dia (as vagas da 1ª consulta de hoje seguem ativas)
            status.append({"fonte": nome, "ok": None, "qtd": 0, "msg": "já consultada hoje"})
            print(f"[pula] {nome}: já consultada hoje")
            continue
        try:
            achadas = [v for v in func() if relevante(v)]
            for v in achadas:
                t, d = termos_onco(v)
                v["onco_titulo"], v["onco_desc"] = t, d
                v["resumo"] = v.get("resumo", "")[:600]
                antiga = banco["vagas"].get(v["id"])
                v["primeira_vez"] = antiga["primeira_vez"] if antiga else hoje
                v["ultima_vez"] = hoje
                v["data_pub"] = data_iso(v.get("publicada", ""), agora.date())
                v["data"] = v["data_pub"] or v["primeira_vez"]
                banco["vagas"][v["id"]] = v
            status.append({"fonte": nome, "ok": True, "qtd": len(achadas), "msg": ""})
            print(f"[ok]   {nome}: {len(achadas)} vagas")
        except LookupError as e:  # fonte opcional não configurada
            status.append({"fonte": nome, "ok": None, "qtd": 0, "msg": str(e)})
            print(f"[pula] {nome}: {e}")
        except Exception as e:
            status.append({"fonte": nome, "ok": False, "qtd": 0, "msg": f"{type(e).__name__}: {e}"[:300]})
            print(f"[ERRO] {nome}: {e}")
            traceback.print_exc()
    banco["execucoes"] = ([{"quando": agora.isoformat(timespec="minutes"), "fontes": status}]
                          + banco.get("execucoes", []))[:60]
    return status


def ativas(banco: dict, agora: datetime) -> list[dict]:
    limite = (agora.date() - timedelta(days=DIAS_ATIVA)).isoformat()
    lim_nova = (agora.date() - timedelta(days=DIAS_NOVA - 1)).isoformat()
    # A mesma vaga costuma estar em vários sites: agrupa por título + empresa.
    grupos: dict[str, dict] = {}
    prioridade = ["Gupy", "Vagas.com", "InfoJobs", "Catho", "LinkedIn"]  # quem tem mais detalhe
    for v in sorted(banco["vagas"].values(),
                    key=lambda v: prioridade.index(v["fonte"]) if v["fonte"] in prioridade else 99):
        if v["ultima_vez"] < limite:
            continue
        emp = re.sub(r"[^a-z0-9]", "", sem_acento(v["empresa"]))
        if not emp or "confidencial" in emp:
            chave = v["id"]
        else:
            chave = re.sub(r"[^a-z0-9]", "", sem_acento(v["titulo"])) + "|" + emp[:12]
        g = grupos.get(chave)
        if g is None:
            g = dict(v, outras=[], chave=chave)
            grupos[chave] = g
        elif v["fonte"] != g["fonte"] and all(v["fonte"] != o[0] for o in g["outras"]):
            g["outras"].append((v["fonte"], v["url"]))
            g["primeira_vez"] = min(g["primeira_vez"], v["primeira_vez"])
            g["data"] = max(g.get("data", ""), v.get("data", ""))
            g["data_pub"] = max(g.get("data_pub", ""), v.get("data_pub", ""))
            g["onco_titulo"] = sorted(set(g["onco_titulo"]) | set(v["onco_titulo"]))
            g["onco_desc"] = sorted((set(g["onco_desc"]) | set(v["onco_desc"])) - set(g["onco_titulo"]))
    vs = []
    for v in grupos.values():
        v["nova"] = v["primeira_vez"] >= lim_nova
        v["onco"] = bool(v["onco_titulo"] or v["onco_desc"])
        v["clinica"] = bool(re.search(TERMOS_CLINICA, sem_acento(f"{v['titulo']} {v['empresa']}"))
                            or re.search(TERMOS_CLINICA_DESC, sem_acento(v.get("resumo", ""))))
        v["regiao"], v["cidade"] = regiao(v)
        v["aba"] = aba(v)
        vs.append(v)
    # mais recentes primeiro (data de publicação; sem ela, o dia em que o monitor viu a vaga)
    vs.sort(key=lambda v: (v.get("data") or v["primeira_vez"], v["primeira_vez"]), reverse=True)
    return vs


# ------------------------------------------------------------- cidade / aba
def regiao(v: dict) -> tuple[str, str]:
    """Devolve (região, cidade). Região: 'capital' (cidade do Rio de Janeiro),
    'interior' (outra cidade do estado) ou 'indef' (local não informado ou ambíguo)."""
    if v["fonte"] == "PCI Concursos":
        m = re.search(r"prefeitura (?:municipal )?(?:da estancia \w+ )?de ([a-z' ]+?)\s*(?:-|\brj\b|$)",
                      sem_acento(f"{v['titulo']} {v['empresa']}"))
        if not m:
            return "indef", ""
        cidade = m.group(1).strip()
    else:
        s = sem_acento(v["local"])
        if "regiao" in s or "+" in s or "remoto" in s:
            return "indef", ""
        cidade = re.split(r"\s*(?:,|/|\s-\s|·)\s*", s)[0].strip()
    if cidade in ("", "rj", "nacional", "brasil", "estado do rio de janeiro"):
        return "indef", ""
    return ("capital" if cidade == "rio de janeiro" else "interior"), cidade


def aba(v: dict) -> str:
    if v["fonte"] == "PCI Concursos":
        return "concursos"
    if v["onco"]:
        return "onco"
    return "clinica" if v["clinica"] else "geral"


# ------------------------------------------------------------------ página
ABAS = [
    ("onco", "Nutricionista oncológica"),
    ("clinica", "Nutricionista clínica"),
    ("geral", "Nutricionista geral"),
    ("concursos", "Concursos"),
]


def base(fonte: str) -> str:
    """"Google Jobs (Indeed)" -> "Google Jobs" (para o filtro de fontes)"""
    return fonte.split(" (")[0]


def br(iso: str) -> str:
    """2026-12-08 -> 08/12/2026"""
    return "/".join(reversed(iso.split("-"))) if iso else ""


def cartao(v: dict) -> str:
    e = html.escape
    selos = []
    if v["nova"]:
        selos.append('<span class="selo nova">nova</span>')
    if v["onco_titulo"]:
        selos.append(f'<span class="selo onco">{e(", ".join(v["onco_titulo"]))}</span>')
    if v["onco_desc"]:
        selos.append(f'<span class="selo onco-fraco" title="termo aparece só na descrição">'
                     f'descrição cita: {e(", ".join(v["onco_desc"]))}</span>')
    meta = " · ".join(e(x) for x in (v["empresa"], v["local"]) if x)
    if v["fonte"] == "PCI Concursos":
        pub = f' · {e(v["publicada"])}' if v.get("publicada") else ""
    elif v.get("data_pub"):
        pub = f' · publicada em {br(v["data_pub"])}'
    else:
        pub = ""
    fontes = [v["fonte"]] + [f for f, _ in v.get("outras", [])]
    tambem = "".join(f' · também no <a href="{e(u)}" target="_blank" rel="noopener">{e(f)}</a>'
                     for f, u in v.get("outras", []))
    busca = e(sem_acento(" ".join([v["titulo"], v["empresa"], v["local"], v.get("resumo", "")] + fontes)))
    return (
        f'<li class="vaga" data-busca="{busca}" data-fontes="{e("|".join(fontes + [base(f) for f in fontes]))}" '
        f'data-nova="{int(v["nova"])}" data-regiao="{v["regiao"]}">'
        f'<div class="linha1"><a href="{e(v["url"])}" target="_blank" rel="noopener">{e(v["titulo"])}</a>'
        f'{"".join(selos)}</div>'
        f'<div class="meta">{meta}</div>'
        f'<div class="meta fraco">{e(v["fonte"])}{pub}{tambem} · vista pelo monitor em {br(v["primeira_vez"])}</div>'
        f'</li>'
    )


def render(vs: list[dict], status: list[dict], agora: datetime) -> str:
    e = html.escape
    por_aba = {k: [v for v in vs if v["aba"] == k] for k, _ in ABAS}
    fontes = sorted({base(v["fonte"]) for v in vs} | {base(f) for v in vs for f, _ in v.get("outras", [])})
    opcoes = "".join(f'<option>{e(f)}</option>' for f in fontes)
    botoes = "".join(
        f'<button role="tab" id="tab-{k}" aria-controls="painel-{k}" data-aba="{k}">'
        f'{e(nome)} <span class="cont" id="cont-{k}">{len(por_aba[k])}</span></button>'
        for k, nome in ABAS
    )
    paineis = "".join(
        f'<section role="tabpanel" id="painel-{k}" aria-labelledby="tab-{k}" hidden>'
        f'<ul>{"".join(cartao(v) for v in por_aba[k])}</ul>'
        f'<p class="vazio" hidden>Nenhuma vaga {"" if por_aba[k] else "nesta aba hoje"}'
        f'{" com esses filtros" if por_aba[k] else ""}.</p>'
        f'</section>'
        for k, _ in ABAS
    )
    linhas_status = "".join(
        f'<tr><td>{e(s["fonte"])}</td>'
        f'<td class="{"ok" if s["ok"] else ("pula" if s["ok"] is None else "erro")}">'
        f'{"ok" if s["ok"] else (("pulada" if "hoje" in s["msg"] else "não configurada") if s["ok"] is None else "falhou")}</td>'
        f'<td>{s["qtd"] if s["ok"] else ""}</td><td class="fraco">{e(s["msg"])}</td></tr>'
        for s in status
    )
    falhas = sum(1 for s in status if s["ok"] is False)
    aviso_falha = (f' <span class="erro">· {falhas} fonte(s) falharam</span>' if falhas else "")
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vagas de nutricionista · RJ</title>
<style>
:root {{ --fundo:#fafaf7; --texto:#1d2420; --fraco:#6b736e; --linha:#e3e5df; --verde:#2f6b4f;
        --onco:#7a3e9d; --onco-bg:#f2e9f7; --nova:#b5541c; --nova-bg:#fbeee5; --aba:#eef0ea; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --fundo:#161a18; --texto:#e7ebe8; --fraco:#9aa39e; --linha:#2b312e; --verde:#7cc4a0;
          --onco:#d3a6ee; --onco-bg:#2e2236; --nova:#f0a070; --nova-bg:#3a2619; --aba:#222825; }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--fundo); color:var(--texto) }}
main {{ max-width:880px; margin:0 auto; padding:32px 20px 64px }}
h1 {{ font-size:1.6rem; margin:0 0 4px }}
.fraco {{ color:var(--fraco); font-size:.88rem }}
.erro {{ color:#c0392b; font-weight:600 }}
.topo {{ position:sticky; top:0; background:var(--fundo); z-index:1; padding-top:12px }}
.filtros {{ display:flex; gap:10px 16px; flex-wrap:wrap; align-items:center; margin:12px 0 }}
input, select {{ font:inherit; padding:6px 10px; border:1px solid var(--linha); border-radius:6px; background:transparent; color:inherit }}
input[type=search] {{ flex:1; min-width:200px }}
label {{ display:flex; align-items:center; gap:6px; font-size:.92rem; cursor:pointer; user-select:none }}
input[type=checkbox] {{ width:16px; height:16px; accent-color:var(--verde) }}
.grupo {{ display:flex; gap:14px; flex-wrap:wrap; padding:4px 12px; border:1px solid var(--linha); border-radius:8px }}
[role=tablist] {{ display:flex; gap:4px; flex-wrap:wrap; border-bottom:1px solid var(--linha) }}
[role=tab] {{ font:inherit; font-size:.95rem; border:0; background:none; color:var(--fraco); padding:10px 14px;
              border-bottom:3px solid transparent; margin-bottom:-1px; cursor:pointer; border-radius:6px 6px 0 0 }}
[role=tab]:hover {{ background:var(--aba); color:var(--texto) }}
[role=tab][aria-selected=true] {{ color:var(--texto); font-weight:600; border-bottom-color:var(--verde) }}
#tab-onco[aria-selected=true] {{ border-bottom-color:var(--onco) }}
.cont {{ font-size:.78rem; background:var(--aba); color:var(--fraco); padding:1px 7px; border-radius:99px; margin-left:4px; font-weight:500 }}
ul {{ list-style:none; margin:0; padding:0 }}
.vaga {{ padding:12px 0; border-bottom:1px solid var(--linha) }}
.linha1 {{ display:flex; flex-wrap:wrap; align-items:baseline; gap:8px }}
.linha1 a {{ color:var(--verde); font-weight:600; text-decoration:none }} .linha1 a:hover {{ text-decoration:underline }}
.meta {{ font-size:.92rem }} .meta a {{ color:inherit }}
.selo {{ font-size:.75rem; padding:1px 8px; border-radius:99px; white-space:nowrap }}
.nova {{ color:var(--nova); background:var(--nova-bg); font-weight:600 }}
.onco {{ color:var(--onco); background:var(--onco-bg); font-weight:600 }}
.onco-fraco {{ color:var(--onco); border:1px solid var(--onco-bg) }}
.vazio {{ color:var(--fraco); padding:16px 0 }}
details {{ margin-top:40px }} summary {{ cursor:pointer; color:var(--fraco); font-size:.9rem }}
table {{ border-collapse:collapse; width:100%; font-size:.88rem; margin-top:8px }}
td {{ padding:4px 8px 4px 0; border-bottom:1px solid var(--linha); vertical-align:top }}
td.ok {{ color:var(--verde) }} td.erro {{ color:#c0392b; font-weight:600 }} td.pula {{ color:var(--fraco) }}
</style></head><body><main>
<h1>Vagas de nutricionista no RJ</h1>
<div class="fraco">Atualizada em {agora.strftime('%d/%m/%Y às %H:%M')} (horário de Brasília) · {len(vs)} vagas no estado do RJ{aviso_falha}</div>
<div class="topo">
  <div class="filtros">
    <div class="grupo">
      <label><input type="checkbox" id="capital" checked> Cidade do Rio de Janeiro</label>
      <label><input type="checkbox" id="interior" checked> Outras cidades do RJ</label>
    </div>
    <label><input type="checkbox" id="sonovas"> Só novas</label>
  </div>
  <div class="filtros">
    <input type="search" id="q" placeholder="Filtrar (ex.: hospital, Niterói, Rede D'Or)">
    <select id="fonte"><option value="">Todas as fontes</option>{opcoes}</select>
  </div>
  <div role="tablist" aria-label="Tipo de vaga">{botoes}</div>
</div>
{paineis}
<details><summary>Fontes nesta atualização e como funciona</summary>
<table>{linhas_status}</table>
<p class="fraco">A aba oncológica reúne as vagas com termos de oncologia no título, na empresa ou na
descrição. O selo claro indica que o termo aparece só na descrição, por exemplo "pós em oncologia
desejável". A aba clínica reúne as vagas hospitalares, ambulatoriais e de atendimento a pacientes.
Vagas sem cidade definida, como "Rio de Janeiro e Região", aparecem com qualquer um dos dois filtros
de cidade marcado. As vagas aparecem da mais recente para a mais antiga, pela data de publicação no site. Nos concursos, a data é o dia em que o monitor viu o concurso pela primeira vez. Uma vaga sai da lista quando fica {DIAS_ATIVA} dias sem aparecer em nenhuma busca.</p>
</details>
</main>
<script>
const $ = id => document.getElementById(id);
const abas = [...document.querySelectorAll('[role=tab]')];
const norm = s => s.normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase();

function abre(k) {{
  abas.forEach(b => {{
    const sel = b.dataset.aba === k;
    b.setAttribute('aria-selected', sel);
    b.tabIndex = sel ? 0 : -1;
    $('painel-' + b.dataset.aba).hidden = !sel;
  }});
  history.replaceState(null, '', '#' + k);
}}
abas.forEach((b, i) => {{
  b.addEventListener('click', () => abre(b.dataset.aba));
  b.addEventListener('keydown', ev => {{
    const d = ev.key === 'ArrowRight' ? 1 : ev.key === 'ArrowLeft' ? -1 : 0;
    if (d) {{ const n = abas[(i + d + abas.length) % abas.length]; abre(n.dataset.aba); n.focus(); }}
  }});
}});

function filtra() {{
  const termo = norm($('q').value.trim()), fonte = $('fonte').value, novas = $('sonovas').checked;
  const cap = $('capital').checked, int = $('interior').checked;
  abas.forEach(b => {{
    const painel = $('painel-' + b.dataset.aba);
    let n = 0;
    painel.querySelectorAll('.vaga').forEach(li => {{
      const r = li.dataset.regiao;
      const okCidade = r === 'capital' ? cap : r === 'interior' ? int : (cap || int);
      const ok = okCidade && (!termo || li.dataset.busca.includes(termo))
                 && (!fonte || li.dataset.fontes.split('|').includes(fonte))
                 && (!novas || li.dataset.nova === '1');
      li.hidden = !ok; n += ok;
    }});
    $('cont-' + b.dataset.aba).textContent = n;
    painel.querySelector('.vazio').hidden = n > 0;
  }});
}}
['q', 'fonte', 'sonovas', 'capital', 'interior'].forEach(id => $(id).addEventListener('input', filtra));
const inicial = location.hash.slice(1);
abre(abas.some(b => b.dataset.aba === inicial) ? inicial : 'onco');
filtra();
</script>
</body></html>
"""


def preparar_aviso(vs: list[dict], banco: dict, teste: bool = False) -> int:
    """Escreve aviso.md com as vagas oncológicas ainda não avisadas e as marca como
    avisadas. O workflow transforma o arquivo numa issue, e o GitHub manda o e-mail.
    Devolve quantas vagas entraram no aviso."""
    avisadas = set(banco.get("avisadas", []))
    novas = [v for v in vs if v["aba"] == "onco" and v["chave"] not in avisadas]
    if teste and not novas:
        novas = [dict(v, onco_titulo=["TESTE"], onco_desc=[]) for v in vs if v["aba"] == "clinica"][:1]
    if ARQ_AVISO.exists():
        ARQ_AVISO.unlink()
    if not novas:
        return 0
    e = lambda x: x.replace("|", "/").replace("[", "(").replace("]", ")")
    n = len(novas)
    titulo = (("[TESTE] " if teste else "")
              + (f"Nova vaga de nutricionista oncológica: {novas[0]['titulo']}" if n == 1
                 else f"{n} novas vagas de nutricionista oncológica no RJ"))
    linhas = [titulo, ""]
    if teste:
        linhas += ["**Este é um aviso de teste.** A vaga abaixo não é de oncologia; ela foi usada só "
                   "para conferir se o e-mail chega. Pode fechar esta issue.", ""]
    for v in novas:
        onde = " · ".join(x for x in (v["empresa"], v["local"]) if x)
        termos = v["onco_titulo"] or [f"descrição cita {t}" for t in v["onco_desc"]]
        pub = f" · publicada em {br(v['data_pub'])}" if v.get("data_pub") else ""
        linhas += [f"### [{e(v['titulo'])}]({v['url']})",
                   f"{e(onde)}  ",
                   f"{v['fonte']}{pub} · termos: {', '.join(termos)}", ""]
    linhas += [f"Todas as vagas: {URL_PAGINA}#onco"]
    ARQ_AVISO.write_text("\n".join(linhas), encoding="utf-8")
    if not teste:
        banco["avisadas"] = sorted(avisadas | {v["chave"] for v in novas})
    return n


def main() -> None:
    agora = datetime.now(FUSO)
    banco = carregar()
    status = coletar(banco, agora)
    vs = ativas(banco, agora)
    n_aviso = preparar_aviso(vs, banco, teste=os.environ.get("TESTE_AVISO") == "true")
    if n_aviso:
        print(f"Aviso preparado: {n_aviso} vaga(s) -> {ARQ_AVISO}")
    ARQ_DADOS.parent.mkdir(parents=True, exist_ok=True)
    ARQ_DADOS.write_text(json.dumps(banco, ensure_ascii=False, indent=1), encoding="utf-8")
    ARQ_PAGINA.parent.mkdir(parents=True, exist_ok=True)
    ARQ_PAGINA.write_text(render(vs, status, agora), encoding="utf-8")
    resumo = ", ".join(f"{nome}: {sum(v['aba'] == k for v in vs)}" for k, nome in ABAS)
    print(f"\n{len(vs)} vagas ativas ({resumo}; {sum(v['nova'] for v in vs)} novas) -> {ARQ_PAGINA}")
    if all(s["ok"] is False for s in status if s["ok"] is not None):
        raise SystemExit("Todas as fontes falharam.")


if __name__ == "__main__":
    main()
