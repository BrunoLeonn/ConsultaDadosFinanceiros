# macro_coleta.py — versão enxuta + prints + COPOM

import pandas as pd
import requests, certifi
from io import StringIO
import sidrapy

# ========= utilidades mínimas =========
def _get_json(url, params):
    r = requests.get(url, params=params,
                     headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"},
                     verify=certifi.where(), timeout=30)
    if r.status_code==200 and r.text.strip().startswith("["):
        return pd.DataFrame(r.json())
    return None

def _get_csv(url, params):
    r = requests.get(url, params=params,
                     headers={"User-Agent":"Mozilla/5.0","Accept":"text/csv"},
                     verify=certifi.where(), timeout=30)
    r.raise_for_status()
    txt = r.text.strip()
    if txt.startswith('[') or txt.startswith('{'):
        return pd.DataFrame(pd.json_normalize(pd.read_json(StringIO(txt))))
    sep = ';' if ';' in txt.splitlines()[0] else ','
    dec = ',' if sep == ';' else '.'
    return pd.read_csv(StringIO(txt), sep=sep, decimal=dec)

def sgs(cod:int, data_ini:str, data_fim:str) -> pd.Series:
    base = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{cod}/dados"
    params = {"dataInicial":data_ini, "dataFinal":data_fim, "formato":"json"}
    df = _get_json(base, params)
    if df is None:
        params["formato"] = "csv"
        df = _get_csv(base, params)
    df["data"]  = pd.to_datetime(df["data"], dayfirst=True)
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    return df.set_index("data")["valor"].sort_index()

def sgs_diaria_em_blocos(cod:int, ano_ini:int, ano_fim:int, bloco:int=8) -> pd.Series:
    partes, a = [], ano_ini
    while a <= ano_fim:
        b = min(a+bloco-1, ano_fim)
        partes.append(sgs(cod, f"01/01/{a}", f"31/12/{b}"))
        a = b+1
    s = pd.concat(partes).sort_index()
    return s[~s.index.duplicated(keep="last")]

def sidra_series_mensal(url_api: str, nome: str) -> pd.Series:
    r = requests.get(url_api, headers={"User-Agent":"Mozilla/5.0"},
                     verify=certifi.where(), timeout=30)
    r.raise_for_status()
    df = pd.DataFrame(r.json()).iloc[1:].reset_index(drop=True)
    col_mes = next(c for c in ["D2C","D3C","D4C","D5C"]
                   if c in df.columns and df[c].astype(str).str.match(r"\d{6}").any())
    df["mes"] = pd.to_datetime(df[col_mes].astype(str) + "01", format="%Y%m%d")
    v = df["V"].astype(str).str.replace(",", ".", regex=False)
    s = pd.to_numeric(v, errors="coerce").rename(nome)
    return pd.Series(s.values, index=df["mes"]).sort_index().resample("ME").last()

def sidra_series_anual(url_api: str, nome: str) -> pd.Series:
    """
    Lê série ANUAL do SIDRA e devolve como Series anual (fim de ano).
    Droppa linhas sem ano válido.
    """
    r = requests.get(url_api, headers={"User-Agent": "Mozilla/5.0"},
                     verify=certifi.where(), timeout=30)
    r.raise_for_status()
    df = pd.DataFrame(r.json()).iloc[1:].reset_index(drop=True)

    # tenta achar a coluna que contém anos AAAA
    col_ano = next(
        c for c in ["D2C", "D3C", "D4C", "D5C"]
        if c in df.columns and df[c].astype(str).str.fullmatch(r"\d{4}").any()
    )

    # valores numéricos (vírgula decimal)
    v = pd.to_numeric(df["V"].astype(str).str.replace(",", ".", regex=False),
                      errors="coerce")

    # índice no último dia do ano (pode gerar NaT se linha não for ano)
    anos = pd.to_numeric(df[col_ano], errors="coerce")
    idx = pd.to_datetime(anos.astype("Int64").astype(str) + "-12-31",
                     format="%Y-%m-%d", errors="coerce")

    # monta, remove índices inválidos (NaT) e só então resampleia
    s = pd.Series(v.values, index=idx, name=nome)
    s = s[~s.index.isna()].sort_index()

    # frequência anual “ano civil” terminando em dezembro
    return s.resample("YE-DEC").last()

