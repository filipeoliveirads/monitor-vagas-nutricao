"""Coletores de vagas, um por site.

Cada coletor devolve uma lista de dicionários no formato:
    {id, fonte, titulo, empresa, local, url, publicada, resumo}

Sites mudam o HTML sem aviso: se um coletor quebrar, o monitor registra o erro
na página e continua com os outros.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
SESSAO = requests.Session()
SESSAO.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
TIMEOUT = 30


def _get(url: str, **kw) -> requests.Response:
    r = SESSAO.get(url, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    time.sleep(1.5)  # educação com os servidores
    return r


def _soup(url: str) -> BeautifulSoup:
    return BeautifulSoup(_get(url).text, "html.parser")


def _txt(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el else ""


def _limpa_html(s: str) -> str:
    return re.sub(r"\s+", " ", BeautifulSoup(s or "", "html.parser").get_text(" ")).strip()


# --------------------------------------------------------------------- Gupy
def gupy() -> list[dict]:
    """API pública do portal de vagas da Gupy (usada por Rede D'Or, Oncoclínicas e
    muitos hospitais). Traz a descrição completa da vaga."""
    vagas, vistos = [], set()
    for termo in ("nutricionista", "nutrição"):
        offset = 0
        while True:
            r = _get(
                "https://portal.gupy.io/api/job-search/jobs",
                params={"jobName": termo, "limit": 100, "offset": offset},
            ).json()
            dados = r.get("data", [])
            for j in dados:
                if j["id"] in vistos:
                    continue
                vistos.add(j["id"])
                if (j.get("state") or "") != "Rio de Janeiro":
                    continue
                local = ", ".join(x for x in (j.get("city"), j.get("state")) if x)
                if j.get("workplaceType") == "remote":
                    local += " · Remoto"
                vagas.append({
                    "id": f"gupy-{j['id']}",
                    "fonte": "Gupy",
                    "titulo": j.get("name", ""),
                    "empresa": j.get("careerPageName", ""),
                    "local": local,
                    "url": j.get("jobUrl", ""),
                    "publicada": (j.get("publishedDate") or "")[:10],
                    "resumo": _limpa_html(j.get("description", "")),
                })
            offset += len(dados)
            if not dados or offset >= r.get("pagination", {}).get("total", 0):
                break
    return vagas


# ---------------------------------------------------------------- Vagas.com
def vagas_com() -> list[dict]:
    vagas = []
    for caminho in ("vagas-de-nutricionista", "vagas-de-nutricionista-oncologica",
                    "vagas-de-nutricionista-clinica"):
        b = _soup(f"https://www.vagas.com.br/{caminho}?ordenar_por=mais_recentes")
        for li in b.select("li.vaga"):
            a = li.select_one("a.link-detalhes-vaga")
            if not a:
                continue
            local_el = li.select_one(".vaga-local")
            tip = local_el.select_one(".tooltip-place") if local_el else None
            if tip:
                tip.decompose()
            local = _txt(local_el)
            if not re.search(r"/\s*RJ\b", local):
                continue
            vagas.append({
                "id": f"vagascom-{a.get('data-id-vaga') or a['href']}",
                "fonte": "Vagas.com",
                "titulo": _txt(a),
                "empresa": _txt(li.select_one(".emprVaga")),
                "local": local,
                "url": urljoin("https://www.vagas.com.br", a["href"]),
                "publicada": _txt(li.select_one(".data-publicacao")),
                "resumo": _txt(li.select_one(".detalhes")),
            })
    return vagas


# -------------------------------------------------------------------- Catho
def catho(paginas: int = 3) -> list[dict]:
    vagas, vistos = [], set()
    for p in range(1, paginas + 1):
        b = _soup(f"https://www.catho.com.br/vagas/nutricionista/rj/?page={p}")
        novos = 0
        for art in b.select("article.offer"):
            a = art.select_one("h2.title_offer a")
            if not a:
                continue
            m = re.search(r"/(\d+)/?$", a["href"])
            vid = m.group(1) if m else a["href"]
            if vid in vistos:
                continue
            vistos.add(vid)
            novos += 1
            ps = art.select("p")
            empresa = _txt(ps[0].select_one("span")) if ps else ""
            local = ""
            for p_el in ps:
                if p_el.select_one(".i_job_location"):
                    local = re.sub(r"^\d+\s*vagas?\s*-\s*", "", _txt(p_el))
            vagas.append({
                "id": f"catho-{vid}",
                "fonte": "Catho",
                "titulo": _txt(a),
                "empresa": empresa,
                "local": local,
                "url": urljoin("https://www.catho.com.br", a["href"]),
                "publicada": _txt(art.select_one(".tag")),
                "resumo": _txt(art),
            })
        if not novos:
            break
    return vagas


# ----------------------------------------------------------------- InfoJobs
def infojobs(paginas: int = 3) -> list[dict]:
    vagas, vistos = [], set()
    base = "https://www.infojobs.com.br/empregos-em-rio-janeiro.aspx?palabra=nutricionista"
    for p in range(1, paginas + 1):
        b = _soup(base + (f"&page={p}" if p > 1 else ""))
        novos = 0
        for card in b.select("div.js_rowCard"):
            link = card.select_one("[data-href][data-id]")
            if not link or link["data-id"] in vistos:
                continue
            vistos.add(link["data-id"])
            novos += 1
            data = card.select_one(".js_date")
            texto = _txt(card)
            for h in card.select(".js_divUserVagaDistance"):
                h.decompose()
            emp = card.select_one(".js_cardLink > div.align-items-baseline")
            empresa = re.sub(r"^\d+,\d\s*", "", _txt(emp))  # tira a nota "4,6"
            loc = card.select_one(".js_cardLink > div.mb-8")
            vagas.append({
                "id": f"infojobs-{link['data-id']}",
                "fonte": "InfoJobs",
                "titulo": _txt(card.select_one(".js_vacancyTitle")),
                "empresa": empresa,
                "local": _txt(loc).rstrip(" ,") or "RJ",
                "url": urljoin("https://www.infojobs.com.br", link["data-href"]),
                "publicada": (data.get("data-value", "")[:10].replace("/", "-") if data else ""),
                "resumo": texto,
            })
        if not novos:
            break
    return vagas


# BNE (bne.com.br) ficou de fora: o site recusa acesso automatizado (HTTP 403).
# As vagas do BNE costumam aparecer no Google Jobs, coberto pela fonte da SerpAPI.


# -------------------------------------------------------------- PCI Concursos
def pci_concursos() -> list[dict]:
    """Concursos e processos seletivos com cargo de nutricionista. Mantém os do RJ
    e os nacionais (sem UF), como os federais."""
    b = _soup("https://www.pciconcursos.com.br/vagas/nutricionista")
    vagas = []
    for na in b.select("div.na"):
        a = na.select_one("div.ca > a")
        if not a:
            continue
        uf = _txt(na.select_one("div.cc"))
        if uf not in ("RJ", ""):
            continue
        prazo = _txt(na.select_one("div.ce"))
        vagas.append({
            "id": f"pci-{a['href'].rstrip('/').rsplit('/', 1)[-1]}",
            "fonte": "PCI Concursos",
            "titulo": a.get("title") or _txt(a),
            "empresa": _txt(a),
            "local": uf or "Nacional",
            "url": a["href"],
            "publicada": f"inscrições até {prazo}" if prazo else "",
            "resumo": _txt(na.select_one("div.cd")),
        })
    return vagas


# ----------------------------------------------------------------- LinkedIn
def linkedin(paginas: int = 3) -> list[dict]:
    """Busca pública (sem login) do LinkedIn. Os termos de uso do LinkedIn proíbem
    coleta automática; o site também bloqueia com frequência. Falhas aqui são
    esperadas e não derrubam o monitor."""
    vagas, vistos = [], set()
    for termo in ("nutricionista", "nutricionista oncologia"):
        for p in range(paginas):
            url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                   f"?keywords={quote(termo)}&location={quote('Rio de Janeiro, Brasil')}&start={25 * p}")
            r = _get(url)
            if "base-search-card" not in r.text:
                if p == 0 and not vagas:
                    raise RuntimeError("LinkedIn devolveu página de bloqueio")
                break
            b = BeautifulSoup(r.text, "html.parser")
            for card in b.select("div.base-search-card"):
                urn = card.get("data-entity-urn", "")
                vid = urn.rsplit(":", 1)[-1]
                if not vid or vid in vistos:
                    continue
                vistos.add(vid)
                local = _txt(card.select_one(".job-search-card__location"))
                if not re.search(r"Rio de Janeiro|\bRJ\b", local):
                    continue
                a = card.select_one("a.base-card__full-link")
                t = card.select_one("time")
                vagas.append({
                    "id": f"linkedin-{vid}",
                    "fonte": "LinkedIn",
                    "titulo": _txt(card.select_one(".base-search-card__title")),
                    "empresa": _txt(card.select_one(".base-search-card__subtitle")),
                    "local": local,
                    "url": (a["href"].split("?")[0] if a else f"https://www.linkedin.com/jobs/view/{vid}"),
                    "publicada": t.get("datetime", "") if t else "",
                    "resumo": "",
                })
    return vagas


# ------------------------------------------------- Google Jobs (via SerpAPI)
def google_jobs() -> list[dict]:
    """Google Jobs reúne vagas de Indeed, LinkedIn, Glassdoor, sites de hospitais etc.
    Acesso pela SerpAPI, que exige chave (conta gratuita em serpapi.com).
    Sem a variável SERPAPI_KEY, a fonte é pulada."""
    chave = os.environ.get("SERPAPI_KEY")
    if not chave:
        raise LookupError("sem SERPAPI_KEY configurada (fonte opcional)")
    vagas, vistos = [], set()
    # (termo, nº máximo de páginas de 10 vagas). Cada página gasta 1 busca da cota:
    # 1 + 3 = até 4 buscas por dia, ~120 por mês (o plano gratuito tem 250).
    for termo, paginas in (("nutricionista oncologia", 1), ("nutricionista", 3)):
        token = None
        for _ in range(paginas):
            params = {"engine": "google_jobs", "q": termo, "hl": "pt", "gl": "br",
                      "location": "State of Rio de Janeiro, Brazil", "api_key": chave}
            if token:
                params["next_page_token"] = token
            r = _get("https://serpapi.com/search.json", params=params).json()
            if "error" in r and not r.get("jobs_results"):
                # "Google hasn't returned any results" não é erro de verdade
                if "any results" in r["error"]:
                    break
                raise RuntimeError(r["error"])
            for j in r.get("jobs_results", []):
                vid = j.get("job_id", "")[:200]
                if vid in vistos:
                    continue
                vistos.add(vid)
                opcoes = j.get("apply_options") or []
                url = opcoes[0]["link"] if opcoes else j.get("share_link", "")
                ext = j.get("detected_extensions") or {}
                via = j.get("via", "").replace("via ", "").strip()
                vagas.append({
                    "id": f"google-{vid or url}",
                    "fonte": f"Google Jobs ({via})" if via else "Google Jobs",
                    "titulo": j.get("title", ""),
                    "empresa": j.get("company_name", ""),
                    "local": j.get("location", ""),
                    "url": url,
                    "publicada": ext.get("posted_at", ""),
                    "resumo": j.get("description", ""),
                })
            token = (r.get("serpapi_pagination") or {}).get("next_page_token")
            if not token:
                break
    return vagas


FONTES = {
    "Gupy": gupy,
    "Vagas.com": vagas_com,
    "Catho": catho,
    "InfoJobs": infojobs,
    "PCI Concursos": pci_concursos,
    "LinkedIn": linkedin,
    "Google Jobs (SerpAPI)": google_jobs,
}
