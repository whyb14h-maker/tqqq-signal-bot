import datetime
import json
import os
import warnings

import pandas as pd
import pandas_market_calendars as mcal
import pytz
import yfinance as yf

warnings.filterwarnings("ignore")

hk_tz = pytz.timezone("Asia/Hong_Kong")
ny_tz = pytz.timezone("America/New_York")

now_hk = datetime.datetime.now(hk_tz)
now_ny = now_hk.astimezone(ny_tz)
today_ny = now_ny.date()

nyse = mcal.get_calendar("NYSE")
schedule = nyse.schedule(
    start_date=today_ny - datetime.timedelta(days=15),
    end_date=today_ny + datetime.timedelta(days=20),
)
valid_days = [d.date() for d in schedule.index]
is_trading_today = today_ny in valid_days

if is_trading_today:
  today_sched = schedule.loc[schedule.index.date == today_ny]
  market_open = today_sched["market_open"].iloc[0].tz_convert(ny_tz)
  market_close = today_sched["market_close"].iloc[0].tz_convert(ny_tz)
  is_before_open = now_ny < market_open
  is_after_close = now_ny >= market_close
else:
  is_before_open = False
  is_after_close = False

if is_trading_today and not is_after_close:
  next_trade_day_ny = today_ny
else:
  future_days = [d for d in valid_days if d > today_ny]
  next_trade_day_ny = min(future_days) if future_days else today_ny


def get_close(ticker: str) -> pd.Series:
  df_dl = yf.download(
      ticker,
      period="5y",
      interval="1d",
      auto_adjust=True,
      progress=False,
      multi_level_index=False,
  )
  if df_dl is None or df_dl.empty:
    raise ValueError(f"无法下载 {ticker} 数据")
  s = df_dl["Close"].copy()
  s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
  return s


spy_s = get_close("SPY")
tqqq_s = get_close("TQQQ")
sgov_s = get_close("SGOV").dropna()

df = pd.DataFrame({
    "SPY_Close": spy_s,
    "TQQQ_Close": tqqq_s,
    "SAFE_Close": sgov_s,
}).dropna()

df["SPY_SMA200"] = df["SPY_Close"].rolling(200).mean()
df["SPY_Upper"] = df["SPY_SMA200"] * 1.04
df["SPY_Lower"] = df["SPY_SMA200"] * 0.96
df = df.dropna()

records = []
holding = False
base_px = 0.0
act90 = False
peak = 0.0

for i in range(len(df)):
  c_d = df.index[i]
  if i == 0:
    records.append({
        "date": c_d,
        "signal_date": c_d,
        "action": "初始空仓",
        "holding": False,
        "base_px": 0.0,
        "spy": float(df["SPY_Close"].iloc[i]),
        "spy_sma": float(df["SPY_SMA200"].iloc[i]),
        "spy_up": float(df["SPY_Upper"].iloc[i]),
        "spy_lo": float(df["SPY_Lower"].iloc[i]),
        "tqqq": float(df["TQQQ_Close"].iloc[i]),
        "safe": float(df["SAFE_Close"].iloc[i]),
        "act90": False,
        "peak": 0.0,
        "sell_pct": 0.0,
    })
    continue

  sp = float(df["SPY_Close"].iloc[i - 1])
  up = float(df["SPY_Upper"].iloc[i - 1])
  lo = float(df["SPY_Lower"].iloc[i - 1])
  tq = float(df["TQQQ_Close"].iloc[i - 1])

  action = "继续持有"
  sell_pct = 0.0

  if sp < lo:
    if holding:
      action = "大环境转弱，清仓避险"
      sell_pct = 1.0
      holding = False
      base_px = 0.0
      act90 = False
      peak = 0.0
  elif (not holding) and sp > up:
    action = "大环境转好，全仓买入"
    holding = True
    base_px = tq
    act90 = False
    peak = tq
  elif holding and base_px > 0:
    gain = tq / base_px - 1.0
    if gain >= 1.00:
      action = "触发 +100% 抽本，卖出 50%"
      sell_pct = 0.5
      base_px = tq
      act90 = False
      peak = tq
    else:
      if gain >= 0.90:
        act90 = True
      if act90:
        peak = max(peak, tq)
        if tq <= peak * 0.90:
          action = "触发 +90% 锁利，卖出 50%"
          sell_pct = 0.5
          base_px = tq
          act90 = False
          peak = tq

  records.append({
      "date": c_d,
      "signal_date": df.index[i - 1],
      "action": action,
      "holding": holding,
      "base_px": base_px,
      "spy": float(df["SPY_Close"].iloc[i]),
      "spy_sma": float(df["SPY_SMA200"].iloc[i]),
      "spy_up": float(df["SPY_Upper"].iloc[i]),
      "spy_lo": float(df["SPY_Lower"].iloc[i]),
      "tqqq": float(df["TQQQ_Close"].iloc[i]),
      "safe": float(df["SAFE_Close"].iloc[i]),
      "act90": act90,
      "peak": peak,
      "sell_pct": sell_pct,
  })

df_hist = pd.DataFrame(records).set_index("date")
latest = df_hist.iloc[-1]

if latest["sell_pct"] == 1.0:
  advice = "卖出全部 TQQQ，买入 SGOV"
elif latest["sell_pct"] == 0.5:
  advice = "卖出 50% TQQQ 买 SGOV，剩余 TQQQ 继续持有"
elif not latest["holding"]:
  advice = "继续满仓持有 SGOV（不动）"
else:
  advice = "继续持有现有 TQQQ（不动）"

payload = {
    "updated_hk": now_hk.strftime("%Y-%m-%d %H:%M:%S"),
    "next_trade_day_ny": str(next_trade_day_ny),
    "latest_close_date": df_hist.index[-1].strftime("%Y-%m-%d"),
    "signal_date": latest["signal_date"].strftime("%Y-%m-%d"),
    "spy": round(float(latest["spy"]), 2),
    "spy_sma200": round(float(latest["spy_sma"]), 2),
    "spy_upper": round(float(latest["spy_up"]), 2),
    "spy_lower": round(float(latest["spy_lo"]), 2),
    "tqqq": round(float(latest["tqqq"]), 2),
    "safe": round(float(latest["safe"]), 2),
    "holding": bool(latest["holding"]),
    "base_px": round(float(latest["base_px"]), 2),
    "gain_pct": round(
        (float(latest["tqqq"]) / float(latest["base_px"]) - 1.0) * 100.0, 2
    )
    if (latest["holding"] and latest["base_px"] > 0)
    else None,
    "act90": bool(latest["act90"]),
    "lock_line": round(float(latest["peak"]) * 0.90, 2)
    if latest["act90"]
    else None,
    "action": latest["action"],
    "advice": advice,
}

os.makedirs("docs", exist_ok=True)
with open("docs/signal.json", "w", encoding="utf-8") as f:
  json.dump(payload, f, ensure_ascii=False, indent=2)

print(json.dumps(payload, ensure_ascii=False, indent=2))