def ler_abecip_totais_csv(path: str):
    """
    Lê CSV com colunas: Periodo;Unidades Financiadas;Valores
    Retorna duas Series mensais: abecip_unidades, abecip_valores.
    Tolerante a BOM, acentos e variações de nomes.
    """
    # tenta encodings comuns
    df = None
    for enc in ("utf-8-sig", "latin-1", "cp1252"):
        try:
            df = pd.read_csv(path, sep=";", encoding=enc)
            break
        except Exception:
            pass
    if df is None:
        df = pd.read_csv(path, sep=";")  # último recurso

    # normaliza cabeçalhos
    from unicodedata import normalize as _norm
    def norm(s):
        s = str(s).replace("\ufeff", "").strip().lower()
        s = _norm("NFKD", s).encode("ascii", "ignore").decode("ascii")
        return s

    cols = {norm(c): c for c in df.columns}
    c_per = next((cols[k] for k in cols if "period" in k or "data" in k), None)
    c_uni = next((cols[k] for k in cols if "unid"   in k), None)
    c_val = next((cols[k] for k in cols if "valor"  in k), None)
    if not all([c_per, c_uni, c_val]):
        raise KeyError(f"Colunas esperadas não encontradas. Lidas: {list(df.columns)}")

    # datas -> fim do mês
    dt = pd.to_datetime(df[c_per], dayfirst=True, errors="coerce")
    dt = dt + pd.offsets.MonthEnd(0)

    # números BR -> ponto decimal
    def to_num(s):
        return pd.to_numeric(
            s.astype(str).str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
            errors="coerce"
        )
    unid = to_num(df[c_uni])
    valo = to_num(df[c_val])

    s_unid = pd.Series(unid.values, index=dt, name="SBPE_unidades").dropna()
    s_valo = pd.Series(valo.values, index=dt, name="SBPE_valores").dropna()

    # frequência mensal, fim-de-mês
    s_unid = s_unid.sort_index().resample("ME").last()
    s_valo = s_valo.sort_index().resample("ME").last()
    return s_unid, s_valo

# === FGTS (CAIXA) — ler CSV anual e subir pra mensal ===
def ler_fgts_totais_csv(path: str):
    """
    Lê 'Contratacoes_FGTS.csv' com colunas: Periodo;Unidades;Valores (anual).
    Retorna duas Series MENSAIS (fim de mês), com os valores anuais replicados:
      - fgts_unidades
      - fgts_valores
    """
    # encodings comuns + cabeçalho com BOM/acentos
    df = None
    for enc in ("utf-8-sig", "latin-1", "cp1252"):
        try:
            df = pd.read_csv(path, sep=";", encoding=enc)
            break
        except Exception:
            pass
    if df is None:
        df = pd.read_csv(path, sep=";")

    # normaliza nomes
    from unicodedata import normalize as _norm
    def norm(s):
        s = str(s).replace("\ufeff", "").strip().lower()
        s = _norm("NFKD", s).encode("ascii","ignore").decode("ascii")
        return s

    cols = {norm(c): c for c in df.columns}
    c_per = next((cols[k] for k in cols if "period" in k or k=="ano"), None)
    c_uni = next((cols[k] for k in cols if "unid"   in k), None)
    c_val = next((cols[k] for k in cols if "valor"  in k), None)
    if not all([c_per, c_uni, c_val]):
        raise KeyError(f"FGTS: não achei colunas esperadas. Lidas: {list(df.columns)}")

    # ano -> 31/12/AAAA
    anos = pd.to_numeric(df[c_per], errors="coerce")
    idxA  = pd.to_datetime(anos.astype("Int64").astype(str) + "-12-31", errors="coerce")

    # números: remove milhar ".", troca vírgula por ponto
    def to_num(s):
        return pd.to_numeric(
            s.astype(str).str.replace(".","", regex=False).str.replace(",",".", regex=False),
            errors="coerce"
        )
    unidA = to_num(df[c_uni])
    valorA= to_num(df[c_val])

    s_unid_A = pd.Series(unidA.values, index=idxA, name="fgts_unidades").dropna()
    s_valo_A = pd.Series(valorA.values, index=idxA, name="fgts_valores").dropna()

    # garante frequência anual (ano civil) e sobe para mensal replicando
    s_unid_A = s_unid_A.sort_index().resample("YE-DEC").last()
    s_valo_A = s_valo_A.sort_index().resample("YE-DEC").last()

    s_unid_M = s_unid_A.resample("ME").ffill().rename("fgts_unidades")
    s_valo_M = s_valo_A.resample("ME").ffill().rename("fgts_valores")
    return s_unid_M, s_valo_M


