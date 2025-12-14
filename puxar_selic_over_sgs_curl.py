#!/usr/bin/env python3
import io
import time
import pandas as pd
import requests
from datetime import date, datetime

COD = 4389  # CDI.
CHUNKS = [
    ("01/01/2000", "31/12/2009"),
    ("01/01/2010", "31/12/2019"),
    ("01/01/2020", "31/12/2025"),
]
BASE = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{COD}/dados"

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "*/*",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "Referer": "https://api.bcb.gov.br/",
    "Cache-Control": "no-cache",
}

def parse_df(df):
    df["data"]  = pd.to_datetime(df["data"], dayfirst=True)
    df["valor"] = (df["valor"].astype(str)
                   .str.replace(".", "", regex=False)   # milhar
                   .str.replace(",", ".", regex=False)  # decimal
                   .astype(float))
    return df.rename(columns={"data":"Date","valor":"selic_ad"}).sort_values("Date")

def fetch_chunk(ini, fim):
    # 1) tenta CSV
    params = {"formato":"csv","dataInicial":ini,"dataFinal":fim}
    r = requests.get(BASE, params=params, headers=HEADERS, timeout=30)
    if r.status_code == 200 and r.text.strip() and "error" not in r.text.lower():
        return parse_df(pd.read_csv(io.StringIO(r.text), sep=";"))
    # 2) fallback JSON
    params = {"formato":"json","dataInicial":ini,"dataFinal":fim}
    r = requests.get(BASE, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    j = r.json()
    if isinstance(j, dict) and "error" in j:
        raise RuntimeError(f"Erro do BCB: {j}")
    return parse_df(pd.DataFrame(j))

all_parts = []
for i, (ini, fim) in enumerate(CHUNKS, 1):
    print(f"Baixando {ini} → {fim}  [{i}/{len(CHUNKS)}] ...")
    df = fetch_chunk(ini, fim)
    print(f"  {len(df)} linhas")
    all_parts.append(df)
    time.sleep(0.6)  # gentileza com o servidor

df_all = (pd.concat(all_parts, ignore_index=True)
          .drop_duplicates(subset=["Date"])
          .sort_values("Date")
          .reset_index(drop=True))

# salva (1) somente dias publicados
out1 = "cdi_ad_2000_2025_business_days.csv"
df_all.to_csv(out1, index=False)

# salva (2) calendário completo (NaN em fins de semana/feriados). Se quiser, faça ffill.
cal_ini, cal_fim = pd.to_datetime("2000-01-01"), pd.to_datetime("2025-12-31")
cal = (pd.DataFrame(index=pd.date_range(cal_ini, cal_fim, freq="D"))
       .join(df_all.set_index("Date")))
cal = cal.rename_axis("Date").reset_index()
# cal["selic_ad"] = cal["selic_ad"].ffill()  # opcional: carrega último valor
out2 = "cdi_ad_2000_2025_calendar.csv"
cal.to_csv(out2, index=False)

print("OK:")
print("-", out1)
print("-", out2)
