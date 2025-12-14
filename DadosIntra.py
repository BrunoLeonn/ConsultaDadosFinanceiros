python - <<'PY'
import os
from tvDatafeed import TvDatafeed, Interval
print("import OK")

# use variáveis de ambiente se já tiver setado; senão, troque por seus dados
user = os.getenv("TV_USERNAME") or "SEU_EMAIL_TV"
pwd  = os.getenv("TV_PASSWORD") or "SUA_SENHA_TV"

tv = TvDatafeed(username=user, password=pwd)
df = tv.get_hist("IBOV","BMFBOVESPA", Interval.in_30_minute, n_bars=200)
print(df.tail(), df.shape)
PY