def ler_imob_b3_csv_tabelado(path: str, nome: str = "imob_b3") -> pd.Series:
    df = pd.read_csv(path, sep=";", encoding="latin-1")
    def norm(s):
        return (s.lower().strip()
                .replace("ã","a").replace("â","a").replace("á","a")
                .replace("ê","e").replace("é","e")
                .replace("í","i").replace("ó","o").replace("ô","o")
                .replace("ú","u").replace("ç","c"))
    cols = {norm(c): c for c in df.columns}
    c_mes   = next(c for k,c in cols.items() if "mes" in k)
    c_ano   = cols.get("ano", next(c for k,c in cols.items() if "ano" in k))
    c_valor = next(c for k,c in cols.items() if any(w in k for w in ["valor","indice","fech","ultimo"]))
    mes  = pd.to_numeric(df[c_mes], errors="coerce").astype("Int64")
    ano  = pd.to_numeric(df[c_ano], errors="coerce").astype("Int64")
    data = pd.to_datetime(pd.DataFrame({"year": ano, "month": mes, "day": 1}), errors="coerce")
    val = (df[c_valor].astype(str).str.replace(".","", regex=False).str.replace(",",".", regex=False))
    val = pd.to_numeric(val, errors="coerce")
    s = pd.Series(val.values, index=data, name=nome).dropna()
    return s[~s.index.isna()].sort_index().resample("ME").last()

# ===== COPOM via API de comunicados =====
def fetch_copom_decision_dates(ano_ini=2000, ano_fim=2025) -> pd.DatetimeIndex:
    """
    Usa https://www.bcb.gov.br/api/servico/sitebcb/copom/comunicados?quantidade=500
    para obter as datas de divulgação da decisão (dataReferencia).
    """
    url = "https://www.bcb.gov.br/api/servico/sitebcb/copom/comunicados"
    print(">> COPOM: baixando 'comunicados'…")
    try:
        r = requests.get(url,
                         params={"quantidade": 500},
                         headers={"Accept":"application/json","User-Agent":"Mozilla/5.0"},
                         verify=certifi.where(), timeout=30)
        r.raise_for_status()
        itens = r.json().get("conteudo", [])
        datas = []
        for it in itens:
            d = pd.to_datetime(it.get("dataReferencia"), errors="coerce")
            if pd.notna(d) and (ano_ini <= d.year <= ano_fim):
                datas.append(d.normalize())
        out = pd.DatetimeIndex(sorted(set(datas)))
        print(f"   OK: {len(out)} decisões (2000–2025).")
        return out
    except Exception as e:
        print(f"   Falhou API de comunicados: {e}")
        return pd.DatetimeIndex([])


# ========= CONFIG =========
ANO_INI, ANO_FIM = 2000, 2025
DATA_INI, DATA_FIM = f"01/01/{ANO_INI}", f"31/12/{ANO_FIM}"
idx_completo = pd.date_range(f"{ANO_INI}-01-01", f"{ANO_FIM}-12-31", freq="ME")

SERIES_MENSAL = {
    "ipca_mes": 433,
    "igpm_mes": 189,
    "ibc_br": 24363,
    "credito_habitacional": 20682,
    "incc_m": 7456,
    "sinapi_SGS": 7495,
    "insumos_construcao": 21868,
    "cred_pib_constr": 22062,
    "emprego_formal_idx": 25255,
    "mat_constr_dessaz": 28484,
    "estoque_emp_formal": 28770,
    "cred_setor_constr": 22030,
    "juros_credito_total": 20714,
}

SERIES_TRIMESTRAL = {
    "pib_constr_trimestral": 22087,  # <- o que você achou
    "ivgr_trimestral": 21340,  # IVG-R trimestral (se existir no SGS; senão via BCB/planilha)
}

SERIES_DIARIA = {
    "selic_meta_aa": 432,
    "selic_over_aa": 4189,
    "usdbrl_ptax_venda": 1,
   # "BOVESPA": 7,
}

URL_PNAD = "https://apisidra.ibge.gov.br/values/t/4093/n1/all/v/1641/p/all/c2/6794"

# ========= COLETA =========


mensais = []

print(">> PAIC (gastos de pessoal, 1990–2025)…", end="")
url_paic_9095 = "https://apisidra.ibge.gov.br/values/t/586/n1/all/v/630/p/all/c12440/110016"
url_paic_9601 = "https://apisidra.ibge.gov.br/values/t/239/n1/all/v/630/p/all/c12440/110016"
url_paic_0207 = "https://apisidra.ibge.gov.br/values/t/2589/n1/all/v/630/p/first%205/c12296/105185"
url_paic_2007 = "https://apisidra.ibge.gov.br/values/t/1448/n1/all/v/410/p/all/c12296/105185"

try:
    paic_9095 = sidra_series_anual(url_paic_9095, "paic_9095")
    paic_9601 = sidra_series_anual(url_paic_9601, "paic_9601")
    paic_0207 = sidra_series_anual(url_paic_0207, "paic_0207")
    paic_2007 = sidra_series_anual(url_paic_2007, "paic_2007")

    # Série ANUAL consolidada (index 31/12 de cada ano)
    paic_full_A = (paic_9095
                   .combine_first(paic_9601)
                   .combine_first(paic_0207)
                   .combine_first(paic_2007)
                   .rename("paic_gastos_pessoal"))

    # Sobe para MENSAL replicando o valor do ano em todos os meses
    paic_full_M = paic_full_A.resample("ME").ffill().rename("paic_gastos_pessoal")

    mensais.append(paic_full_M)
    print(f" ok ({paic_full_M.first_valid_index().date()} → {paic_full_M.last_valid_index().date()})")
except Exception as e:
    print(" falhou:", e)

print(">> ABECIP (financiamentos — unidades e valores)…", end="")
try:
    abecip_unid, abecip_valo = ler_abecip_totais_csv("abecip_totais.csv")
    mensais += [abecip_unid, abecip_valo]
    ini, fim = abecip_unid.first_valid_index().date(), abecip_unid.last_valid_index().date()
    print(f" ok ({ini} → {fim})")
except Exception as e:
    print(" falhou:", e)

print(">> FGTS/CAIXA (Contratações — unidades e valores, ANUAL → MENSAL)…", end="")
try:
    fgts_unid, fgts_valo = ler_fgts_totais_csv("Contratacoes_FGTS.csv")
    mensais += [fgts_unid, fgts_valo]
    i1, i2 = fgts_unid.first_valid_index().date(), fgts_unid.last_valid_index().date()
    print(f" ok ({i1} → {i2})")
except Exception as e:
    print(" falhou:", e)



# SINAPI
print(">> SINAPI (SIDRA + SGS)…")
sinapi_sidra = sidra_series_mensal(
    "https://apisidra.ibge.gov.br/values/t/2296/n1/all/v/48/p/200001-202512",
    "sinapi_sidra")
sinapi_sgs = sgs(7495, DATA_INI, DATA_FIM).resample("MS").first()
sinapi_sgs.index = sinapi_sgs.index.to_period("M").to_timestamp("M")
sinapi_full = sinapi_sidra.combine_first(sinapi_sgs).rename("sinapi_sidra")
mensais.append(sinapi_full)
print(f"   SINAPI: {sinapi_full.index.min().date()} → {sinapi_full.index.max().date()}")

# PNAD (taxa de desocupação mensal, Brasil)
print(">> PNAD (taxa de desocupação)…", end="")
pnad = sidra_series_mensal(
    "https://apisidra.ibge.gov.br/values/t/4093/n1/all/v/1641/p/all/c2/6794",
    "PNAD_DESEMPREGO"
).rename("PNAD_DESEMPREGO")
mensais.append(pnad)
print(" ok")


# SGS (mensais)
print(">> SGS (mensais)…")
for nome, cod in SERIES_MENSAL.items():
    print(f"   - {nome} ({cod})…", end="")
    s = sgs(cod, DATA_INI, DATA_FIM).resample("MS").first()
    s.index = s.index.to_period("M").to_timestamp("M")
    mensais.append(s.rename(nome))
    print(f" ok ({s.notna().sum()} pontos)")

# TRIMESTRAIS (virando mensais)
print("Baixando séries TRIMESTRAIS…")
for nome, cod in SERIES_TRIMESTRAL.items():
    print(f"   - {nome} ({cod})…", end="")
    sQ = sgs(cod, DATA_INI, DATA_FIM).rename(nome)
    sQ = sQ.resample("QE-DEC").last()   # mar/jun/set/dez
    sM = sQ.resample("ME").ffill()      # replica dentro do trimestre
    mensais.append(sM.rename(nome))
    print(f" ok ({sQ.notna().sum()} trimestres)")

# IMOB
print(">> IMOB (B3 CSVs)…")
im1 = ler_imob_b3_csv_tabelado("Evolucao_Mensal 2008-2014.csv", "imob_b3")
im2 = ler_imob_b3_csv_tabelado("Evolucao_Mensal 2015-2025.csv", "imob_b3")
imob_b3 = pd.concat([im1, im2]).sort_index()
imob_b3 = imob_b3[~imob_b3.index.duplicated(keep="last")].rename("imob_b3")
mensais.append(imob_b3)
print(f"   IMOB: {imob_b3.index.min().date()} → {imob_b3.index.max().date()} ({imob_b3.notna().sum()} meses)")

# SGS (diárias) -> mensal
print(">> SGS (diárias)…")
diarias = []
for nome, cod in SERIES_DIARIA.items():
    print(f"   - {nome} ({cod})…", end="")
    s = sgs_diaria_em_blocos(cod, ANO_INI, ANO_FIM).rename(nome)
    diarias.append(s)
    print(f" ok ({s.notna().sum()} dias)")

print(">> Agregando diárias -> mensal…", end="")
aggs = {"selic_meta_aa":"last", "selic_over_aa":"mean", "usdbrl_ptax_venda":"mean"}
diarias_M = [ s.resample("ME").agg(aggs.get(s.name, "last")) for s in diarias ]
print(" ok")






# ===== COPOM =====
copom_decisoes = fetch_copom_decision_dates(ANO_INI, ANO_FIM)

# flag mensal de reunião (1 se houve pelo menos uma decisão no mês)
copom_flag_mes = pd.Series(0, index=idx_completo, name="copom_reuniao")
if len(copom_decisoes):
    copom_flag_mes.loc[copom_decisoes.to_period("M").to_timestamp("M")] = 1

# flag mensal de mudança da meta (1 se pelo menos uma mudança no mês)
print(">> Calculando flag de mudança da meta Selic (mensal)…", end="")
selic_meta = next(s for s in diarias if s.name == "selic_meta_aa")
mudancas = selic_meta[selic_meta.ne(selic_meta.shift(1))].index
selic_meta_change_mes = (pd.Series(1, index=mudancas)
                         .resample("ME").sum()
                         .reindex(idx_completo).fillna(0).clip(upper=1).astype(int)
                         .rename("selic_meta_change_mes"))
print(" ok")

# ========= BASES FINAIS =========
print("Cols em mensais:", [getattr(s, 'name', 'sem_nome') for s in mensais])
print(">> Montando base mensal…", end="")
base_M = pd.concat(mensais + diarias_M + [copom_flag_mes, selic_meta_change_mes],
                   axis=1).sort_index().reindex(idx_completo)
print(" ok")

base_D = (pd.concat(diarias, axis=1).sort_index() if diarias else pd.DataFrame())

# ========= EXPORTA =========
print(">> Exportando macro_base.xlsx…", end="")
with pd.ExcelWriter("macro_base.xlsx", engine="openpyxl", datetime_format="YYYY-MM-DD") as w:
    base_M.to_excel(w, sheet_name="mensal", index_label="data", na_rep="")
    if not base_D.empty:
        base_D.to_excel(w, sheet_name="diaria", index_label="data", na_rep="")
    if len(copom_decisoes):
        pd.DataFrame({"data_decisao": copom_decisoes}).to_excel(w, sheet_name="copom", index=False)
print(" pronto!")

print("Fim. Abra o macro_base.xlsx (abas: mensal, diaria, copom).")
